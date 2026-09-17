"""Marco 3 — contrato persistente de QA, feedback e calibração versionada."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from synditracker.db import migrate, repo
from synditracker.db.connection import connect
from synditracker.sample import service


def _seed_proposta(
    conn: sqlite3.Connection,
    *,
    indice: int,
    categoria: str = "greve_total",
    confianca: float = 0.5,
    com_proveniencia_m3: bool = True,
) -> int:
    conn.execute(
        "INSERT OR IGNORE INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('fonte-nova', 'https://example.org', 'Exemplo', 'pt', 1, 24)"
    )
    fonte_id = conn.execute("SELECT id FROM fonte WHERE slug='fonte-nova'").fetchone()["id"]
    doc_id = repo.inserir_documento(
        conn,
        fonte_id=fonte_id,
        url_canonica=f"https://example.org/{indice}",
        content_hash=f"hash-{indice}",
        titulo=f"Greve {indice}",
        texto="Trabalhadores iniciaram greve.",
        data_pub="2026-01-01",
        idioma="pt",
        coletado_em="2026-01-01T00:00:00+00:00",
    )
    evento_id = repo.inserir_evento(
        conn,
        tipo_repertorio=categoria,
        data_inicio="2026-01-01",
        data_fim=None,
        escala=None,
        criado_em="2026-01-01T00:00:00+00:00",
        criado_por="pipeline:teste/modelo-v1",
    )
    repo.vincular_documento_evento(conn, doc_id, evento_id)
    repo.adicionar_evento_local(conn, evento_id, pais="BR")
    repo.upsert_codificador(
        conn, id="pipeline:teste/modelo-v1", tipo="llm", rotulo="teste/modelo-v1"
    )
    cursor = conn.execute(
        """
        INSERT INTO llm_call
          (tier, provider, model, prompt_versao, documento_id, json_valido, criado_em)
        VALUES (4, 'teste', 'modelo-v1', 'sorter.jinja@abc', ?, 1, ?)
        """,
        (doc_id, "2026-01-01T00:00:01+00:00"),
    )
    assert cursor.lastrowid is not None
    argumentos = {
        "evento_id": evento_id,
        "camada": "A",
        "valor": categoria,
        "codificador_id": "pipeline:teste/modelo-v1",
        "confianca": confianca,
        "codebook_versao": "0.1.0",
        "criado_em": "2026-01-01T00:00:00+00:00",
    }
    if com_proveniencia_m3:
        repo.inserir_codificacao(
            conn,
            **argumentos,
            llm_call_id=cursor.lastrowid,
            prompt_versao="sorter.jinja@abc",
            schema_versao="AcaoClassificada:v1",
        )
    else:
        conn.execute(
            """
            INSERT INTO codificacao
              (evento_id, camada, valor, codificador_id, confianca,
               codebook_versao, criado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                argumentos["evento_id"],
                argumentos["camada"],
                argumentos["valor"],
                argumentos["codificador_id"],
                argumentos["confianca"],
                argumentos["codebook_versao"],
                argumentos["criado_em"],
            ),
        )
    return evento_id


def test_migracao_011_cria_contratos_versionados(migrated_conn: sqlite3.Connection) -> None:
    tabelas = {
        row["name"]
        for row in migrated_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert {
        "qa_rodada", "amostra_qa", "qa_julgamento", "qa_adjudicacao",
        "feedback_correcao", "calibracao_versao", "calibracao_ativa",
    } <= tabelas
    colunas = {row["name"] for row in migrated_conn.execute("PRAGMA table_info(amostra_qa)")}
    assert {"rodada_id", "proposta_codificacao_id", "probabilidade_inclusao", "versao"} <= colunas
    colunas_codificacao = {
        row["name"] for row in migrated_conn.execute("PRAGMA table_info(codificacao)")
    }
    assert {"llm_call_id", "prompt_versao", "schema_versao"} <= colunas_codificacao


def test_upgrade_10_para_11_preserva_amostra_e_calibracao_legadas(tmp_path: Path) -> None:
    caminho = tmp_path / "legado.db"
    conn = connect(caminho)
    for versao, arquivo in migrate._migration_files():
        if versao > 10:
            continue
        conn.executescript(arquivo.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO schema_version (versao, aplicado_em) VALUES (?, ?)",
            (versao, "2026-01-01T00:00:00+00:00"),
        )
    evento_id = _seed_proposta(conn, indice=99, com_proveniencia_m3=False)
    conn.execute(
        "INSERT INTO amostra_qa (evento_id, estrato, peso, sorteado_em, revisado_em, "
        "veredito, nota) VALUES (?, 'legado', 2.0, ?, ?, 'incorreto', 'nota antiga')",
        (evento_id, "2026-01-01T00:00:00+00:00", "2026-01-02T00:00:00+00:00"),
    )
    conn.execute(
        "INSERT INTO calibracao (alvo, xs, ys, n_treino, ece, treinada_em) "
        "VALUES ('repertorio', '[0.1]', '[0.2]', 200, 0.1, ?)",
        ("2026-01-03T00:00:00+00:00",),
    )
    assert migrate.apply_migrations(conn) == [11, 12, 13, 14, 15, 16]
    veredito = repo.amostra_qa_vereditos(conn)[0]
    assert veredito.resultado == "incorreto"
    assert veredito.peso == 2.0
    calibracao = repo.listar_calibracoes_versionadas(conn)[0]
    assert calibracao.estado == "legado_nao_validado"
    assert repo.carregar_calibracao_aprovada(
        conn, alvo="repertorio", modelo_versao="desconhecida",
        prompt_versao="desconhecida", schema_versao="desconhecida",
        codebook_versao="desconhecida",
    ) is None
    conn.close()


def test_rodadas_reavaliam_mesma_proposta_sem_sobrescrever(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _seed_proposta(migrated_conn, indice=1)
    primeira = service.criar_rodada(
        migrated_conn, tipo="probabilistica", semente=7,
        criada_em="2026-02-01T00:00:00+00:00", criada_por="humano:ana",
    )
    segunda = service.criar_rodada(
        migrated_conn, tipo="probabilistica", semente=8,
        criada_em="2026-03-01T00:00:00+00:00", criada_por="humano:ana",
    )
    assert primeira[1:] == (1, 1)
    assert segunda[1:] == (1, 1)
    rows = migrated_conn.execute(
        "SELECT rodada_id, evento_id, probabilidade_inclusao, peso, llm_call_id, "
        "prompt_versao, schema_versao FROM amostra_qa"
    ).fetchall()
    assert len(rows) == 2
    assert {row["evento_id"] for row in rows} == {evento_id}
    assert all(row["probabilidade_inclusao"] == 1.0 and row["peso"] == 1.0 for row in rows)
    assert all(row["llm_call_id"] is not None for row in rows)
    assert all(row["prompt_versao"] == "sorter.jinja@abc" for row in rows)
    assert all(row["schema_versao"] == "AcaoClassificada:v1" for row in rows)


def test_fila_dirigida_nao_recebe_peso_populacional(migrated_conn: sqlite3.Connection) -> None:
    _seed_proposta(migrated_conn, indice=2, categoria="outro", confianca=0.2)
    _, populacao, selecionados = service.criar_rodada(
        migrated_conn, tipo="dirigida", semente=1,
        criada_em="2026-02-01T00:00:00+00:00", criada_por="humano:ana",
    )
    assert (populacao, selecionados) == (1, 1)
    row = migrated_conn.execute("SELECT * FROM amostra_qa").fetchone()
    assert row["peso"] is None and row["probabilidade_inclusao"] is None
    assert repo.amostra_qa_vereditos(migrated_conn) == []


def test_julgamento_e_append_only_com_lock_e_feedback(migrated_conn: sqlite3.Connection) -> None:
    evento_id = _seed_proposta(migrated_conn, indice=3)
    service.criar_rodada(
        migrated_conn, tipo="probabilistica", semente=7,
        criada_em="2026-02-01T00:00:00+00:00", criada_por="humano:ana",
    )
    repo.upsert_codificador(migrated_conn, id="humano:ana", tipo="humano", rotulo="Ana")
    item = repo.fila_qa(migrated_conn)[0]
    julgamento_id = repo.registrar_julgamento_qa(
        migrated_conn,
        amostra_id=item.id,
        revisor_id="humano:ana",
        versao_esperada=item.versao,
        resultado="incorreto",
        valor_novo="campanha_denuncia",
        nota="categoria corrigida",
        motivo_nao_resposta=None,
        codebook_versao="0.1.0",
        criado_em="2026-02-02T00:00:00+00:00",
        duracao_segundos=90,
        tipos_erro=["categoria_errada"],
    )
    assert julgamento_id > 0
    with pytest.raises(repo.ConflitoVersaoQA):
        repo.registrar_julgamento_qa(
            migrated_conn,
            amostra_id=item.id,
            revisor_id="humano:ana",
            versao_esperada=item.versao,
            resultado="correto",
            valor_novo="greve_total",
            nota=None,
            motivo_nao_resposta=None,
            codebook_versao="0.1.0",
            criado_em="2026-02-02T00:01:00+00:00",
            duracao_segundos=10,
            tipos_erro=[],
        )
    veredito = repo.amostra_qa_vereditos(migrated_conn)[0]
    assert veredito.evento_id == evento_id
    assert veredito.resultado == "incorreto"
    feedback = repo.exemplos_feedback(migrated_conn)
    assert feedback[0].tipo_erro == "categoria_errada"
    assert (feedback[0].valor_anterior, feedback[0].valor_novo) == (
        "greve_total", "campanha_denuncia",
    )


def test_feedback_qa_preserva_proposta_sorteada_apos_nova_saida_llm(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _seed_proposta(migrated_conn, indice=31)
    service.criar_rodada(
        migrated_conn, tipo="probabilistica", semente=7,
        criada_em="2026-02-01T00:00:00+00:00", criada_por="humano:ana",
    )
    amostra = migrated_conn.execute(
        "SELECT id, proposta_codificacao_id FROM amostra_qa"
    ).fetchone()

    repo.upsert_codificador(
        migrated_conn, id="pipeline:teste/modelo-v2", tipo="llm", rotulo="teste/modelo-v2"
    )
    chamada = migrated_conn.execute(
        """
        INSERT INTO llm_call
          (tier, provider, model, prompt_versao, json_valido, criado_em)
        VALUES (4, 'teste', 'modelo-v2', 'sorter.jinja@novo', 1, ?)
        """,
        ("2026-02-01T01:00:00+00:00",),
    )
    assert chamada.lastrowid is not None
    repo.inserir_codificacao(
        migrated_conn, evento_id=evento_id, camada="A", valor="campanha_denuncia",
        codificador_id="pipeline:teste/modelo-v2", confianca=0.8,
        codebook_versao="0.2.0", criado_em="2026-02-01T01:00:00+00:00",
        llm_call_id=chamada.lastrowid, prompt_versao="sorter.jinja@novo",
        schema_versao="AcaoClassificada:v2",
    )
    repo.upsert_codificador(migrated_conn, id="humano:ana", tipo="humano", rotulo="Ana")
    item = repo.fila_qa(migrated_conn)[0]
    repo.registrar_julgamento_qa(
        migrated_conn, amostra_id=item.id, revisor_id="humano:ana",
        versao_esperada=item.versao, resultado="incorreto",
        valor_novo="campanha_denuncia", nota=None, motivo_nao_resposta=None,
        codebook_versao="0.2.0", criado_em="2026-02-02T00:00:00+00:00",
        duracao_segundos=30, tipos_erro=["categoria_errada"],
    )

    feedback = migrated_conn.execute("SELECT * FROM feedback_correcao").fetchone()
    assert feedback["proposta_codificacao_id"] == amostra["proposta_codificacao_id"]
    assert feedback["modelo_versao"] == "teste/modelo-v1"
    assert feedback["prompt_versao"] == "sorter.jinja@abc"
    assert feedback["schema_versao"] == "AcaoClassificada:v1"


def test_calibracao_ativa_exige_escopo_exato(migrated_conn: sqlite3.Connection) -> None:
    calibracao_id = repo.salvar_calibracao_versionada(
        migrated_conn,
        alvo="repertorio",
        dataset_versao="dados-1",
        modelo_versao="teste/modelo-v1",
        prompt_versao="sorter.jinja@abc",
        schema_versao="AcaoClassificada:v1",
        codebook_versao="0.1.0",
        xs=[0.1, 0.9],
        ys=[0.2, 0.8],
        n_treino=200,
        n_validacao=50,
        brier_bruto=0.2,
        brier_calibrado=0.1,
        ece_bruto=0.2,
        ece_calibrado=0.1,
        aprovada=True,
        criada_em="2026-02-02T00:00:00+00:00",
    )
    assert calibracao_id > 0
    assert repo.carregar_calibracao_aprovada(
        migrated_conn,
        alvo="repertorio",
        modelo_versao="teste/modelo-v1",
        prompt_versao="sorter.jinja@abc",
        schema_versao="AcaoClassificada:v1",
        codebook_versao="0.1.0",
    ) is not None
    assert repo.carregar_calibracao_aprovada(
        migrated_conn,
        alvo="repertorio",
        modelo_versao="teste/modelo-v1",
        prompt_versao="sorter.jinja@outro",
        schema_versao="AcaoClassificada:v1",
        codebook_versao="0.1.0",
    ) is None


def test_segunda_revisao_divergente_exige_adjudicacao(
    migrated_conn: sqlite3.Connection,
) -> None:
    _seed_proposta(migrated_conn, indice=4)
    service.criar_rodada(
        migrated_conn, tipo="probabilistica", semente=7,
        criada_em="2026-02-01T00:00:00+00:00", criada_por="humano:ana",
    )
    for revisor in ("humano:ana", "humano:bia", "humano:carla"):
        repo.upsert_codificador(migrated_conn, id=revisor, tipo="humano", rotulo=revisor)
    item = repo.fila_qa(migrated_conn)[0]
    repo.registrar_julgamento_qa(
        migrated_conn, amostra_id=item.id, revisor_id="humano:ana",
        versao_esperada=item.versao, resultado="correto", valor_novo="greve_total",
        nota=None, motivo_nao_resposta=None, codebook_versao="0.1.0",
        criado_em="2026-02-02T00:00:00+00:00", duracao_segundos=30, tipos_erro=[],
    )
    versao = migrated_conn.execute(
        "SELECT versao FROM amostra_qa WHERE id=?", (item.id,)
    ).fetchone()["versao"]
    versao = repo.atribuir_item_qa(
        migrated_conn, amostra_id=item.id, revisor_id="humano:bia",
        versao_esperada=versao, iniciado_em="2026-02-03T00:00:00+00:00",
    )
    repo.registrar_julgamento_qa(
        migrated_conn, amostra_id=item.id, revisor_id="humano:bia",
        versao_esperada=versao, resultado="incorreto", valor_novo="campanha_denuncia",
        nota=None, motivo_nao_resposta=None, codebook_versao="0.1.0",
        criado_em="2026-02-03T00:01:00+00:00", duracao_segundos=60,
        tipos_erro=["categoria_errada"],
    )
    pendente = repo.fila_qa(migrated_conn)[0]
    assert pendente.estado == "precisa_adjudicacao"
    repo.adjudicar_item_qa(
        migrated_conn, amostra_id=item.id, adjudicador_id="humano:carla",
        versao_esperada=pendente.versao, resultado="incorreto",
        valor_novo="campanha_denuncia", nota="aplica regra do codebook",
        codebook_versao="0.1.0", criada_em="2026-02-04T00:00:00+00:00",
    )
    efetivo = repo.amostra_qa_vereditos(migrated_conn)[0]
    assert efetivo.resultado == "incorreto"
    estado = migrated_conn.execute(
        "SELECT estado FROM amostra_qa WHERE id=?", (item.id,)
    ).fetchone()["estado"]
    assert estado == "adjudicado"
