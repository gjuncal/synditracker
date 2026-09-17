"""Roda o pipeline contra o gold standard e reporta métricas por tier.
IMPLEMENTATION_PLAN.md §7 M4 / M0.

`gold/eventos/*.json` é o artefato central da Fase 0 (M0) — ver `gold/README.md` para o
protocolo de verificação (modelo: Cornell/Illinois Labor Action Tracker). Este módulo tem
que funcionar e reportar com clareza quando o diretório está vazio, não fingir que há dado.

Formato de cada `gold/eventos/*.json`:
{
  "id": "identificador único legível, ex.: 'map-2023-de-warehouse-strike'",
  "documento_texto": "resumo do coder a partir da fonte primária (ver gold/README.md —
                       não é raspagem bruta nesta rodada)",
  "documento_titulo": "título, opcional",
  "documento_idioma": "en",
  "fonte_url": "https://... — obrigatório, todo evento do gold tem que ser checável",
  "fonte_publisher": "quem publicou a fonte primária",
  "data_publicacao": "2023-11-24, opcional",
  "tier1_esperado": true,
  "tier2_esperado": { ... campos de ExtracaoEvento, opcional },
  "notas_verificacao": "corroboração, ambiguidade de categoria, o que motivou a decisão"
}

O gold legado do M0 é só de eventos REAIS (positivos) — "codifique 30 eventos à mão".
Sem exemplos negativos ele só permite estimar recall. O corpus M5 é carregado por
`eval.protocol` e acrescenta negativos, partições e grupos dependentes sem alterar esta
referência histórica.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from synditracker.concorrencia import chamar_em_paralelo
from synditracker.llm.schemas import ExtracaoEvento


class GoldError(Exception):
    pass


class GoldEvento(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    documento_texto: str
    documento_titulo: str | None = None
    documento_idioma: str = "en"
    fonte_url: str = Field(description="Proveniência obrigatória — todo evento do gold é checável.")
    fonte_publisher: str
    data_publicacao: str | None = None
    tier1_esperado: bool = True
    tier2_esperado: ExtracaoEvento | None = None
    notas_verificacao: str | None = None


def carregar_gold(gold_dir: Path) -> list[GoldEvento]:
    """Nunca levanta por gold vazio/ausente — só por JSON malformado (isso é erro real)."""
    eventos_dir = gold_dir / "eventos"
    if not eventos_dir.exists():
        return []
    eventos: list[GoldEvento] = []
    for path in sorted(eventos_dir.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        try:
            eventos.append(GoldEvento.model_validate(raw))
        except ValidationError as exc:
            raise GoldError(f"gold inválido ({path}):\n{exc}") from exc
    return eventos


@dataclass(frozen=True)
class RelatorioTier1:
    """Matriz binária com abstenções operacionais fora da matriz.

    `corretos / total` é acurácia operacional, não recall. O nome antigo só parecia
    correto enquanto o gold continha exclusivamente positivos. Falhas de chamada são
    abstenções: não viram TN e, quando o caso é positivo, entram no denominador do
    recall operacional para que timeout/schema inválido não inflem a qualidade.
    """

    total: int
    corretos: int
    tp: int
    fp: int
    tn: int
    fn: int
    abstencoes_positivas: int
    abstencoes_negativas: int
    discordancias: tuple[str, ...]  # o modelo classificou diferente do gold
    erros: tuple[tuple[str, str], ...] = ()  # (id, mensagem) — a chamada nem completou

    @property
    def respondidos(self) -> int:
        return self.tp + self.fp + self.tn + self.fn

    @property
    def abstencoes(self) -> int:
        return self.abstencoes_positivas + self.abstencoes_negativas

    @property
    def cobertura(self) -> float | None:
        return (self.respondidos / self.total) if self.total else None

    @property
    def precisao(self) -> float | None:
        denominador = self.tp + self.fp
        return (self.tp / denominador) if denominador else None

    @property
    def recall(self) -> float | None:
        """Recall operacional: positivos abstidos permanecem no denominador."""
        denominador = self.tp + self.fn + self.abstencoes_positivas
        return (self.tp / denominador) if denominador else None

    @property
    def recall_respostas_validas(self) -> float | None:
        denominador = self.tp + self.fn
        return (self.tp / denominador) if denominador else None

    @property
    def f1(self) -> float | None:
        denominador = 2 * self.tp + self.fp + self.fn + self.abstencoes_positivas
        return (2 * self.tp / denominador) if denominador else None

    @property
    def acuracia(self) -> float | None:
        return (self.corretos / self.total) if self.total else None

    @property
    def falhas(self) -> tuple[str, ...]:
        """Compatibilidade: era o nome de `discordancias` antes de erro e discordância
        virarem coisas distintas."""
        return self.discordancias


def avaliar_tier1(
    gold: list[GoldEvento],
    classificar: Callable[[GoldEvento], bool],
    *,
    concorrencia: int = 1,
) -> RelatorioTier1:
    """`classificar` isola a chamada de LLM — em teste, injete um fake; em produção,
    injete algo que chama `llm.client.extract` de verdade. Sem essa injeção o harness
    dependeria de rede/chave para ser sequer importável.

    **Erro de chamada não derruba a avaliação.** Antes derrubava, e isso foi medido em
    2026-08-27: uma execução de 30 eventos morreu no meio com `'NoneType' object is not
    iterable`, vinda de um provedor upstream do OpenRouter que devolveu resposta sem
    `tool_calls`. Perderam-se os 29 anteriores. O pipeline de produção sempre tratou
    isso (`stages.rodar_tier1` conta o documento como falha e segue); o harness que o
    mede era menos robusto que ele.

    Erro e discordância ficam em campos SEPARADOS de propósito: "o modelo achou que não
    era ação sindical" e "a chamada não completou" são diagnósticos diferentes, e
    somá-los num só número esconde qual dos dois está acontecendo.
    """
    respostas = chamar_em_paralelo(gold, classificar, grau=concorrencia)
    discordancias: list[str] = []
    erros: list[tuple[str, str]] = []
    tp = fp = tn = fn = 0
    abstencoes_positivas = abstencoes_negativas = 0
    for evento, (previsto, erro) in zip(gold, respostas, strict=True):
        if erro is not None:
            erros.append((evento.id, str(erro)[:160]))
            if evento.tier1_esperado:
                abstencoes_positivas += 1
            else:
                abstencoes_negativas += 1
        elif previsto and evento.tier1_esperado:
            tp += 1
        elif previsto and not evento.tier1_esperado:
            fp += 1
            discordancias.append(evento.id)
        elif not previsto and evento.tier1_esperado:
            fn += 1
            discordancias.append(evento.id)
        else:
            tn += 1
    return RelatorioTier1(
        total=len(gold),
        corretos=tp + tn,
        tp=tp,
        fp=fp,
        tn=tn,
        fn=fn,
        abstencoes_positivas=abstencoes_positivas,
        abstencoes_negativas=abstencoes_negativas,
        discordancias=tuple(discordancias),
        erros=tuple(erros),
    )


@dataclass(frozen=True)
class AcertoTier2:
    """Um campo do `ExtracaoEvento`, contado separadamente. Média única sobre todos os
    campos misturaria coisas de peso muito diferente: `tipo_repertorio` é o eixo
    analítico do projeto (Camada A), `paises` é metadado."""

    campo: str
    acertos: int
    comparaveis: int  # onde o gold tem valor para comparar

    @property
    def taxa(self) -> float | None:
        return (self.acertos / self.comparaveis) if self.comparaveis else None


@dataclass(frozen=True)
class RelatorioTier2:
    total: int
    extraidos: int  # a chamada completou e o JSON validou contra o schema
    erros: tuple[tuple[str, str], ...]
    campos: tuple[AcertoTier2, ...]
    confusao_repertorio: tuple[tuple[str, str, int], ...]  # (esperado, previsto, n)

    @property
    def aderencia_schema(self) -> float | None:
        """A métrica que o CLAUDE.md manda medir e não presumir: com que frequência o
        modelo barato devolve JSON que valida contra o schema."""
        return (self.extraidos / self.total) if self.total else None


def _mesma_data(esperado: str | None, previsto: str | None) -> bool:
    """Compara depois de normalizar: o LLM devolve data em texto livre e "2025-07" já
    chegou como precisão parcial (ver extract/datas.py). Comparar cru marcaria como erro
    o que o pipeline de produção aceita."""
    from synditracker.extract.datas import normalizar_data_iso

    return normalizar_data_iso(esperado) == normalizar_data_iso(previsto)


def _mesmas_empresas(esperado: list[str], previsto: list[str]) -> bool:
    """Contenção em vez de igualdade: o gold diz "Amazon" e o modelo pode dizer
    "Amazon.com" ou "Amazon Germany". Exigir string idêntica mediria formatação, não
    extração — a resolução de entidade (`resolve/entities.py`) é que existe para isso."""
    if not esperado:
        return not previsto
    alvo = [e.casefold() for e in esperado]
    achado = [p.casefold() for p in previsto]
    return all(any(e in p or p in e for p in achado) for e in alvo)


def avaliar_tier2(
    gold: list[GoldEvento],
    extrair: Callable[[GoldEvento], ExtracaoEvento],
    *,
    concorrencia: int = 1,
) -> RelatorioTier2:
    """Compara a extração do Tier 2 contra `tier2_esperado`, campo a campo.

    Mede o que o CLAUDE.md lista como "riscos reais do modelo barato" e manda medir
    contra o gold em vez de presumir: aderência a schema JSON e acerto de categoria.

    **O que este gold NÃO consegue medir:** qualidade multilíngue. Os 30 documentos são
    todos `documento_idioma='en'` — o risco declarado em PT-BR e línguas europeias fica
    sem instrumento aqui, e a única resposta honesta é dizer isso em vez de reportar uma
    taxa que parece geral e não é.
    """
    respostas = chamar_em_paralelo(gold, extrair, grau=concorrencia)
    erros: list[tuple[str, str]] = []
    acertos: dict[str, int] = {}
    comparaveis: dict[str, int] = {}
    confusao: dict[tuple[str, str], int] = {}
    extraidos = 0

    def _pontuar(campo: str, *, comparavel: bool, acertou: bool) -> None:
        if not comparavel:
            return
        comparaveis[campo] = comparaveis.get(campo, 0) + 1
        if acertou:
            acertos[campo] = acertos.get(campo, 0) + 1

    for evento, (previsto, erro) in zip(gold, respostas, strict=True):
        if erro is not None:
            erros.append((evento.id, str(erro)[:160]))
            continue
        extraidos += 1
        esperado = evento.tier2_esperado
        if esperado is None or previsto is None:
            continue

        _pontuar(
            "tipo_repertorio",
            comparavel=True,
            acertou=esperado.tipo_repertorio == previsto.tipo_repertorio,
        )
        if esperado.tipo_repertorio != previsto.tipo_repertorio:
            chave = (esperado.tipo_repertorio, previsto.tipo_repertorio)
            confusao[chave] = confusao.get(chave, 0) + 1

        _pontuar(
            "data_evento",
            comparavel=esperado.data_evento is not None,
            acertou=_mesma_data(esperado.data_evento, previsto.data_evento),
        )
        _pontuar(
            "paises",
            comparavel=bool(esperado.paises),
            acertou={p.upper() for p in esperado.paises} == {p.upper() for p in previsto.paises},
        )
        _pontuar(
            "empresas_alvo",
            comparavel=bool(esperado.empresas_alvo),
            acertou=_mesmas_empresas(esperado.empresas_alvo, previsto.empresas_alvo),
        )

    campos = tuple(
        AcertoTier2(campo=c, acertos=acertos.get(c, 0), comparaveis=comparaveis[c])
        for c in ("tipo_repertorio", "data_evento", "paises", "empresas_alvo")
        if c in comparaveis
    )
    return RelatorioTier2(
        total=len(gold),
        extraidos=extraidos,
        erros=tuple(erros),
        campos=campos,
        confusao_repertorio=tuple(
            sorted(((e, p, n) for (e, p), n in confusao.items()), key=lambda x: -x[2])
        ),
    )
