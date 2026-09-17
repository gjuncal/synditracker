"""Schemas Pydantic de configuração e de domínio.

Fronteira de validação do projeto: nada entra no banco sem passar por um destes modelos.
Nenhum modelo aqui representa um indivíduo — ver restrição LGPD/GDPR em CLAUDE.md e
tests/test_lgpd_guard.py, que falha o build se um campo desse tipo for introduzido.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

Nivel = Literal["internacional", "regional", "nacional", "local"]
TipoOrganizacao = Literal[
    "sindicato",
    "federacao_confederacao",
    "central_sindical",
    "rede_alianca",
    "ong_movimento",
    "organizacao_apoio",
    "outro",
]


class PlanoDeColeta(BaseModel):
    """Coleta Tier 2/3 (IMPLEMENTACAO_DESCOBERTA.md §4/§7). Um intérprete, não código por
    site — `filtro_url` obrigatório no Tier 2 é o que impede o coletor de virar um
    crawler geral (PRECOLETA.md §3.2, restrição nº 2)."""

    model_config = ConfigDict(extra="forbid")

    tier: int = Field(ge=1, le=5)
    descoberta: Literal["feed", "sitemap", "listagem", "arquivo", "adapter"] | None = None
    url: HttpUrl | None = None
    filtro_url: str | None = None
    paginacao: Literal["nenhuma", "link_rel_next", "query_param", "path"] = "nenhuma"
    limite_paginas: int = Field(default=3, ge=1, le=20)
    janela_dias: int = Field(default=30, ge=1, le=3650)
    adapter: str | None = None

    @model_validator(mode="after")
    def _exigencias_por_tier(self) -> PlanoDeColeta:
        if self.tier == 2 and not self.filtro_url:
            raise ValueError("tier 2 exige filtro_url — sem ele o coletor vira crawler geral")
        if self.tier == 3 and not self.adapter:
            raise ValueError("tier 3 exige adapter")
        if self.filtro_url:
            try:
                re.compile(self.filtro_url)
            except re.error as exc:
                raise ValueError(f"filtro_url não é regex válido: {exc}") from exc
        return self


class Fonte(BaseModel):
    """Uma linha de config/sindical/sources.yaml."""

    model_config = ConfigDict(extra="forbid")

    slug: str
    url: HttpUrl
    publisher: str
    tier: int = Field(ge=1, le=5)
    idioma: str  # ISO 639-1, ou "multi" para agregadores multilíngues — nunca vazio
    nivel: Nivel | None = None
    pais: str | None = None
    cadencia_h: int = 24
    adapter: str | None = None  # obrigatório quando tier == 3 (adaptador dedicado)
    metadados_extra: list[str] = Field(default_factory=list)
    notas: str | None = None
    ativa: bool = True  # false para fontes registradas mas cujo adaptador ainda não existe
    plano: PlanoDeColeta | None = None  # obrigatório para tier 2/3 — ver ingest/tier2_listing.py


class SourceDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_agent: str
    rate_limit_rps: float = 1.0
    respeitar_robots: bool = True


class SourcesConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    defaults: SourceDefaults
    fontes: list[Fonte]
