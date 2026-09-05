"""Contratos dos marcos M0/M1: números não inventados e finalização repetível."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from synditracker.baseline import gerar
from synditracker.db import repo
from synditracker.jobs import stages
from synditracker.review.painel import metrics


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def _fonte(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('m1', 'https://exemplo.test', 'Exemplo', 'pt', 1, 24)"
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def test_proveniencia_null_e_legado_e_total_reconcilia(migrated_conn: sqlite3.Connection) -> None:
    legado = repo.inserir_evento(
        migrated_conn, tipo_repertorio="greve_total", data_inicio=None, data_fim=None,
        escala=None, criado_em=_agora(), criado_por="importacao",
    )
    maquina = repo.inserir_evento(
        migrated_conn, tipo_repertorio="greve_total", data_inicio=None, data_fim=None,
        escala=None, criado_em=_agora(), criado_por="pipeline",
    )
    humano = repo.inserir_evento(
        migrated_conn, tipo_repertorio="greve_total", data_inicio=None, data_fim=None,
        escala=None, criado_em=_agora(), criado_por="humano",
    )
    repo.marcar_roteamento_evento(
        migrated_conn, maquina, rota="proposto", confianca_crua=0.8,
        confianca_calibrada=0.8, vertical_foco=False,
    )
    repo.marcar_roteamento_evento(
        migrated_conn, humano, rota="humano", confianca_crua=0.8,
        confianca_calibrada=0.8, vertical_foco=False,
    )

    rodape = metrics.rodape_de_eventos(migrated_conn)

    assert legado
    assert (rodape.total, rodape.propostos_maquina, rodape.legado) == (3, 1, 1)
    assert rodape.total == (
        rodape.propostos_maquina + rodape.novidade + rodape.incerto + rodape.legado + 1
    )


def test_finalizador_de_varredura_recalcula_sem_duplicar(migrated_conn: sqlite3.Connection) -> None:
    fonte_id = _fonte(migrated_conn)
    varredura_id = repo.iniciar_varredura(
        migrated_conn, run_id=None, iniciada_em=_agora(), orcamento_fetches=20,
        orcamento_llm=10, orcamento_revisao=5,
    )
    documento_id = repo.inserir_documento(
        migrated_conn, fonte_id=fonte_id, url_canonica="https://exemplo.test/a",
        content_hash="m1-hash", titulo="t", texto="texto", data_pub=None, idioma="pt",
        coletado_em=_agora(), varredura_id=varredura_id,
    )
    repo.marcar_sort(migrated_conn, documento_id, e_acao_sindical=True, confianca=0.8)
    rejeitado_id = repo.inserir_documento(
        migrated_conn, fonte_id=fonte_id, url_canonica="https://exemplo.test/b",
        content_hash="m1-hash-b", titulo="t", texto="texto", data_pub=None, idioma="pt",
        coletado_em=_agora(), varredura_id=varredura_id,
    )
    repo.marcar_sort(migrated_conn, rejeitado_id, e_acao_sindical=False, confianca=0.9)
    evento_id = repo.inserir_evento(
        migrated_conn, tipo_repertorio="greve_total", data_inicio=None, data_fim=None,
        escala=None, criado_em=_agora(), criado_por="pipeline",
    )
    repo.vincular_documento_evento(migrated_conn, documento_id, evento_id)
    migrated_conn.execute(
        """INSERT INTO llm_call
           (run_id, tier, provider, model, prompt_versao, documento_id, tokens_in,
            tokens_cache_read, tokens_out, custo_usd, json_valido, latencia_ms, criado_em)
           VALUES (NULL, 4, 'teste', 'modelo', 'p@1', ?, 100, 25, 10, 0.001, 1, 5, ?)""",
        (documento_id, _agora()),
    )
    repo.finalizar_varredura(
        migrated_conn, varredura_id, status="concluida", concluida_em=_agora()
    )

    primeira = stages.rodar_finalizador_varredura(migrated_conn, varredura_id)
    segunda = stages.rodar_finalizador_varredura(migrated_conn, varredura_id)
    linha = migrated_conn.execute(
        "SELECT * FROM varredura WHERE id = ?", (varredura_id,)
    ).fetchone()

    assert linha is not None
    assert (
        linha["chamadas_llm"], linha["tokens_economizados"],
        linha["novos_para_revisao"], linha["documentos_extraidos"],
        linha["documentos_classificados"], linha["eventos_criados"],
        linha["campanhas_criadas"], linha["rejeicoes"], linha["custo_usd"],
    ) == (1, 25, 1, 2, 2, 1, 0, 1, 0.001)
    assert linha["duracao_ms"] >= 0
    assert linha["estado_metricas"] == "final"
    assert primeira == segunda
    assert linha["metricas_finalizadas_em"] is not None
    assert migrated_conn.execute(
        "SELECT COUNT(*) AS n FROM run WHERE comando = ?",
        (f"finalize sweep:{varredura_id}",),
    ).fetchone()["n"] == 2


def test_recuperacao_de_orfa_preserva_estagio(migrated_conn: sqlite3.Connection) -> None:
    antigo = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    varredura_id = repo.iniciar_varredura(
        migrated_conn, run_id=None, iniciada_em=antigo, orcamento_fetches=1,
        orcamento_llm=0, orcamento_revisao=0,
    )
    repo.tocar_varredura(migrated_conn, varredura_id, estagio="classificando", agora=antigo)

    assert repo.recuperar_varreduras_orfas(migrated_conn, agora=_agora(), ttl_segundos=60) == 1
    linha = migrated_conn.execute(
        "SELECT status, estado_execucao, ultimo_estagio FROM varredura WHERE id = ?",
        (varredura_id,),
    ).fetchone()
    assert linha is not None
    assert tuple(linha) == ("erro", "interrompida", "classificando")


def test_run_orfa_e_retry_criam_tentativa_nova(migrated_conn: sqlite3.Connection) -> None:
    antigo = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    run_antiga = repo.iniciar_run(migrated_conn, comando="process --stage sort", iniciado_em=antigo)
    repo.tocar_run(migrated_conn, run_antiga, estagio="classificando", agora=antigo)

    assert repo.recuperar_runs_orfaos(
        migrated_conn, agora=_agora(), ttl_segundos=60
    ) == 1
    run_nova = repo.iniciar_run(
        migrated_conn, comando="process --stage sort", iniciado_em=_agora()
    )

    antiga = migrated_conn.execute(
        "SELECT status, ultimo_estagio FROM run WHERE id = ?", (run_antiga,)
    ).fetchone()
    nova = migrated_conn.execute(
        "SELECT status, retry_de_run_id, tentativa FROM run WHERE id = ?", (run_nova,)
    ).fetchone()
    assert tuple(antiga) == ("interrompido", "classificando")
    assert tuple(nova) == ("rodando", run_antiga, 2)


def test_finalizador_mantem_parcial_enquanto_restam_documentos(
    migrated_conn: sqlite3.Connection,
) -> None:
    fonte_id = _fonte(migrated_conn)
    varredura_id = repo.iniciar_varredura(
        migrated_conn, run_id=None, iniciada_em=_agora(), orcamento_fetches=2,
        orcamento_llm=2, orcamento_revisao=2,
    )
    repo.inserir_documento(
        migrated_conn, fonte_id=fonte_id, url_canonica="https://exemplo.test/pendente",
        content_hash="pendente", titulo="t", texto="texto", data_pub=None, idioma="pt",
        coletado_em=_agora(), varredura_id=varredura_id,
    )
    repo.finalizar_varredura(
        migrated_conn, varredura_id, status="concluida", concluida_em=_agora()
    )

    metricas = stages.rodar_finalizador_varredura(migrated_conn, varredura_id)

    assert metricas.estado == "parcial"
    assert metricas.documentos == 1
    assert metricas.classificados == 0


def test_sorter_pode_isolar_documentos_da_varredura_atual(
    migrated_conn: sqlite3.Connection,
) -> None:
    fonte_id = _fonte(migrated_conn)
    varreduras = [
        repo.iniciar_varredura(
            migrated_conn, run_id=None, iniciada_em=_agora(), orcamento_fetches=1,
            orcamento_llm=1, orcamento_revisao=1,
        )
        for _ in range(2)
    ]
    documentos = [
        repo.inserir_documento(
            migrated_conn, fonte_id=fonte_id, url_canonica=f"https://exemplo.test/{i}",
            content_hash=f"isolado-{i}", titulo="t", texto="texto", data_pub=None,
            idioma="pt", coletado_em=_agora(), varredura_id=varredura_id,
        )
        for i, varredura_id in enumerate(varreduras)
    ]

    selecionados = repo.documentos_pendentes_sort(
        migrated_conn, varredura_id=varreduras[0]
    )

    assert [doc.id for doc in selecionados] == [documentos[0]]


def test_baseline_e_sanitizado_e_reproduz_contadores(migrated_conn: sqlite3.Connection) -> None:
    _fonte(migrated_conn)
    baseline = gerar(migrated_conn)

    assert baseline.contadores["fonte"] == 1
    assert "texto" not in str(baseline).lower()
    assert baseline.schema_versoes[-1] == 11
