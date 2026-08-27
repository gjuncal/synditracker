"""Gerador de consultas — modalidade Consulta da varredura. IMPLEMENTACAO_DESCOBERTA.md §6.6.

Cada `(template, idioma)` de `consultas.yaml` vira um braço da fronteira. `{termo_sindical}`
é substituído por um termo GENÉRICO de `gazetteer_descoberta.yaml` — nunca o nome nu de
uma empresa —, o que é a defesa direta contra o falso positivo "Amazon" ->
matéria sobre Amazonas (o estado), medido ao vivo nesta sessão (PRECOLETA.md §3.1).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError

_ORDEM_PRIORIDADE = {"alta": 0, "media": 1, "baixa": 2}

# Quantos termos genéricos viram braço por (template, idioma) em cada rodada. Cada braço
# é uma chamada ao provedor de busca, então isto é o botão que troca cobertura por
# orçamento de rede: 1 é o comportamento antigo, 3 triplica os braços por rodada e cobre
# a lista inteira em menos rodadas.
TERMOS_POR_BRACO = 3


class ConsultasError(Exception):
    pass


class TemplateConsulta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    categoria: str
    prioridade: str
    idiomas: list[str]
    padrao: str


class ConsultasConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    provedor_padrao: str
    rotacao_paises: list[str] = []
    templates: list[TemplateConsulta]


def load_consultas(path: Path) -> ConsultasConfig:
    if not path.exists():
        raise ConsultasError(f"consultas.yaml não encontrado: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return ConsultasConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConsultasError(f"consultas.yaml inválido ({path}):\n{exc}") from exc


@dataclass(frozen=True)
class ConsultaGerada:
    chave: str
    categoria: str
    idioma: str
    prioridade: str
    texto: str


def gerar(
    config: ConsultasConfig,
    *,
    termos_genericos: dict[str, list[str]],
    rodada: int = 0,
    termos_por_braco: int = TERMOS_POR_BRACO,
) -> list[ConsultaGerada]:
    resultado: list[ConsultaGerada] = []
    vistos: set[tuple[str, str]] = set()
    for template in config.templates:
        # Template sem `{termo_sindical}` não varia com o termo — girar a janela nele
        # produziria N braços de texto idêntico. `acordo_marco_global` é assim: a
        # consulta é a lista de nomes do instrumento, sem substantivo de ator.
        usa_termo = "{termo_sindical}" in template.padrao
        for idioma in template.idiomas:
            pais = _pais_da_rodada(config.rotacao_paises, rodada) or ""
            termos = (
                _termos_para(termos_genericos, idioma, rodada=rodada, maximo=termos_por_braco)
                if usa_termo
                else [""]
            )
            for indice, termo in enumerate(termos):
                texto = template.padrao.format(termo_sindical=termo, idioma=idioma, pais=pais)
                # Dedup por (texto, idioma), não só por texto: o mesmo texto em idiomas
                # diferentes é uma busca diferente — `gdelt.buscar` acrescenta
                # `sourcelang:` na hora do envio, fora daqui.
                if (texto, idioma) in vistos:
                    continue
                vistos.add((texto, idioma))
                resultado.append(
                    ConsultaGerada(
                        chave=f"consulta:{template.categoria}:{idioma}:{rodada}:{indice}",
                        categoria=template.categoria,
                        idioma=idioma,
                        prioridade=template.prioridade,
                        texto=texto,
                    )
                )
    resultado.sort(key=lambda c: _ORDEM_PRIORIDADE.get(c.prioridade, 99))
    return resultado


def _termos_para(
    termos_genericos: dict[str, list[str]], idioma: str, *, rodada: int, maximo: int
) -> list[str]:
    """Janela deslizante sobre os termos genéricos do idioma, girada por rodada.

    Antes devolvia `termos[0]` e ponto: o português tem 16 termos cadastrados e só
    "sindicato" virava consulta — "central sindical", "negociação coletiva" e
    "assembleia dos trabalhadores" existiam apenas como peneira, depois que o documento
    já tinha chegado por outro caminho.

    Janela em vez de "todos de uma vez" porque cada termo vira um braço da fronteira, e
    um braço é uma chamada ao provedor de busca por varredura. A janela mantém o número
    de braços por rodada previsível e cobre a lista inteira ao longo das rodadas — o
    mesmo raciocínio da rotação de país, e por isso usa o mesmo contador."""
    termos = termos_genericos.get(idioma) or termos_genericos.get("en") or ["union"]
    if len(termos) <= maximo:
        return list(termos)
    inicio = (rodada * maximo) % len(termos)
    girados = list(termos[inicio:]) + list(termos[:inicio])
    return girados[:maximo]


def _pais_da_rodada(paises: list[str], rodada: int) -> str | None:
    if not paises:
        return None
    return paises[rodada % len(paises)]
