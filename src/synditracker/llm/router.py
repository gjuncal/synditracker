"""Carrega e valida config/sindical/tiers.yaml — roteamento de LLM por tier.
Análogo a coding/codebook.py e filter/gazetteer.py. IMPLEMENTATION_PLAN.md §4.3."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError


class RouterError(Exception):
    pass


class Precificacao(BaseModel):
    """USD por milhão de tokens. Fonte tem que ser a página oficial do provedor,
    nunca um número de memória — ver notas em tiers.yaml."""

    model_config = ConfigDict(extra="forbid")

    input_cache_hit: float
    input_cache_miss: float
    output: float


class TierAlvo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: str
    model: str
    mode: str
    preco_usd_por_milhao: Precificacao | None = None


class TierConfig(TierAlvo):
    model_config = ConfigDict(extra="forbid")

    tarefa: str
    prompt: str
    max_retries: int = 2
    fallback: TierAlvo | None = None


class TiersConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tiers: dict[int, TierConfig]


def load_tiers(path: Path) -> TiersConfig:
    if not path.exists():
        raise RouterError(f"tiers.yaml não encontrado: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return TiersConfig.model_validate(raw)
    except ValidationError as exc:
        raise RouterError(f"tiers.yaml inválido ({path}):\n{exc}") from exc


def resolver_tier(config: TiersConfig, tier: int) -> TierConfig:
    alvo = config.tiers.get(tier)
    if alvo is None:
        disponiveis = sorted(config.tiers)
        raise RouterError(f"tier {tier} não configurado em tiers.yaml (disponíveis: {disponiveis})")
    return alvo
