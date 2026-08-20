from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from synditracker.ingest.registry import RegistryError, load_sources, sync_to_db
from synditracker.settings import get_settings


def test_carrega_sources_yaml_real() -> None:
    settings = get_settings()
    config = load_sources(settings.sources_path)
    assert config.version == 1
    slugs = {f.slug for f in config.fontes}
    assert {"uni-global", "itf", "labourstart", "industriall"} <= slugs

    industriall = next(f for f in config.fontes if f.slug == "industriall")
    # Ativada em 2026-08-05 (IMPLEMENTACAO_DESCOBERTA.md §5/§7.3): endpoint JSON real
    # encontrado (/wp-json/wp/v2/article), adaptador implementado, Playwright nunca
    # necessário. `ativa=True` exige plano válido — verificado abaixo.
    assert industriall.ativa is True
    assert industriall.plano is not None
    assert industriall.plano.adapter == "industriall"

    ativas = [f for f in config.fontes if f.ativa]
    tiers_ativos = {f.tier for f in ativas}
    assert tiers_ativos <= {1, 3}, "fontes ativas do registro são Tier 1 (RSS) ou Tier 3 (adapter)"


def test_sync_to_db_grava_fontes(migrated_conn: sqlite3.Connection) -> None:
    settings = get_settings()
    config = load_sources(settings.sources_path)
    n = sync_to_db(migrated_conn, config)
    assert n == len(config.fontes)

    row = migrated_conn.execute(
        "SELECT COUNT(*) AS n FROM fonte"
    ).fetchone()
    assert row["n"] == len(config.fontes)


def test_sync_to_db_e_idempotente(migrated_conn: sqlite3.Connection) -> None:
    settings = get_settings()
    config = load_sources(settings.sources_path)
    sync_to_db(migrated_conn, config)
    sync_to_db(migrated_conn, config)
    row = migrated_conn.execute("SELECT COUNT(*) AS n FROM fonte").fetchone()
    assert row["n"] == len(config.fontes)


def test_arquivo_inexistente_levanta_registry_error(tmp_path: Path) -> None:
    with pytest.raises(RegistryError):
        load_sources(tmp_path / "nao-existe.yaml")


def test_yaml_invalido_levanta_registry_error(tmp_path: Path) -> None:
    ruim = tmp_path / "sources.yaml"
    ruim.write_text(
        "version: 1\nfontes:\n  - slug: sem-url\n    publisher: X\n    tier: 1\n    idioma: en\n",
        encoding="utf-8",
    )
    with pytest.raises(RegistryError):
        load_sources(ruim)
