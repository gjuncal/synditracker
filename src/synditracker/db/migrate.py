"""Runner de migrações. Aplica migrations/NNN_*.sql em ordem, registrando em schema_version."""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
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


def pending_versions(conn: sqlite3.Connection) -> list[int]:
    applied = _applied_versions(conn)
    return [version for version, _ in _migration_files() if version not in applied]


@dataclass(frozen=True)
class BackupVerificado:
    path: Path
    integridade: str
    tabelas_conferidas: int


def _contagens_backup(conn: sqlite3.Connection) -> dict[str, int]:
    tabelas = [
        str(row["name"])
        for row in conn.execute(
            """SELECT name FROM sqlite_master
               WHERE type = 'table' AND name NOT LIKE 'sqlite_%'
                 AND name NOT LIKE '%_fts_%' AND name <> 'documento_fts'
               ORDER BY name"""
        )
    ]
    return {
        tabela: int(
            conn.execute(f'SELECT COUNT(*) FROM "{tabela.replace(chr(34), chr(34) * 2)}"')
            .fetchone()[0]
        )
        for tabela in tabelas
    }


def criar_backup_verificado(conn: sqlite3.Connection, path: Path) -> BackupVerificado:
    """Cria snapshot consistente inclusive em WAL e valida antes de anunciá-lo."""
    if path.exists():
        raise FileExistsError(f"backup já existe: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    destino = sqlite3.connect(path)
    destino.row_factory = sqlite3.Row
    try:
        conn.backup(destino)
        integridade = str(destino.execute("PRAGMA integrity_check").fetchone()[0])
        if integridade != "ok":
            raise sqlite3.DatabaseError(f"backup falhou no integrity_check: {integridade}")
        fk = destino.execute("PRAGMA foreign_key_check").fetchall()
        if fk:
            raise sqlite3.IntegrityError(f"backup contém {len(fk)} violação(ões) de FK")
        origem = _contagens_backup(conn)
        copia = _contagens_backup(destino)
        if origem != copia:
            raise sqlite3.DatabaseError("contagens do backup não conferem com a origem")
    finally:
        destino.close()
    return BackupVerificado(path=path, integridade=integridade, tabelas_conferidas=len(origem))


def apply_migrations(conn: sqlite3.Connection, *, backup_path: Path | None = None) -> list[int]:
    """Aplica migrações pendentes. Retorna as versões recém-aplicadas."""
    applied = _applied_versions(conn)
    pendentes = pending_versions(conn)
    if pendentes and backup_path is not None:
        criar_backup_verificado(conn, backup_path)
    newly_applied: list[int] = []
    for version, path in _migration_files():
        if version in applied:
            continue
        sql = path.read_text(encoding="utf-8")
        try:
            # `executescript` em autocommit confirma a transação anterior antes de
            # começar. Colocar BEGIN no próprio script mantém DDL e versão na mesma
            # unidade; o INSERT parametrizado e o COMMIT continuam nessa transação.
            conn.executescript(f"BEGIN IMMEDIATE;\n{sql}")
            conn.execute(
                "INSERT INTO schema_version (versao, aplicado_em) VALUES (?, ?)",
                (version, datetime.now(UTC).isoformat()),
            )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        newly_applied.append(version)
    return newly_applied
