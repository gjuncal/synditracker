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
# TODA variável que `settings.py` aceita como chave de provedor precisa estar aqui — a
# lista é a defesa, e uma chave que entra no projeto sem entrar nesta lista reabre o
# buraco em silêncio. Foi o que aconteceu com o Media Cloud: ele chegou na onda 3.4 com
# `AliasChoices("SYNDITRACKER_MEDIACLOUD_API_KEY", "MEDIACLOUD_API_KEY")`, ninguém
# acrescentou as duas aqui, e os testes de `test_config_chave_busca.py` que prometem
# "sem chave, não toca a rede" passaram a bater no search.mediacloud.org DE VERDADE em
# qualquer máquina com a chave exportada — inclusive gastando cota real do usuário.
# Ambos os nomes de cada chave, porque `AliasChoices` aceita os dois.
_VARS_DE_CHAVE = (
    "OPENROUTER_API_KEY",
    "SYNDITRACKER_OPENROUTER_API_KEY",
    "SYNDITRACKER_DEEPSEEK_API_KEY",
    "SYNDITRACKER_ANTHROPIC_API_KEY",
    "MEDIACLOUD_API_KEY",
    "SYNDITRACKER_MEDIACLOUD_API_KEY",
)


@pytest.fixture(autouse=True)
def _ambiente_sem_credenciais(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synditracker import settings as settings_mod
    from synditracker.ingest import fetch as fetch_mod

    for var in _VARS_DE_CHAVE:
        monkeypatch.delenv(var, raising=False)
    env_vazio = tmp_path_factory.mktemp("envfile") / ".env"
    env_vazio.write_text("", encoding="utf-8")
    monkeypatch.setitem(settings_mod.Settings.model_config, "env_file", str(env_vazio))
    # Fixtures HTTP usam domínios reservados (.example/.invalid), que não possuem DNS
    # público. A resolução é simulada para a rota mockada chegar ao Fetcher; testes de
    # hardening passam resolvedor próprio e continuam cobrindo o bloqueio real.
    monkeypatch.setattr(fetch_mod, "_resolver", lambda _host: ("8.8.8.8",))
