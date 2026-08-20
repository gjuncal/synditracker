"""Runner de migrações. Aplica migrations/NNN_*.sql em ordem, registrando em schema_version."""

from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_VERSION_RE = re.compile(r"^(\d+)_")


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    exists = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    ).fetchone()
    if not exists:
        return set()
    rows = conn.execute("SELECT versao FROM schema_version").fetchall()
    return {row["versao"] for row in rows}


def _migration_files() -> list[tuple[int, Path]]:
    files: list[tuple[int, Path]] = []
    for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
        match = _VERSION_RE.match(path.name)
        if not match:
            continue
        files.append((int(match.group(1)), path))
    return sorted(files, key=lambda item: item[0])


def apply_migrations(conn: sqlite3.Connection) -> list[int]:
    """Aplica migrações pendentes. Retorna as versões recém-aplicadas."""
    applied = _applied_versions(conn)
    newly_applied: list[int] = []
    for version, path in _migration_files():
        if version in applied:
            continue
        sql = path.read_text(encoding="utf-8")
        conn.executescript(sql)
        conn.execute(
            "INSERT INTO schema_version (versao, aplicado_em) VALUES (?, ?)",
            (version, datetime.now(UTC).isoformat()),
        )
        newly_applied.append(version)
    return newly_applied
