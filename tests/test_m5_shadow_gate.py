from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from pydantic import BaseModel

from synditracker.eval.benchmark import ChamadaBenchmark, OrcamentoBenchmark
from synditracker.eval.gate import avaliar_promocao
from synditracker.eval.matrix import CandidatoLLM, carregar_matriz
from synditracker.eval.routing import carregar_politica, decidir_roteamento
from synditracker.eval.shadow import (
    DocumentoShadow,
    executar_shadow,
    itens_para_revisao,
    registrar_revisao,
)

RAIZ = Path(__file__).parents[1]


class SaidaSorter(BaseModel):
    e_acao_sindical: bool
    repertorio: str


def _seed_varredura(conn: sqlite3.Connection) -> int:
    conn.execute(
        """INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h)
           VALUES ('shadow', 'https://example.org', 'Fixture', 'pt', 1, 24)"""
    )
    conn.execute(
        """INSERT INTO varredura
           (id, iniciada_em, orcamento_fetches, orcamento_llm, orcamento_revisao,
            status, estado_execucao)
           VALUES (1, '2026-09-06T10:00:00Z', 10, 10, 10, 'concluida', 'concluida')"""
    )
    conn.execute(
        """INSERT INTO run
           (comando, iniciado_em, concluido_em, status, heartbeat_em, ultimo_estagio)
           VALUES ('sort', '2026-09-06T10:00:00Z', '2026-09-06T10:01:00Z',
                   'concluido', '2026-09-06T10:01:00Z', 'finalizada')"""
    )
    conn.execute(
        """INSERT INTO evento
           (tipo_repertorio, criado_em, criado_por, varredura_origem_id)
           VALUES ('greve_total', '2026-09-06T10:00:00Z', 'pipeline', 1)"""
    )
    for id_, relevante, evento_id in ((1, 1, 1), (2, 0, None)):
        conn.execute(
            """INSERT INTO documento
               (id, fonte_id, url_canonica, content_hash, titulo, texto, idioma,
                coletado_em, varredura_id, tier1_relevante, tier1_confianca, evento_id)
               VALUES (?, 1, ?, ?, ?, ?, 'pt', '2026-09-06T10:00:00Z', 1, ?, .9, ?)""",
            (
                id_,
                f"https://example.org/{id_}",
                f"hash-{id_}",
                f"Doc {id_}",
                "Texto",
                relevante,
                evento_id,
            ),
        )
        conn.execute(
            """INSERT INTO llm_call
               (run_id, tier, provider, model, prompt_versao, documento_id,
                json_valido, criado_em)
               VALUES (1, 4, 'openrouter', 'incumbent', 'p1', ?, 1,
                       '2026-09-06T10:00:00Z')""",
            (id_,),
        )
    return 1


def test_shadow_inclui_rejeitado_e_nao_altera_producao(
    migrated_conn: sqlite3.Connection,
) -> None:
    varredura_id = _seed_varredura(migrated_conn)
    matriz = carregar_matriz(RAIZ / "config" / "sindical" / "benchmark_llms.yaml")
    candidato = matriz.candidato("desafiante-glm-flash")
    antes = tuple(
        migrated_conn.execute(
            "SELECT id, tier1_relevante, evento_id FROM documento ORDER BY id"
        ).fetchall()
    )

    def invocar(doc: DocumentoShadow, _candidato: CandidatoLLM) -> ChamadaBenchmark:
        documento_id = doc.id
        if documento_id == 2:
            raise RuntimeError("falha isolada do desafiante")
        return ChamadaBenchmark(
            dado=SaidaSorter(e_acao_sindical=True, repertorio="greve_total"),
            provider_upstream="DeepInfra",
            modelo_resposta=candidato.modelo,
            finish_reason="tool_calls",
            tentativas=1,
            saida_hash=f"saida-{documento_id}",
            tokens_in=10,
            tokens_cache_read=0,
            tokens_out=5,
            latencia_ms=10,
            custo_faturado_usd=0.001,
        )

    resultado = executar_shadow(
        migrated_conn,
        varredura_id=varredura_id,
        matriz=matriz,
        candidato=candidato,
        modelo_producao="incumbent",
        orcamento=OrcamentoBenchmark(10, 1),
        semente=1,
        prompt_hash="prompt",
        schema_hash="schema",
        codebook_hash="codebook",
        invocar=invocar,
        agora=lambda: "2026-09-06T12:00:00Z",
    )

    depois = tuple(
        migrated_conn.execute(
            "SELECT id, tier1_relevante, evento_id FROM documento ORDER BY id"
        ).fetchall()
    )
    respostas = migrated_conn.execute(
        "SELECT documento_id, divergente FROM resposta_shadow ORDER BY documento_id"
    ).fetchall()
    assert resultado.selecionados == 2
    assert (resultado.sucessos, resultado.falhas) == (1, 1)
    assert [(row["documento_id"], row["divergente"]) for row in respostas] == [(1, 0), (2, 1)]
    assert [tuple(row) for row in antes] == [tuple(row) for row in depois]

    fila = itens_para_revisao(migrated_conn, resultado.execucao_id, acordos=1)
    assert {item.documento_id for item in fila} == {1, 2}
    revisao_id = registrar_revisao(
        migrated_conn,
        next(item.resposta_id for item in fila if item.divergente),
        revisor="r1",
        veredito="desafiante",
        nota=None,
        criado_em="2026-09-06T13:00:00Z",
    )
    assert revisao_id > 0


def _seed_execucao_avaliacao(conn: sqlite3.Connection, modelo: str, previsto: bool) -> int:
    corpus = conn.execute(
        """INSERT INTO corpus_avaliacao
           (tipo, nome, versao, manifesto_hash, congelado_em, criado_em, notas)
           VALUES ('classificacao', ?, '1', ?, '2026-09-06T00:00:00Z',
                   '2026-09-06T00:00:00Z', '')""",
        (modelo, f"hash-{modelo}"),
    ).lastrowid
    assert corpus is not None
    item = conn.execute(
        """INSERT INTO item_corpus_avaliacao
           (corpus_id, chave, particao, familia_documental_id, evento_grupo_id,
            conteudo_hash, rotulo_hash, metadados)
           VALUES (?, 'i1', 'teste', 'f1', 'e1', 'c', 'r', ?)""",
        (corpus, json.dumps({"idioma": "pt", "regiao": "america_latina_caribe"})),
    ).lastrowid
    assert item is not None
    execucao = conn.execute(
        """INSERT INTO execucao_avaliacao
           (corpus_id, tarefa, modelo_solicitado, endpoint, provider,
            prompt_versao, prompt_hash, schema_versao, schema_hash,
            codebook_versao, codebook_hash, parametros, orcamento, repeticao,
            status, iniciada_em, concluida_em)
           VALUES (?, 'tier1', ?, 'https://example.org', 'openrouter', 'p', 'ph',
                   's', 'sh', 'c', 'ch', '{}', '{}', 1, 'concluida',
                   '2026-09-06T00:00:00Z', '2026-09-06T00:01:00Z')""",
        (corpus, modelo),
    ).lastrowid
    assert execucao is not None
    conn.execute(
        """INSERT INTO resposta_avaliacao
           (execucao_id, item_id, status, schema_valido, saida_hash, previsto,
            esperado, latencia_ms, custo_estimado_usd, criado_em)
           VALUES (?, ?, 'ok', 1, 's', ?, ?, 10, .001, '2026-09-06T00:00:00Z')""",
        (
            execucao,
            item,
            json.dumps({"e_acao_sindical": previsto, "confianca": 0.9}),
            json.dumps({"e_acao_sindical": True}),
        ),
    )
    return execucao


def test_politica_roteia_excecoes_e_gate_nao_promove_sem_evidencia(
    migrated_conn: sqlite3.Connection,
) -> None:
    politica = carregar_politica(RAIZ / "config" / "sindical" / "promocao_llms.yaml")
    assert decidir_roteamento(politica, 1, novidade=True).destino == "humano"
    assert decidir_roteamento(politica, 1, confianca=0.2).destino == "arbitro"
    assert decidir_roteamento(
        politica, 1, schema_valido=False, tentativas_falhas=1
    ).destino == "retry"

    incumbent = _seed_execucao_avaliacao(migrated_conn, "incumbent", False)
    desafiante = _seed_execucao_avaliacao(migrated_conn, "desafiante", True)
    # O pareamento precisa compartilhar corpus; aproxima as duas fixtures para exercitar o gate.
    corpus_id = migrated_conn.execute(
        "SELECT corpus_id FROM execucao_avaliacao WHERE id = ?", (incumbent,)
    ).fetchone()[0]
    item_id = migrated_conn.execute(
        "SELECT id FROM item_corpus_avaliacao WHERE corpus_id = ?", (corpus_id,)
    ).fetchone()[0]
    migrated_conn.execute(
        "UPDATE execucao_avaliacao SET corpus_id = ? WHERE id = ?", (corpus_id, desafiante)
    )
    migrated_conn.execute(
        "UPDATE resposta_avaliacao SET item_id = ? WHERE execucao_id = ?", (item_id, desafiante)
    )

    decisao = avaliar_promocao(
        migrated_conn,
        politica=politica,
        candidato_id="desafiante-glm-flash",
        execucoes_incumbent=(incumbent,),
        execucoes_desafiante=(desafiante,),
        criado_em="2026-09-06T14:00:00Z",
    )
    assert decisao.resultado == "inconclusiva"
    assert migrated_conn.execute("SELECT COUNT(*) FROM decisao_promocao_llm").fetchone()[0] == 1
