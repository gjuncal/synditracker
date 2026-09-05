"""Aceite do Marco 2: catálogo GET-only, filtros e export usam a mesma view."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "catalogo.db")


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('fonte-br', 'https://example.test', 'Exemplo', 'pt', 1, 24)"
    )
    conn.execute(
        "INSERT INTO evento (tipo_repertorio, data_inicio, status_verificacao, criado_em, criado_por) "
        "VALUES ('greve_total', '2025-05-01', 'proposto', ?, 'pipeline')",
        (_agora(),),
    )
    conn.execute("INSERT INTO evento_local (evento_id, pais) VALUES (1, 'BR')")
    conn.execute(
        "INSERT INTO documento (fonte_id, url_canonica, content_hash, titulo, texto, idioma, coletado_em, evento_id) "
        "VALUES (1, 'https://example.test/greve', 'catalogo-1', 'Greve no Brasil', 'Trabalhadores em greve.', 'pt', ?, 1)",
        (_agora(),),
    )
    conn.commit()
    conn.close()
    return TestClient(create_app(settings, codificador_id="humano:teste", codificador_rotulo="Teste"))


def test_explorador_filtra_evento_e_conserva_estado_na_url(client: TestClient) -> None:
    resposta = client.get("/explorar?status=proposto&pais=BR")
    assert resposta.status_code == 200
    assert "Greve no Brasil" in resposta.text
    assert "status=proposto" in resposta.text
    assert "Explorar dados" in resposta.text


def test_explorador_e_get_only_e_exporta_o_mesmo_total(client: TestClient) -> None:
    assert client.post("/explorar").status_code == 405
    resposta = client.get("/explorar/export.json?status=proposto&pais=BR")
    assert resposta.status_code == 200
    dado = resposta.json()
    assert dado["metadados"]["total"] == 1
    assert len(dado["eventos"]) == 1
    assert dado["eventos"][0]["titulo"] == "Greve no Brasil"


def test_views_do_catalogo_e_proveniencia_legada_explicita(client: TestClient, settings: Settings) -> None:
    conn = connect(settings.resolved_db_path)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM v_documento_catalogo").fetchone()["n"] == 1
        evento = conn.execute("SELECT proveniencia FROM v_evento_catalogo WHERE id = 1").fetchone()
        assert evento["proveniencia"] == "legado"
    finally:
        conn.close()
