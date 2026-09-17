"""Carrega e valida config/sindical/gazetteer.yaml. Análogo a coding/codebook.py."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

from synditracker.models import Nivel, TipoOrganizacao


class GazetteerError(Exception):
    pass


class TermoComAliases(BaseModel):
    model_config = ConfigDict(extra="forbid")

    termo: str
    aliases: list[str] = []

    def variantes(self) -> list[str]:
        return [self.termo, *self.aliases]


class AtorSindical(TermoComAliases):
    """`nivel` é obrigatório aqui (e só aqui, não em empresa) porque
    `organizacao.nivel` é NOT NULL no banco (IMPLEMENTATION_PLAN.md §3) — usado por
    resolve/entities.py (M5) para semear entidades canônicas a partir do gazetteer."""

    nivel: Nivel
    tipo: TipoOrganizacao = "sindicato"


class GazetteerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    escopo: str
    empresas: list[TermoComAliases]
    sindicatos_atores: list[AtorSindical]
    verbos_acao: dict[str, list[str]]

    @model_validator(mode="after")
    def _nao_vazio(self) -> GazetteerConfig:
        if not self.empresas and not self.sindicatos_atores:
            raise ValueError("gazetteer sem nenhuma empresa ou ator — filtro nunca passaria nada")
        if not any(self.verbos_acao.values()):
            raise ValueError("gazetteer sem nenhum verbo de ação — filtro nunca passaria nada")
        return self


def load_gazetteer(path: Path) -> GazetteerConfig:
    if not path.exists():
        raise GazetteerError(f"gazetteer não encontrado: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return GazetteerConfig.model_validate(raw)
    except ValidationError as exc:
        raise GazetteerError(f"gazetteer.yaml inválido ({path}):\n{exc}") from exc


class GazetteerDescobertaConfig(BaseModel):
    """`config/sindical/gazetteer_descoberta.yaml` — par largo do gazetteer de sempre,
    usado por `filter/tier0.py` com `modo="descoberta"` (PRECOLETA.md §5.6). Sem
    `empresas`: descoberta não exige empresa nenhuma, de propósito."""

    model_config = ConfigDict(extra="forbid")

    version: int
    escopo: str
    sindicatos_atores: list[AtorSindical] = []
    termos_genericos: dict[str, list[str]]
    verbos_acao: dict[str, list[str]]

    @model_validator(mode="after")
    def _nao_vazio(self) -> GazetteerDescobertaConfig:
        if not self.sindicatos_atores and not any(self.termos_genericos.values()):
            raise ValueError(
                "gazetteer de descoberta sem nenhum ator ou termo genérico — filtro "
                "nunca passaria nada"
            )
        if not any(self.verbos_acao.values()):
            raise ValueError("gazetteer de descoberta sem nenhum verbo de ação")
        return self


def load_gazetteer_descoberta(path: Path) -> GazetteerDescobertaConfig:
    if not path.exists():
        raise GazetteerError(f"gazetteer de descoberta não encontrado: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return GazetteerDescobertaConfig.model_validate(raw)
    except ValidationError as exc:
        raise GazetteerError(f"gazetteer_descoberta.yaml inválido ({path}):\n{exc}") from exc
