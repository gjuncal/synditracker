"""Conexão SQLite com os pragmas exigidos pelo plano: WAL, foreign_keys, STRICT."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from itertools import count
from pathlib import Path

_SAVEPOINT_IDS = count(1)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA synchronous = NORMAL")
    return conn


@contextmanager
def transacao(conn: sqlite3.Connection, *, imediata: bool = False) -> Iterator[None]:
    """Delimita uma unidade atômica também em conexões configuradas com autocommit.

    Savepoint mantém o helper seguro para chamadores que já abriram uma transação. O
    modo imediato serializa a reivindicação/persistência concorrente antes da primeira
    escrita, sem manter o bloqueio durante chamadas de rede.
    """
    if conn.in_transaction:
        savepoint = f"synditracker_{next(_SAVEPOINT_IDS)}"
        conn.execute(f"SAVEPOINT {savepoint}")
        try:
            yield
        except BaseException:
            conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            raise
        else:
            conn.execute(f"RELEASE SAVEPOINT {savepoint}")
        return

    conn.execute("BEGIN IMMEDIATE" if imediata else "BEGIN")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")
