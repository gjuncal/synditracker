from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.fixture
def migrated_conn(tmp_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(tmp_path / "test.db")
    apply_migrations(conn)
    yield conn
    conn.close()



# Chaves reais NUNCA entram na suíte. `Settings.openrouter_api_key` aceita a variável
# sem prefixo (`OPENROUTER_API_KEY`, ver settings.py) justamente porque o usuário já a
# tem exportada na máquina — o efeito colateral é que, sem esta limpeza, os testes
# "sem chave configurada" enxergam a chave de verdade e falham, imprimindo o valor no
# output do pytest quando o assert quebra (era o caso antes de 2026-08-25). O mesmo
# vale para um `.env` preenchido no repositório, lido via `Settings.model_config`.
_VARS_DE_CHAVE = (
    "OPENROUTER_API_KEY",
    "SYNDITRACKER_OPENROUTER_API_KEY",
    "SYNDITRACKER_DEEPSEEK_API_KEY",
    "SYNDITRACKER_ANTHROPIC_API_KEY",
)


@pytest.fixture(autouse=True)
def _ambiente_sem_credenciais(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synditracker import settings as settings_mod

    for var in _VARS_DE_CHAVE:
        monkeypatch.delenv(var, raising=False)
    env_vazio = tmp_path_factory.mktemp("envfile") / ".env"
    env_vazio.write_text("", encoding="utf-8")
    monkeypatch.setitem(settings_mod.Settings.model_config, "env_file", str(env_vazio))
