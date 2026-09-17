"""db/repo.py — consultas de candidatos para Camada B/C (process --stage pra_b/pra_c)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from synditracker.db import repo


def _agora() -> str:
    return datetime.now(UTC).isoformat()


_CONTADOR = [0]


def _seed_evento_com_doc(
    conn: sqlite3.Connection, *, texto: str = "Trabalhadores em greve."
) -> int:
    _CONTADOR[0] += 1
    n = _CONTADOR[0]
    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES (?, ?, 'Teste', 'pt', 1, 24)",
        (f"teste-{n}", f"http://x/{n}"),
    )
    fonte_id = conn.execute("SELECT id FROM fonte WHERE slug = ?", (f"teste-{n}",)).fetchone()["id"]
    evento_id = repo.inserir_evento(
        conn, tipo_repertorio="greve_total", data_inicio="2026-08-01", data_fim="2026-08-01",
        escala=None, criado_em=_agora(), criado_por="teste",
    )
    conn.execute(
        "UPDATE evento SET status_verificacao = 'proposto' WHERE id = ?", (evento_id,)
    )
    doc_id = repo.inserir_documento(
        conn, fonte_id=fonte_id, url_canonica=f"http://x/{n}/1", content_hash=f"h{n}",
        titulo="t", texto=texto, data_pub="2026-08-01", idioma="pt", coletado_em=_agora(),
    )
    repo.vincular_documento_evento(conn, doc_id, evento_id)
    repo.adicionar_evento_local(conn, evento_id, pais="BR")
    return evento_id


def test_eventos_pendentes_camada_b_encontra_evento_sem_codificacao(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _seed_evento_com_doc(migrated_conn)
    pendentes = repo.eventos_pendentes_camada_b(migrated_conn)
    assert [e.evento_id for e in pendentes] == [evento_id]
    assert pendentes[0].tipo_repertorio == "greve_total"
    assert pendentes[0].paises == ("BR",)
    assert "greve" in pendentes[0].texto.lower()


def test_eventos_pendentes_camada_b_ignora_ja_processado(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _seed_evento_com_doc(migrated_conn)
    repo.upsert_codificador(migrated_conn, id="pipeline:deepseek/v4", tipo="llm", rotulo="x")
    repo.inserir_codificacao(
        migrated_conn, evento_id=evento_id, camada="B", valor="estrutural", modo="mobiliza",
        codificador_id="pipeline:deepseek/v4", codebook_versao="0.1.0", criado_em=_agora(),
    )
    assert repo.eventos_pendentes_camada_b(migrated_conn) == []


def test_eventos_pendentes_camada_b_ignora_evento_sem_documento_com_texto(
    migrated_conn: sqlite3.Connection,
) -> None:
    conn = migrated_conn
    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('teste', 'http://x', 'Teste', 'pt', 1, 24)"
    )
    repo.inserir_evento(
        conn, tipo_repertorio="greve_total", data_inicio="2026-08-01", data_fim="2026-08-01",
        escala=None, criado_em=_agora(), criado_por="teste",
    )
    assert repo.eventos_pendentes_camada_b(conn) == []


def test_eventos_pendentes_camada_b_ignora_status_rejeitado(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _seed_evento_com_doc(migrated_conn)
    migrated_conn.execute(
        "UPDATE evento SET status_verificacao = 'rejeitado' WHERE id = ?", (evento_id,)
    )
    assert repo.eventos_pendentes_camada_b(migrated_conn) == []


def _seed_campanha(conn: sqlite3.Connection) -> int:
    evento_a = _seed_evento_com_doc(conn, texto="Greve no Brasil.")
    evento_b = _seed_evento_com_doc(conn, texto="Greve na Alemanha.")
    conn.execute(
        "UPDATE evento SET status_verificacao = 'ratificado' WHERE id IN (?, ?)",
        (evento_a, evento_b),
    )
    campanha_id = repo.inserir_campanha(
        conn, nome="Empresa Exemplo — campanha", corpo_coordenador_id=None,
        evidencia_coordenacao="2 eventos, sem ator comum — possível coincidência.",
    )
    repo.vincular_campanha_evento(conn, campanha_id, evento_a)
    repo.vincular_campanha_evento(conn, campanha_id, evento_b)
    return campanha_id


def test_campanhas_pendentes_camada_c_encontra_campanha(
    migrated_conn: sqlite3.Connection,
) -> None:
    campanha_id = _seed_campanha(migrated_conn)
    pendentes = repo.campanhas_pendentes_camada_c(migrated_conn)
    assert [c.campanha_id for c in pendentes] == [campanha_id]
    assert "coincidência" in pendentes[0].evidencia_coordenacao
    assert len(pendentes[0].evidencias) == 2
    assert {e.texto for e in pendentes[0].evidencias} == {
        "Greve no Brasil.", "Greve na Alemanha."
    }


def test_campanhas_pendentes_camada_c_ignora_ja_processada(
    migrated_conn: sqlite3.Connection,
) -> None:
    campanha_id = _seed_campanha(migrated_conn)
    repo.upsert_codificador(migrated_conn, id="pipeline:deepseek/v4", tipo="llm", rotulo="x")
    repo.inserir_codificacao(
        migrated_conn, campanha_id=campanha_id, camada="C", valor="articulacao",
        codificador_id="pipeline:deepseek/v4", codebook_versao="0.1.0", criado_em=_agora(),
    )
    assert repo.campanhas_pendentes_camada_c(migrated_conn) == []
