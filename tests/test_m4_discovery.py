from __future__ import annotations

import sqlite3

import pytest

from synditracker.discover import bandit_gate, budget, candidates, linkage, sources

AGORA = "2026-09-06T12:00:00+00:00"


def _varredura(conn: sqlite3.Connection, instante: str = AGORA) -> int:
    cursor = conn.execute(
        """INSERT INTO varredura
           (iniciada_em, orcamento_fetches, orcamento_llm, orcamento_revisao)
           VALUES (?, 10, 4, 2)""",
        (instante,),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def _fonte(conn: sqlite3.Connection) -> int:
    cursor = conn.execute(
        """INSERT INTO fonte
           (slug, url, publisher, idioma, tier, cadencia_h, ativa, estado_descoberta)
           VALUES ('m4', 'https://m4.test/', 'M4', 'pt', 4, 24, 0, 'candidata')"""
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def _evento(conn: sqlite3.Connection, fonte_id: int, sufixo: str) -> tuple[int, int]:
    evento = conn.execute(
        """INSERT INTO evento (tipo_repertorio, criado_em, criado_por)
           VALUES ('greve_total', ?, 'teste')""",
        (AGORA,),
    ).lastrowid
    assert evento is not None
    documento = conn.execute(
        """INSERT INTO documento
           (fonte_id, url_canonica, content_hash, titulo, texto, idioma, coletado_em,
            evento_id, url_normalizada)
           VALUES (?, ?, ?, 'Greve', 'Sindicato em greve', 'pt', ?, ?, ?)""",
        (fonte_id, f"https://m4.test/{sufixo}", sufixo, AGORA, evento,
         f"https://m4.test/{sufixo}"),
    ).lastrowid
    assert documento is not None
    return int(evento), int(documento)


def test_orcamento_reserva_antes_e_nao_ultrapassa(migrated_conn: sqlite3.Connection) -> None:
    varredura_id = _varredura(migrated_conn)
    budget.inicializar(migrated_conn, varredura_id, {"fetches": 2})

    assert budget.reservar(migrated_conn, varredura_id, "fetches", 2)
    assert not budget.reservar(migrated_conn, varredura_id, "fetches", 1)
    budget.consumir(migrated_conn, varredura_id, "fetches", 1)
    budget.liberar(migrated_conn, varredura_id, "fetches", 1)

    saldo = budget.saldo(migrated_conn, varredura_id, "fetches")
    assert (saldo.reservado, saldo.consumido, saldo.disponivel) == (1, 1, 1)


def test_url_tem_uma_unidade_e_varias_origens(migrated_conn: sqlite3.Connection) -> None:
    v1 = _varredura(migrated_conn)
    v2 = _varredura(migrated_conn, "2026-09-07T12:00:00+00:00")
    argumentos = dict(
        url="https://exemplo.test/noticia?utm_source=x",
        alvo_id=None,
        provedor="gdelt",
        consulta_normalizada="union strike",
        idioma="pt",
        regiao="america_latina_caribe",
        modalidade="consulta",
        prioridade="alta",
        posicao=1,
        titulo="Greve",
        snippet="Sindicato anuncia greve",
        agora=AGORA,
    )
    primeiro = candidates.registrar(migrated_conn, varredura_id=v1, **argumentos)
    segundo = candidates.registrar(migrated_conn, varredura_id=v2, **argumentos)

    assert primeiro is not None and segundo is not None and primeiro.id == segundo.id
    assert migrated_conn.execute("SELECT COUNT(*) FROM candidato_descoberta").fetchone()[0] == 1
    assert migrated_conn.execute("SELECT COUNT(*) FROM candidato_origem").fetchone()[0] == 2
    assert migrated_conn.execute(
        "SELECT SUM(atribuicao_primaria) FROM candidato_origem"
    ).fetchone()[0] == 1


def test_lease_e_retry_preservam_candidato(migrated_conn: sqlite3.Connection) -> None:
    varredura_id = _varredura(migrated_conn)
    candidato = candidates.registrar(
        migrated_conn, url="https://exemplo.test/a", varredura_id=varredura_id,
        alvo_id=None, provedor="gdelt", consulta_normalizada="q", idioma="pt", regiao=None,
        modalidade="consulta", prioridade="media", posicao=1, titulo=None, snippet=None,
        agora=AGORA,
    )
    assert candidato is not None
    assert candidates.reivindicar(
        migrated_conn, candidato.id, worker="w1", agora=AGORA, ttl_segundos=60
    ) is not None
    assert candidates.reivindicar(
        migrated_conn, candidato.id, worker="w2", agora=AGORA, ttl_segundos=60
    ) is None
    candidates.iniciar_tentativa_fetch(
        migrated_conn, candidato.id, varredura_id=varredura_id, agora=AGORA
    )
    estado = candidates.agendar_retry_ou_rejeitar(
        migrated_conn, candidato.id, agora=AGORA, motivo="timeout"
    )
    assert estado == "retry_agendado"
    assert migrated_conn.execute(
        "SELECT estado FROM candidato_descoberta WHERE id = ?", (candidato.id,)
    ).fetchone()[0] == "retry_agendado"


def test_pendente_expira_com_prazo_e_insumo_limitado(
    migrated_conn: sqlite3.Connection,
) -> None:
    varredura_id = _varredura(migrated_conn)
    candidato = candidates.registrar(
        migrated_conn, url="https://exemplo.test/vence", varredura_id=varredura_id,
        alvo_id=None, provedor="gdelt", consulta_normalizada="q", idioma="pt", regiao=None,
        modalidade="consulta", prioridade="media", posicao=1, titulo="Greve",
        snippet="Sindicato anuncia paralisação", agora=AGORA, expiracao_dias=1,
    )
    assert candidato is not None

    assert candidates.expirar_pendentes(
        migrated_conn, agora="2026-09-08T12:00:00+00:00"
    ) == 1
    row = migrated_conn.execute(
        "SELECT estado, motivo, trecho_auditoria FROM candidato_descoberta WHERE id = ?",
        (candidato.id,),
    ).fetchone()
    assert tuple(row) == (
        "expirado", "prazo_fila_excedido", "Greve\nSindicato anuncia paralisação"
    )


def test_auditoria_nao_chama_proporcao_de_recall(migrated_conn: sqlite3.Connection) -> None:
    varredura_id = _varredura(migrated_conn)
    for indice in range(3):
        candidato = candidates.registrar(
            migrated_conn, url=f"https://exemplo.test/r{indice}", varredura_id=varredura_id,
            alvo_id=None, provedor="gdelt", consulta_normalizada="q", idioma="pt", regiao=None,
            modalidade="consulta", prioridade="media", posicao=indice, titulo="Greve",
            snippet=None, agora=AGORA,
        )
        assert candidato is not None
        candidates.registrar_rejeicao(
            migrated_conn, candidato.id, estado="rejeitado_tier0", motivo="tier0",
            titulo="Greve", texto="Sindicato", insumo_hash=str(indice), agora=AGORA,
        )
    assert candidates.sortear_auditoria(
        migrated_conn, por_estrato=2, semente=7, agora=AGORA
    ) == 2
    itens = candidates.fila_auditoria(migrated_conn)
    candidates.julgar_auditoria(
        migrated_conn, itens[0].id, resultado="relevante", revisado_em=AGORA,
        revisor_id="humano:teste",
    )
    candidates.julgar_auditoria(
        migrated_conn, itens[1].id, resultado="irrelevante", revisado_em=AGORA,
        revisor_id="humano:teste",
    )
    estimativa = candidates.estimar_rejeicoes(migrated_conn)
    assert estimativa.proporcao_relevantes == pytest.approx(0.5)
    assert estimativa.taxa_falsos_negativos is None


def test_fonte_exige_ciclo_e_motivo_para_suspender(migrated_conn: sqlite3.Connection) -> None:
    fonte_id = _fonte(migrated_conn)
    with pytest.raises(ValueError, match="transição inválida"):
        sources.transicionar(
            migrated_conn, fonte_id, novo_estado="ativa", agora=AGORA
        )
    sources.transicionar(migrated_conn, fonte_id, novo_estado="em_teste", agora=AGORA)
    sources.transicionar(migrated_conn, fonte_id, novo_estado="aprovada", agora=AGORA)
    sources.transicionar(migrated_conn, fonte_id, novo_estado="ativa", agora=AGORA)
    with pytest.raises(ValueError, match="exige motivo"):
        sources.transicionar(migrated_conn, fonte_id, novo_estado="suspensa", agora=AGORA)


def test_fusao_e_desfusao_preservam_ids_e_documentos(migrated_conn: sqlite3.Connection) -> None:
    fonte_id = _fonte(migrated_conn)
    evento_a, doc_a = _evento(migrated_conn, fonte_id, "a")
    evento_b, _ = _evento(migrated_conn, fonte_id, "b")
    proposta = linkage.propor(
        migrated_conn, evento_a, evento_b, similaridade=0.91,
        metodo="embedding:v1", criado_em=AGORA,
    )
    linkage.decidir(
        migrated_conn, proposta, estado="mesma_acao", decidido_em=AGORA,
        decidido_por="humano:teste",
    )
    fusao = linkage.fundir(
        migrated_conn, evento_origem_id=evento_a, evento_destino_id=evento_b,
        proposta_id=proposta, aplicada_em=AGORA, aplicada_por="humano:teste",
        motivo="mesma ação em tradução",
    )
    assert migrated_conn.execute(
        "SELECT evento_id FROM documento WHERE id = ?", (doc_a,)
    ).fetchone()[0] == evento_b
    linkage.desfazer(
        migrated_conn, fusao, desfeita_em=AGORA, desfeita_por="humano:teste"
    )
    assert migrated_conn.execute(
        "SELECT evento_id FROM documento WHERE id = ?", (doc_a,)
    ).fetchone()[0] == evento_a
    assert migrated_conn.execute("SELECT COUNT(*) FROM evento").fetchone()[0] == 2


def test_bandit_continua_gateado_sem_evidencia(migrated_conn: sqlite3.Connection) -> None:
    gate = bandit_gate.avaliar(migrated_conn)
    assert gate.elegivel is False
    assert len(gate.motivos) == 3
