"""Política versionada de roteamento e escalonamento do M5.7."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from yaml.error import YAMLError


class PoliticaError(ValueError):
    pass


class RoteamentoLLM(BaseModel):
    model_config = ConfigDict(extra="forbid")

    producao_por_tier: dict[int, str]
    arbitro: str
    limiar_baixa_confianca: float = Field(ge=0, le=1)
    retries_schema: int = Field(ge=0, le=5)
    novidade_para_humano: bool = True
    promocao_gradual: Literal["canario"] = "canario"
    rollback: str

    @model_validator(mode="after")
    def validar(self) -> RoteamentoLLM:
        if not self.producao_por_tier:
            raise ValueError("roteamento exige ao menos um tier")
        return self


class PoliticaPromocao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    versao: str
    congelada_em: date
    min_repeticoes: int = Field(ge=1)
    min_varreduras_shadow: int = Field(ge=1)
    min_schema_valido: float = Field(ge=0, le=1)
    max_regressao_recall: float = Field(ge=0, le=1)
    min_ganho_qualidade: float = Field(ge=0, le=1)
    max_razao_custo: float = Field(gt=0)
    max_razao_p95: float = Field(gt=0)
    min_acordos_revisados_por_varredura: int = Field(ge=0)
    idiomas_criticos: frozenset[str]
    regioes_criticas: frozenset[str]
    confianca_intervalo: float = Field(gt=0.5, lt=1)
    reamostragens: int = Field(ge=100)
    semente: int
    roteamento: RoteamentoLLM


DestinoRoteamento = Literal["modelo", "arbitro", "humano", "retry"]


@dataclass(frozen=True)
class DecisaoRoteamento:
    destino: DestinoRoteamento
    candidato_id: str | None
    motivo: str


def carregar_politica(path: Path) -> PoliticaPromocao:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return PoliticaPromocao.model_validate(raw)
    except (OSError, YAMLError, ValidationError) as exc:
        raise PoliticaError(f"política de promoção inválida ({path}):\n{exc}") from exc


def decidir_roteamento(
    politica: PoliticaPromocao,
    tier: int,
    *,
    confianca: float | None = None,
    discordancia: bool = False,
    schema_valido: bool = True,
    tentativas_falhas: int = 0,
    novidade: bool = False,
) -> DecisaoRoteamento:
    regra = politica.roteamento
    modelo = regra.producao_por_tier.get(tier)
    if modelo is None:
        raise PoliticaError(f"tier {tier} não existe na política {politica.versao}")
    if novidade and regra.novidade_para_humano:
        return DecisaoRoteamento("humano", None, "novidade_taxonomica")
    if not schema_valido:
        if tentativas_falhas <= regra.retries_schema:
            return DecisaoRoteamento("retry", modelo, "schema_invalido")
        return DecisaoRoteamento("arbitro", regra.arbitro, "schema_invalido_persistente")
    if discordancia:
        return DecisaoRoteamento("arbitro", regra.arbitro, "discordancia")
    if confianca is not None and confianca < regra.limiar_baixa_confianca:
        return DecisaoRoteamento("arbitro", regra.arbitro, "baixa_confianca")
    return DecisaoRoteamento("modelo", modelo, "rota_padrao")
