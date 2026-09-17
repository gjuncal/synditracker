"""Aceite do Marco 2: catálogo GET-only, filtros e export usam a mesma view."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from starlette.testclient import TestClient

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.review import catalog
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
        config_dir=base.config_dir,
        data_dir=tmp_path,
        db_path=tmp_path / "catalogo.db",
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('fonte-br', 'https://example.test', 'Exemplo', 'pt', 1, 24)"
    )
    conn.execute(
        "INSERT INTO evento "
        "(tipo_repertorio, data_inicio, status_verificacao, criado_em, criado_por) "
        "VALUES ('greve_total', '2025-05-01', 'proposto', ?, 'pipeline')",
        (_agora(),),
    )
    conn.execute("INSERT INTO evento_local (evento_id, pais) VALUES (1, 'BR')")
    conn.execute(
        "INSERT INTO documento "
        "(fonte_id, url_canonica, content_hash, titulo, texto, idioma, "
        "coletado_em, evento_id) VALUES "
        "(1, 'https://example.test/greve', 'catalogo-1', 'Greve no Brasil', "
        "'Trabalhadores em greve.', 'pt', ?, 1)",
        (_agora(),),
    )
    conn.commit()
    conn.close()
    return TestClient(
        create_app(settings, codificador_id="humano:teste", codificador_rotulo="Teste")
    )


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
    assert dado["metadados"]["schema_versao"] == 16
    assert dado["metadados"]["snapshot_iniciado_em"]
    assert dado["metadados"]["sqlite_data_version"] >= 1
    assert len(dado["eventos"]) == 1
    assert dado["eventos"][0]["titulo"] == "Greve no Brasil"


def test_views_do_catalogo_e_proveniencia_legada_explicita(
    client: TestClient, settings: Settings
) -> None:
    conn = connect(settings.resolved_db_path)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM v_documento_catalogo").fetchone()["n"] == 1
        evento = conn.execute("SELECT proveniencia FROM v_evento_catalogo WHERE id = 1").fetchone()
        assert evento["proveniencia"] == "legado"
    finally:
        conn.close()


def _inserir_fonte(conn: sqlite3.Connection, slug: str, idioma: str = "pt") -> int:
    cursor = conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES (?, ?, ?, ?, 1, 24)",
        (slug, f"https://{slug}.test", slug, idioma),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def _inserir_evento(conn: sqlite3.Connection, pais: str) -> int:
    evento_id = repo.inserir_evento(
        conn,
        tipo_repertorio="greve_total",
        data_inicio="2025-05-01",
        data_fim=None,
        escala=None,
        criado_em=_agora(),
        criado_por="teste",
    )
    conn.execute(
        "INSERT INTO evento_local (evento_id, pais) VALUES (?, ?)",
        (evento_id, pais),
    )
    return evento_id


def _inserir_doc(
    conn: sqlite3.Connection,
    fonte_id: int,
    sequencia: int,
    idioma: str,
    evento_id: int | None,
) -> int:
    documento_id = repo.inserir_documento(
        conn,
        fonte_id=fonte_id,
        url_canonica=f"https://docs.test/{sequencia}",
        content_hash=f"catalogo-{sequencia}",
        titulo=f"Documento {sequencia}",
        texto="Conteúdo público",
        data_pub="2025-05-01",
        idioma=idioma,
        dominio="noticias.test",
        coletado_em=_agora(),
    )
    if evento_id is not None:
        repo.vincular_documento_evento(conn, documento_id, evento_id)
    return documento_id


def test_contadores_usam_entidades_distintas_e_documento_solto_permanece_visivel(
    migrated_conn: sqlite3.Connection,
) -> None:
    fonte = _inserir_fonte(migrated_conn, "fonte-a")
    outra_fonte = _inserir_fonte(migrated_conn, "fonte-b", "en")
    brasil = _inserir_evento(migrated_conn, "BR")
    argentina = _inserir_evento(migrated_conn, "AR")
    _inserir_doc(migrated_conn, fonte, 1, "pt", brasil)
    _inserir_doc(migrated_conn, fonte, 2, "en", brasil)
    _inserir_doc(migrated_conn, fonte, 3, "pt", argentina)
    documento_solto = _inserir_doc(migrated_conn, outra_fonte, 4, "en", None)
    migrated_conn.execute("INSERT INTO campanha (nome) VALUES ('Campanha fora do recorte')")
    migrated_conn.execute(
        "INSERT INTO campanha_evento (campanha_id, evento_id) VALUES (1, ?)",
        (argentina,),
    )

    filtros = catalog.FiltrosCatalogo(pais="BR")
    contadores = catalog.contadores(migrated_conn, filtros)
    assert contadores["acoes"] == 1
    assert contadores["documentos"] == 2
    assert contadores["fontes"] == 1
    assert contadores["fontes_independentes"] == 1
    assert contadores["campanhas"] == 0
    assert contadores["um_documento"] == 0
    assert contadores["uma_fonte"] == 1

    relacionados = catalog.FiltrosCatalogo(pais="BR", relacionadas="sim")
    assert catalog.total_entidade(migrated_conn, relacionados, "documentos") == 2
    todos = catalog.listar_entidade(
        migrated_conn, catalog.FiltrosCatalogo(por_pagina=100), "documentos"
    )
    assert documento_solto in {linha["id"] for linha in todos}


def test_faceta_multivalor_e_filtro_idioma_sao_exatos(
    migrated_conn: sqlite3.Connection,
) -> None:
    fonte = _inserir_fonte(migrated_conn, "fonte-a")
    bilingue = _inserir_evento(migrated_conn, "BR")
    somente_pt_br = _inserir_evento(migrated_conn, "BR")
    _inserir_doc(migrated_conn, fonte, 1, "pt", bilingue)
    _inserir_doc(migrated_conn, fonte, 2, "en", bilingue)
    _inserir_doc(migrated_conn, fonte, 3, "pt-BR", somente_pt_br)

    idiomas = {
        linha["valor"]: linha["n"]
        for linha in catalog.facetas(migrated_conn, catalog.FiltrosCatalogo(pais="BR"))["idioma"]
    }
    assert idiomas == {"en": 1, "pt": 1, "pt-BR": 1}
    assert catalog.total_eventos(migrated_conn, catalog.FiltrosCatalogo(idioma="pt")) == 1


def test_url_preserva_paginacao_ordenacao_e_remove_filtro() -> None:
    filtros = catalog.FiltrosCatalogo(
        pais="BR", pagina=3, por_pagina=50, ordenar="confianca", direcao="asc"
    )
    consulta = parse_qs(urlsplit(filtros.url(status="proposto")).query)
    assert consulta == {
        "pais": ["BR"],
        "status": ["proposto"],
        "pagina": ["3"],
        "por_pagina": ["50"],
        "ordenar": ["confianca"],
        "direcao": ["asc"],
    }
    assert "pais" not in parse_qs(urlsplit(filtros.url_sem("pais")).query)


def test_escore_sem_calibrador_nao_e_probabilidade_e_correcao_humana_desvincula_llm(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _inserir_evento(migrated_conn, "BR")
    repo.upsert_codificador(migrated_conn, id="llm:teste", tipo="llm", rotulo="LLM")
    repo.upsert_codificador(migrated_conn, id="humano:teste", tipo="humano", rotulo="Humano")
    repo.marcar_roteamento_evento(
        migrated_conn,
        evento_id,
        rota="proposto",
        confianca_crua=0.81,
        confianca_calibrada=0.74,
        vertical_foco=False,
    )
    repo.inserir_codificacao(
        migrated_conn,
        evento_id=evento_id,
        camada="A",
        valor="greve_total",
        codificador_id="llm:teste",
        confianca=0.81,
        codebook_versao="cb@1",
        criado_em="2025-05-01T10:00:00+00:00",
    )
    linha = migrated_conn.execute(
        "SELECT * FROM v_evento_catalogo WHERE id = ?", (evento_id,)
    ).fetchone()
    assert linha["confianca_calibrada"] is None
    assert linha["escore_roteamento"] == pytest.approx(0.74)
    assert linha["confianca_tipo"] == "escore_roteamento_nao_calibrado"

    repo.inserir_codificacao(
        migrated_conn,
        evento_id=evento_id,
        camada="A",
        valor="paralisacao",
        codificador_id="humano:teste",
        codebook_versao="cb@1",
        criado_em="2025-05-01T11:00:00+00:00",
    )
    corrigida = migrated_conn.execute(
        "SELECT * FROM v_evento_catalogo WHERE id = ?", (evento_id,)
    ).fetchone()
    assert corrigida["categoria_efetiva"] == "paralisacao"
    assert corrigida["proveniencia"] == "humano"
    assert corrigida["modelo"] is None
    assert corrigida["confianca_tipo"] is None


def test_regiao_versionada_multivalor_e_desconhecida(
    migrated_conn: sqlite3.Connection,
) -> None:
    multirregional = _inserir_evento(migrated_conn, "BR")
    migrated_conn.execute(
        "INSERT INTO evento_local (evento_id, pais) VALUES (?, 'DE')",
        (multirregional,),
    )
    _inserir_evento(migrated_conn, "ZZ")
    repo.inserir_evento(
        migrated_conn,
        tipo_repertorio="paralisacao",
        data_inicio=None,
        data_fim=None,
        escala=None,
        criado_em=_agora(),
        criado_por="teste",
    )

    linha = migrated_conn.execute(
        "SELECT regiao FROM v_evento_catalogo WHERE id = ?", (multirregional,)
    ).fetchone()
    assert linha["regiao"] == "america_latina_caribe, europa"
    assert migrated_conn.execute(
        "SELECT DISTINCT versao FROM catalogo_regiao_pais"
    ).fetchone()["versao"] == "synditracker-regioes-v1"

    regioes = {
        row["valor"]: row["n"]
        for row in catalog.facetas(migrated_conn, catalog.FiltrosCatalogo())["regiao"]
    }
    assert regioes == {
        "america_latina_caribe": 1,
        "desconhecida": 2,
        "europa": 1,
    }
    assert catalog.total_eventos(
        migrated_conn, catalog.FiltrosCatalogo(regiao="europa")
    ) == 1
    assert catalog.total_eventos(
        migrated_conn, catalog.FiltrosCatalogo(regiao="desconhecida")
    ) == 2


def test_periodo_usa_intersecao_inclusiva_e_precisao_parcial(
    migrated_conn: sqlite3.Connection,
) -> None:
    def evento(data_inicio: str | None, data_fim: str | None = None) -> int:
        return repo.inserir_evento(
            migrated_conn,
            tipo_repertorio="greve_total",
            data_inicio=data_inicio,
            data_fim=data_fim,
            escala=None,
            criado_em=_agora(),
            criado_por="teste",
        )

    intervalo = evento("2025-01-10", "2025-02-10")
    anual = evento("2024")
    mensal = evento("2025-03")
    evento(None)

    assert catalog.total_eventos(
        migrated_conn, catalog.FiltrosCatalogo(inicio="2025-02-10", fim="2025-02-10")
    ) == 1
    assert catalog.total_eventos(
        migrated_conn, catalog.FiltrosCatalogo(inicio="2024-06-01", fim="2024-06-30")
    ) == 1
    assert catalog.total_eventos(
        migrated_conn, catalog.FiltrosCatalogo(inicio="2025-03-31", fim="2025-03-31")
    ) == 1
    datas = {
        row["id"]: (row["data_intervalo_inicio"], row["data_intervalo_fim"], row["data_precisao"])
        for row in migrated_conn.execute(
            "SELECT id, data_intervalo_inicio, data_intervalo_fim, data_precisao "
            "FROM v_evento_catalogo"
        )
    }
    assert datas[intervalo] == ("2025-01-10", "2025-02-10", "dia")
    assert datas[anual] == ("2024-01-01", "2024-12-31", "ano")
    assert datas[mensal] == ("2025-03-01", "2025-03-31", "mes")
    with pytest.raises(ValueError, match="posterior"):
        catalog.filtros_de_query({"inicio": "2025-02-01", "fim": "2025-01-01"})


def test_entidades_nao_param_em_250_e_paginam(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _inserir_evento(migrated_conn, "BR")
    fonte_id = _inserir_fonte(migrated_conn, "fonte-escala")
    agora = _agora()
    migrated_conn.executemany(
        """INSERT INTO documento
           (fonte_id, url_canonica, content_hash, titulo, texto, idioma,
            coletado_em, evento_id)
           VALUES (?, ?, ?, ?, 'texto', 'pt', ?, ?)""",
        (
            (
                fonte_id,
                f"https://escala.test/{indice}",
                f"escala-{indice}",
                f"Documento {indice}",
                agora,
                evento_id,
            )
            for indice in range(251)
        ),
    )
    migrated_conn.executemany(
        "INSERT INTO campanha (nome) VALUES (?)",
        ((f"Campanha {indice}",) for indice in range(251)),
    )
    migrated_conn.execute(
        "INSERT INTO campanha_evento (campanha_id, evento_id) "
        "SELECT id, ? FROM campanha",
        (evento_id,),
    )
    migrated_conn.executemany(
        """INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h)
           VALUES (?, ?, 'Escala', 'pt', 1, 24)""",
        (
            (f"fonte-extra-{indice}", f"https://fonte-extra-{indice}.test")
            for indice in range(250)
        ),
    )

    pagina_final = catalog.FiltrosCatalogo(pagina=3, por_pagina=100)
    assert catalog.total_entidade(migrated_conn, pagina_final, "documentos") == 251
    assert len(catalog.listar_entidade(migrated_conn, pagina_final, "documentos")) == 51
    assert catalog.total_entidade(migrated_conn, pagina_final, "campanhas") == 251
    assert len(catalog.listar_entidade(migrated_conn, pagina_final, "campanhas")) == 51
    assert catalog.total_entidade(migrated_conn, pagina_final, "fontes") == 251
    assert len(catalog.listar_entidade(migrated_conn, pagina_final, "fontes")) == 51


def test_navegacao_acessivel_preserva_recorte_e_csv_protege_formula(
    client: TestClient, settings: Settings
) -> None:
    pagina = client.get("/explorar?status=proposto&pais=BR&por_pagina=50")
    assert pagina.status_code == 200
    assert "relacionadas=sim" in pagina.text
    assert "por_pagina=50" in pagina.text
    assert 'scope="col"' in pagina.text
    assert 'label for="regiao"' in pagina.text

    conn = connect(settings.resolved_db_path)
    conn.execute("UPDATE documento SET titulo = '=HYPERLINK(\"x\")' WHERE id = 1")
    conn.commit()
    conn.close()
    csv = client.get("/explorar/export.csv?status=proposto&pais=BR")
    assert csv.status_code == 200
    assert "'=HYPERLINK" in csv.text


def test_export_recusa_materializacao_acima_do_limite(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(catalog, "MAX_EVENTOS_EXPORTACAO", 0)
    resposta = client.get("/explorar/export.json")
    assert resposta.status_code == 413
    assert "limite" in resposta.json()["detail"]
