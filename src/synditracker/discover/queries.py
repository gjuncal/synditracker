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
    config: ConsultasConfig, *, termos_genericos: dict[str, list[str]], rodada: int = 0
) -> list[ConsultaGerada]:
    resultado: list[ConsultaGerada] = []
    for template in config.templates:
        for idioma in template.idiomas:
            termo = _termo_para(termos_genericos, idioma) or "union"
            pais = _pais_da_rodada(config.rotacao_paises, rodada) or ""
            texto = template.padrao.format(termo_sindical=termo, idioma=idioma, pais=pais)
            chave = f"consulta:{template.categoria}:{idioma}:{rodada}"
            resultado.append(
                ConsultaGerada(
                    chave=chave,
                    categoria=template.categoria,
                    idioma=idioma,
                    prioridade=template.prioridade,
                    texto=texto,
                )
            )
    resultado.sort(key=lambda c: _ORDEM_PRIORIDADE.get(c.prioridade, 99))
    return resultado


def _termo_para(termos_genericos: dict[str, list[str]], idioma: str) -> str | None:
    termos = termos_genericos.get(idioma) or termos_genericos.get("en")
    return termos[0] if termos else None


def _pais_da_rodada(paises: list[str], rodada: int) -> str | None:
    if not paises:
        return None
    return paises[rodada % len(paises)]
