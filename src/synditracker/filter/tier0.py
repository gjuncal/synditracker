"""Filtro Tier 0: gazetteer + regex multilíngue. Custo zero, roda antes de qualquer LLM.
IMPLEMENTATION_PLAN.md §7 M3.

Alvo: descartar a maior parte do volume sem gastar um único token, otimizado para
RECALL — na dúvida, deixa passar (Tier 1, um LLM barato, filtra de verdade depois).
Perder um evento aqui é irrecuperável; um falso positivo aqui só custa uma chamada barata.

Regra: passa quem casa (empresa OU ator sindical) E (verbo de ação). Exigir as duas
categorias reduz ruído óbvio (menção a "Amazon" num contexto sem nenhum sinal de ação
coletiva, ou um "greve" genérico sem nenhuma empresa/ator rastreado).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from synditracker.filter.gazetteer import GazetteerConfig, GazetteerDescobertaConfig

Modo = Literal["alvo", "descoberta"]


@dataclass(frozen=True)
class Tier0Result:
    passou: bool
    termos_empresa: tuple[str, ...] = ()
    termos_ator: tuple[str, ...] = ()
    termos_verbo: tuple[str, ...] = ()
    termos_generico: tuple[str, ...] = ()

    def todos_os_termos(self) -> tuple[str, ...]:
        return self.termos_empresa + self.termos_ator + self.termos_verbo + self.termos_generico


def normalizar(texto: str) -> str:
    """Dobra de acentos (equivalente ao que o tokenizer unicode61 do SQLite faz),
    para 'paralisação' no gazetteer casar com 'paralisacao' no texto e vice-versa."""
    forma = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in forma if not unicodedata.combining(c))
    return sem_acento.lower()


class CompiledGazetteer:
    """Compila o gazetteer em regex uma vez; reusar a mesma instância para todo o lote —
    recompilar por documento seria custo desnecessário em milhares de itens.

    `modo="alvo"` (default) é o Tier 0 de sempre: `(empresa OU ator) E verbo`, calibrado
    no M3 contra 119 documentos reais — esse comportamento NÃO muda.

    `modo="descoberta"` (PRECOLETA.md §5.6) é o Tier 0-D da varredura global:
    `(ator OU termo genérico) E verbo` — sem exigir empresa, porque a descoberta não
    conhece a empresa de antemão. Aceita `GazetteerDescobertaConfig`, que não tem
    `empresas` nem `termos_genericos` no schema do modo alvo; por isso os dois ficam
    vazios (`()`) quando o config correspondente não existe no objeto passado."""

    def __init__(
        self,
        gazetteer: GazetteerConfig | GazetteerDescobertaConfig,
        *,
        modo: Modo = "alvo",
    ) -> None:
        self._modo = modo
        if isinstance(gazetteer, GazetteerConfig):
            empresas = gazetteer.empresas
            genericos: dict[str, list[str]] = {}
        else:
            empresas = []
            genericos = gazetteer.termos_genericos

        self._empresas = _compilar(termo for item in empresas for termo in item.variantes())
        self._atores = _compilar(
            termo for item in gazetteer.sindicatos_atores for termo in item.variantes()
        )
        self._verbos = _compilar(
            verbo for lista in gazetteer.verbos_acao.values() for verbo in lista
        )
        self._genericos = _compilar(termo for lista in genericos.values() for termo in lista)

    def passa(self, texto: str | None, titulo: str | None = None) -> Tier0Result:
        alvo = normalizar(f"{titulo or ''} {texto or ''}")
        termos_empresa = _casar(alvo, self._empresas)
        termos_ator = _casar(alvo, self._atores)
        termos_verbo = _casar(alvo, self._verbos)
        termos_generico = _casar(alvo, self._genericos)

        if self._modo == "alvo":
            passou = bool((termos_empresa or termos_ator) and termos_verbo)
        else:
            passou = bool((termos_ator or termos_generico) and termos_verbo)

        return Tier0Result(
            passou=passou,
            termos_empresa=termos_empresa,
            termos_ator=termos_ator,
            termos_verbo=termos_verbo,
            termos_generico=termos_generico,
        )


def _compilar(termos: Iterable[str]) -> list[tuple[str, re.Pattern[str]]]:
    compilados: list[tuple[str, re.Pattern[str]]] = []
    vistos: set[str] = set()
    for termo in termos:
        norm = normalizar(termo)
        if not norm or norm in vistos:
            continue
        vistos.add(norm)
        compilados.append((termo, re.compile(r"\b" + re.escape(norm) + r"\b")))
    return compilados


def _casar(alvo: str, padroes: list[tuple[str, re.Pattern[str]]]) -> tuple[str, ...]:
    return tuple(termo for termo, padrao in padroes if padrao.search(alvo))
