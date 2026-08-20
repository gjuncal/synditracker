"""Carrega e valida config/sindical/sources.yaml — o registro de fontes é dado, não código."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import yaml
from pydantic import ValidationError

from synditracker.db.repo import upsert_fonte
from synditracker.models import SourcesConfig


class RegistryError(Exception):
    pass


def load_sources(path: Path) -> SourcesConfig:
    if not path.exists():
        raise RegistryError(f"registro de fontes não encontrado: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return SourcesConfig.model_validate(raw)
    except ValidationError as exc:
        raise RegistryError(f"sources.yaml inválido ({path}):\n{exc}") from exc


def sync_to_db(conn: sqlite3.Connection, config: SourcesConfig) -> int:
    """Sincroniza fontes do YAML para a tabela `fonte`. Retorna quantas foram gravadas."""
    for fonte in config.fontes:
        upsert_fonte(
            conn,
            slug=fonte.slug,
            url=str(fonte.url),
            publisher=fonte.publisher,
            idioma=fonte.idioma,
            tier=fonte.tier,
            nivel=fonte.nivel,
            pais=fonte.pais,
            cadencia_h=fonte.cadencia_h,
            ativa=fonte.ativa,
            plano=fonte.plano.model_dump_json(exclude_none=True) if fonte.plano else None,
        )
    return len(config.fontes)
