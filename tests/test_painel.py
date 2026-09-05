"""M9.1 — DASHBOARD.md. Aceite: painel vazio não quebra (mostra "sem dados", não erro);
Tela Qualidade reproduz o mesmo α de /concordancia; export CSV/JSON funciona."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
    # data_dir em tmp_path: `ui_config_path`/`raw_data_dir` derivam dele, e sem
    # isolar o teste escreve no data/ real do repositório (era o caso — o
    # ui_config.json de quem roda a suíte era sobrescrito por
    # test_config_*). Com a coleta automática isso passou a ter dente:
    # `create_app` lê essa preferência e subiria uma thread de agendador por
    # app montado se a máquina do dev estivesse com a coleta ligada.
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "painel.db"
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.close()
    app = create_app(settings, codificador_id="humano:teste", codificador_rotulo="teste")
    return TestClient(app)


def test_pulso_com_banco_vazio_nao_quebra(client: TestClient) -> None:
    resposta = client.get("/painel")
    assert resposta.status_code == 200
    assert "sem dados" in resposta.text.lower() or "Nenhuma varredura" in resposta.text


def test_qualidade_com_banco_vazio_mostra_sem_amostra(client: TestClient) -> None:
    resposta = client.get("/painel/qualidade")
    assert resposta.status_code == 200
    assert "sem dados" in resposta.text.lower() or "Nenhuma amostra" in resposta.text


def test_fila_dirigida_nao_seleciona_rodada_como_estimativa(client: TestClient) -> None:
    resposta = client.post(
        "/painel/qualidade/amostrar",
        data={"tipo": "dirigida", "semente": "42"},
        follow_redirects=False,
    )

    assert resposta.status_code == 303
    assert "rodada_criada=" in resposta.headers["location"]
    assert "?rodada=" not in resposta.headers["location"]


def test_qualidade_reproduz_mesmo_alpha_de_concordancia(
    client: TestClient, settings: Settings
) -> None:
    conn = connect(settings.resolved_db_path)
    conn.execute(
        "INSERT INTO evento (tipo_repertorio, data_inicio, criado_em, criado_por) "
        "VALUES ('greve_total', '2025-11-20', ?, 'teste')",
        (_agora(),),
    )
    evento_id = conn.execute("SELECT id FROM evento").fetchone()["id"]
    repo.upsert_codificador(conn, id="humano:a", tipo="humano", rotulo="A")
    repo.upsert_codificador(conn, id="humano:b", tipo="humano", rotulo="B")
    for cod, valor in (("humano:a", "greve_total"), ("humano:b", "greve_total")):
        repo.inserir_codificacao(
            conn, evento_id=evento_id, camada="A", valor=valor, codificador_id=cod,
            codebook_versao="0.1.0", criado_em=_agora(),
        )
    conn.commit()
    conn.close()

    r_concordancia = client.get("/concordancia")
    r_qualidade = client.get("/painel/qualidade")
    assert r_concordancia.status_code == 200
    assert r_qualidade.status_code == 200

    # Ambos mostram alpha=1.000 (acordo perfeito trivial: um só valor no domínio)
    assert "1.000" in r_concordancia.text
    assert "1.000" in r_qualidade.text


def test_export_csv_traz_cabecalho_de_proveniencia(client: TestClient) -> None:
    resposta = client.get("/painel/export/eventos.csv")
    assert resposta.status_code == 200
    assert resposta.headers["content-type"].startswith("text/csv")
    assert "# proveniencia:" in resposta.text
    assert "# taxa_erro_medida:" in resposta.text


def test_export_json_traz_metadados_de_proveniencia(client: TestClient) -> None:
    resposta = client.get("/painel/export/eventos.json")
    assert resposta.status_code == 200
    dado = resposta.json()
    assert "metadados" in dado
    assert "proveniencia" in dado["metadados"]
    assert "eventos" in dado


def test_pulso_mostra_funil_e_link_de_export(client: TestClient) -> None:
    resposta = client.get("/painel")
    assert "Coletados" in resposta.text
    assert "/painel/export/eventos.csv" in resposta.text


def test_rodape_com_eventos_ratificados_e_propostos(
    client: TestClient, settings: Settings
) -> None:
    conn = connect(settings.resolved_db_path)
    conn.execute(
        "INSERT INTO evento (tipo_repertorio, data_inicio, status_verificacao, rota, "
        "criado_em, criado_por) VALUES ('greve_total', '2025-11-20', 'ratificado', "
        "NULL, ?, 'teste')",
        (_agora(),),
    )
    conn.execute(
        "INSERT INTO evento (tipo_repertorio, data_inicio, status_verificacao, rota, "
        "criado_em, criado_por) VALUES ('greve_total', '2025-11-21', 'proposto', "
        "'proposto', ?, 'teste')",
        (_agora(),),
    )
    conn.commit()
    conn.close()

    resposta = client.get("/painel")
    assert "1 ratificados" in resposta.text
    assert "1 propostos" in resposta.text
