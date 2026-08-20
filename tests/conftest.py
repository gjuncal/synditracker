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
