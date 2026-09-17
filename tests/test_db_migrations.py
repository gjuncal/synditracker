from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from synditracker.db import migrate
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations, criar_backup_verificado
from synditracker.db.repo import table_counts


def test_init_aplica_todas_as_migracoes_em_ordem(tmp_path: Path) -> None:
    conn = connect(tmp_path / "novo.db")
    aplicadas = apply_migrations(conn)
    # 004 fica reservada para M2.8 (memória de recorrência), GATEADA — não implementada
    # ainda (CLAUDE.md decisão travada #9). O gap é intencional, não um buraco.
    # 006 corrige v_cobertura_idioma (agrupa por documento.idioma, não fonte.idioma).
    # 007 abre o laço de aprendizado; 008 fixa baseline e verdade operacional;
    # 009 adiciona heartbeat e encadeamento de retries das runs; 010 cria o catálogo;
    # 011 versiona rodada/item/julgamento de QA e o gate de calibração;
    # 012 consolida diagnóstico, métricas e reivindicação concorrente do Sorter;
    # 013 implementa fila/orçamentos/auditoria do M4;
    # 014 separa corpus e respostas de benchmark da produção (M5);
    # 015 adiciona shadow; 016 torna avaliações B/C explícitas e auditáveis.
    assert aplicadas == [1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16]
    versoes = {row["versao"] for row in conn.execute("SELECT versao FROM schema_version")}
    assert versoes == {1, 2, 3, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}
    conn.close()


def test_codificacao_tem_coluna_subdimensao(migrated_conn: sqlite3.Connection) -> None:
    colunas = {row["name"] for row in migrated_conn.execute("PRAGMA table_info(codificacao)")}
    assert "subdimensao" in colunas


def test_migracao_016_registra_estado_e_avaliacao_sem_rotulo(
    migrated_conn: sqlite3.Connection,
) -> None:
    colunas = {row["name"] for row in migrated_conn.execute("PRAGMA table_info(codificacao)")}
    assert {"estado", "justificativa_modelo"} <= colunas
    tabelas = {
        row["name"]
        for row in migrated_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "avaliacao_pra" in tabelas


def test_migracao_e_idempotente(tmp_path: Path) -> None:
    conn = connect(tmp_path / "novo.db")
    apply_migrations(conn)
    segunda_rodada = apply_migrations(conn)
    assert segunda_rodada == []
    conn.close()


def test_upgrade_9_para_10_preserva_evento_e_cria_catalogo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = connect(tmp_path / "schema-9.db")
    arquivos = migrate._migration_files()
    for versao, arquivo in arquivos:
        if versao > 9:
            continue
        conn.executescript(arquivo.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO schema_version (versao, aplicado_em) VALUES (?, ?)",
            (versao, "2026-01-01T00:00:00+00:00"),
        )
    conn.execute(
        "INSERT INTO evento (tipo_repertorio, criado_em, criado_por) "
        "VALUES ('greve_total', '2026-01-01T00:00:00+00:00', 'teste')"
    )
    monkeypatch.setattr(
        migrate,
        "_migration_files",
        lambda: [(versao, arquivo) for versao, arquivo in arquivos if versao <= 10],
    )

    assert apply_migrations(conn) == [10]
    assert conn.execute("SELECT COUNT(*) FROM v_evento_catalogo").fetchone()[0] == 1
    assert conn.execute("SELECT MAX(versao) FROM schema_version").fetchone()[0] == 10
    conn.close()


def test_migracao_e_registro_de_versao_sao_atomicos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pasta = tmp_path / "migrations"
    pasta.mkdir()
    (pasta / "001_falha.sql").write_text(
        """CREATE TABLE schema_version (
             versao INTEGER PRIMARY KEY, aplicado_em TEXT NOT NULL
           ) STRICT;
           CREATE TABLE nao_pode_sobrar (id INTEGER PRIMARY KEY) STRICT;
           SELECT * FROM tabela_inexistente;""",
        encoding="utf-8",
    )
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", pasta)
    conn = connect(tmp_path / "falha.db")

    with pytest.raises(sqlite3.OperationalError, match="tabela_inexistente"):
        apply_migrations(conn)

    tabelas = {
        row["name"]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert "schema_version" not in tabelas
    assert "nao_pode_sobrar" not in tabelas
    conn.close()


def test_backup_sqlite_inclui_wal_e_e_verificado(tmp_path: Path) -> None:
    origem = connect(tmp_path / "origem.db")
    apply_migrations(origem)
    origem.execute(
        """INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h)
           VALUES ('wal', 'https://exemplo.test', 'Exemplo', 'pt', 1, 24)"""
    )
    destino = tmp_path / "backup" / "copia.db"

    verificacao = criar_backup_verificado(origem, destino)

    copia = connect(destino)
    assert copia.execute("SELECT COUNT(*) FROM fonte").fetchone()[0] == 1
    assert copia.execute("SELECT MAX(versao) FROM schema_version").fetchone()[0] == 16
    assert verificacao.integridade == "ok"
    assert verificacao.tabelas_conferidas > 0
    copia.close()
    origem.close()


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
