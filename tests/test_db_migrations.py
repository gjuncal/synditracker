from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.db.repo import table_counts


def test_init_aplica_todas_as_migracoes_em_ordem(tmp_path: Path) -> None:
    conn = connect(tmp_path / "novo.db")
    aplicadas = apply_migrations(conn)
    # 004 fica reservada para M2.8 (memória de recorrência), GATEADA — não implementada
    # ainda (CLAUDE.md decisão travada #9). O gap é intencional, não um buraco.
    # 006 corrige v_cobertura_idioma (agrupa por documento.idioma, não fonte.idioma).
    # 007 abre o laço de aprendizado; 008 fixa baseline e verdade operacional;
    # 009 adiciona heartbeat e encadeamento de retries das runs; 010 cria o catálogo;
    # 011 versiona rodada/item/julgamento de QA e o gate de calibração.
    assert aplicadas == [1, 2, 3, 5, 6, 7, 8, 9, 10, 11]
    versoes = {row["versao"] for row in conn.execute("SELECT versao FROM schema_version")}
    assert versoes == {1, 2, 3, 5, 6, 7, 8, 9, 10, 11}
    conn.close()


def test_codificacao_tem_coluna_subdimensao(migrated_conn: sqlite3.Connection) -> None:
    colunas = {row["name"] for row in migrated_conn.execute("PRAGMA table_info(codificacao)")}
    assert "subdimensao" in colunas


def test_migracao_e_idempotente(tmp_path: Path) -> None:
    conn = connect(tmp_path / "novo.db")
    apply_migrations(conn)
    segunda_rodada = apply_migrations(conn)
    assert segunda_rodada == []
    conn.close()


def test_pragmas_ativos(migrated_conn: sqlite3.Connection) -> None:
    assert migrated_conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert migrated_conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_table_counts_zero_em_banco_novo(migrated_conn: sqlite3.Connection) -> None:
    counts = table_counts(migrated_conn)
    assert counts["fonte"] == 0
    assert counts["evento"] == 0
    assert set(counts) == {
        "fonte",
        "documento",
        "organizacao",
        "empresa",
        "evento",
        "campanha",
        "codificacao",
        "run",
        "llm_call",
    }


def test_foreign_key_e_respeitada(migrated_conn: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        migrated_conn.execute(
            "INSERT INTO documento (fonte_id, url_canonica, content_hash, coletado_em) "
            "VALUES (999, 'http://x', 'hash', ?)",
            (datetime.now(UTC).isoformat(),),
        )


def test_codificacao_camada_a_exige_evento_sem_campanha(
    migrated_conn: sqlite3.Connection,
) -> None:
    _seed_evento(migrated_conn)
    migrated_conn.execute(
        "INSERT INTO codificador (id, tipo, rotulo) VALUES ('pipeline:test', 'llm', 'teste')"
    )
    # Camada A com campanha_id preenchido deve violar o CHECK
    with pytest.raises(sqlite3.IntegrityError):
        migrated_conn.execute(
            """
            INSERT INTO codificacao
              (evento_id, campanha_id, camada, valor, codificador_id, codebook_versao, criado_em)
            VALUES (1, 1, 'A', 'greve_total', 'pipeline:test', '0.0.0-scaffold', ?)
            """,
            (datetime.now(UTC).isoformat(),),
        )


def test_codificacao_camada_b_exige_modo(migrated_conn: sqlite3.Connection) -> None:
    _seed_evento(migrated_conn)
    migrated_conn.execute(
        "INSERT INTO codificador (id, tipo, rotulo) VALUES ('humano:gja', 'humano', 'GJA')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        migrated_conn.execute(
            """
            INSERT INTO codificacao
              (evento_id, camada, valor, codificador_id, codebook_versao, criado_em)
            VALUES (1, 'B', 'estrutural', 'humano:gja', '0.0.0-scaffold', ?)
            """,
            (datetime.now(UTC).isoformat(),),
        )


def test_codificacao_camada_c_exige_campanha_sem_evento(
    migrated_conn: sqlite3.Connection,
) -> None:
    migrated_conn.execute(
        "INSERT INTO campanha (nome, status_verificacao) VALUES ('Make Amazon Pay', 'proposto')"
    )
    migrated_conn.execute(
        "INSERT INTO codificador (id, tipo, rotulo) VALUES ('humano:gja', 'humano', 'GJA')"
    )
    migrated_conn.execute(
        """
        INSERT INTO codificacao
          (campanha_id, camada, valor, codificador_id, codebook_versao, criado_em)
        VALUES (1, 'C', 'articulacao', 'humano:gja', '0.0.0-scaffold', ?)
        """,
        (datetime.now(UTC).isoformat(),),
    )
    row = migrated_conn.execute("SELECT COUNT(*) AS n FROM codificacao").fetchone()
    assert row["n"] == 1


def test_fts5_trigram_encontra_substring(migrated_conn: sqlite3.Connection) -> None:
    migrated_conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('teste', 'http://x', 'Teste', 'pt', 1, 24)"
    )
    migrated_conn.execute(
        "INSERT INTO documento (fonte_id, url_canonica, content_hash, titulo, texto, coletado_em) "
        "VALUES (1, 'http://x/1', 'hash1', 'Greve na Amazon Cajamar', "
        "'Trabalhadores paralisam centro de distribuicao', ?)",
        (datetime.now(UTC).isoformat(),),
    )
    resultado = migrated_conn.execute(
        "SELECT rowid FROM documento_fts WHERE documento_fts MATCH 'Caja' ORDER BY rank"
    ).fetchall()
    assert len(resultado) == 1


def _seed_evento(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO evento (tipo_repertorio, criado_em, criado_por) "
        "VALUES ('greve_total', ?, 'pipeline')",
        (datetime.now(UTC).isoformat(),),
    )
