"""Relatório sanitizado e reproduzível do estado do banco (M0.1)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path


@dataclass(frozen=True)
class Baseline:
    gerado_em: str
    tipo_base: str
    db_modificado_em: str | None
    schema_versoes: list[int]
    hash_schema: str
    hash_config: str | None
    contadores: dict[str, int]


def gerar(
    conn: sqlite3.Connection,
    *,
    db_path: Path | None = None,
    config_paths: tuple[Path, ...] = (),
) -> Baseline:
    """Não lê textos, URLs, caminhos nem configurações: só schema e contagens."""
    versoes = [
        int(row["versao"])
        for row in conn.execute("SELECT versao FROM schema_version ORDER BY versao")
    ]
    schema = "\n".join(
        str(row["sql"] or "")
        for row in conn.execute(
            "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
        )
    )
    tabelas = ("fonte", "documento", "evento", "campanha", "llm_call", "varredura")
    contadores = {
        nome: int(conn.execute(f"SELECT COUNT(*) FROM {nome}").fetchone()[0])  # noqa: S608
        for nome in tabelas
    }
    contadores["eventos_propostos"] = int(
        conn.execute(
            "SELECT COUNT(*) FROM evento WHERE status_verificacao = 'proposto'"
        ).fetchone()[0]
    )
    contadores["eventos_ratificados"] = int(
        conn.execute(
            "SELECT COUNT(*) FROM evento WHERE status_verificacao = 'ratificado'"
        ).fetchone()[0]
    )
    contadores["eventos_sem_data"] = int(
        conn.execute("SELECT COUNT(*) FROM evento WHERE data_inicio IS NULL").fetchone()[0]
    )
    contadores["fontes_ativas"] = int(
        conn.execute("SELECT COUNT(*) FROM fonte WHERE ativa = 1").fetchone()[0]
    )
    tipo = "fixture" if db_path and "test" in db_path.name.lower() else "base_local"
    config = b"".join(
        path.read_bytes() for path in sorted(config_paths) if path.is_file()
    )
    modificado_em = None
    if db_path and db_path.exists():
        modificado_em = datetime.fromtimestamp(db_path.stat().st_mtime, UTC).isoformat()
    return Baseline(
        gerado_em=datetime.now(UTC).isoformat(), tipo_base=tipo,
        db_modificado_em=modificado_em, schema_versoes=versoes,
        hash_schema=hashlib.sha256(schema.encode()).hexdigest(),
        hash_config=hashlib.sha256(config).hexdigest() if config else None,
        contadores=contadores,
    )


def para_json(baseline: Baseline) -> str:
    return json.dumps(asdict(baseline), ensure_ascii=False, indent=2, sort_keys=True)
