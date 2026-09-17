from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import yaml

from synditracker.eval.protocol import CorpusCarregado, carregar_corpus
from synditracker.eval.store import (
    ConfiguracaoExecucao,
    RespostaAvaliacao,
    finalizar_execucao,
    iniciar_execucao,
    registrar_corpus_classificacao,
    registrar_resposta,
)


def _corpus(tmp_path: Path) -> CorpusCarregado:
    (tmp_path / "doc.json").write_text(
        json.dumps(
            {
                "id": "doc",
                "documento_texto": "Trabalhadores entraram em greve.",
                "documento_idioma": "pt",
                "fonte_url": "https://example.org/doc",
                "fonte_publisher": "Exemplo",
                "tier1_esperado": True,
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "manifesto.yaml").write_text(
        yaml.safe_dump(
            {
                "nome": "piloto",
                "versao": "1",
                "criado_em": "2026-09-06T10:00:00Z",
                "congelado_em": "2026-09-06T11:00:00Z",
                "dupla_codificacao_probabilistica": True,
                "notas": "fixture",
                "itens": [
                    {
                        "id": "doc",
                        "arquivo": "doc.json",
                        "particao": "teste",
                        "familia_documental_id": "f1",
                        "evento_id": "e1",
                        "idioma": "pt",
                        "tipo_fonte": "sindical_pequena",
                        "origem_rotulo": "adjudicado",
                        "texto_origem": "pipeline_bruto",
                        "evidencia_suficiente": True,
                        "positivo": True,
                        "revisores": ["a", "b"],
                        "adjudicacao_id": "adj-1",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    return carregar_corpus(tmp_path / "manifesto.yaml")


def _config() -> ConfiguracaoExecucao:
    return ConfiguracaoExecucao(
        tarefa="tier1",
        modelo_solicitado="deepseek/deepseek-v4-flash-0731",
        endpoint="https://openrouter.ai/api/v1",
        provider="openrouter",
        upstream_exigido="DeepSeek",
        prompt_versao="tier1.jinja",
        prompt_hash="prompt-hash",
        schema_versao="TriagemResultado:v1",
        schema_hash="schema-hash",
        codebook_versao="0.1.0",
        codebook_hash="codebook-hash",
        parametros={"temperature": 0, "reasoning": None},
        preco_versao="openrouter:2026-09-06",
        orcamento={"usd": 1.0, "documentos": 1},
    )


def test_benchmark_persiste_metadados_sem_criar_evento(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    corpus_id = registrar_corpus_classificacao(
        migrated_conn, _corpus(tmp_path), criado_em="2026-09-06T12:00:00Z"
    )
    execucao_id = iniciar_execucao(
        migrated_conn,
        corpus_id=corpus_id,
        config=_config(),
        iniciada_em="2026-09-06T12:01:00Z",
    )
    item_id = migrated_conn.execute(
        "SELECT id FROM item_corpus_avaliacao WHERE corpus_id = ?", (corpus_id,)
    ).fetchone()[0]

    registrar_resposta(
        migrated_conn,
        execucao_id=execucao_id,
        item_id=item_id,
        resposta=RespostaAvaliacao(
            status="ok",
            provider_upstream="DeepSeek",
            modelo_resposta="deepseek-v4-flash-0731",
            finish_reason="stop",
            schema_valido=True,
            saida_hash="saida-hash",
            previsto={"e_acao_sindical": True},
            esperado={"e_acao_sindical": True},
            tokens_in=100,
            tokens_cache_read=20,
            tokens_out=10,
            custo_faturado_usd=0.001,
        ),
        criado_em="2026-09-06T12:02:00Z",
    )
    finalizar_execucao(
        migrated_conn,
        execucao_id,
        status="concluida",
        concluida_em="2026-09-06T12:03:00Z",
    )

    execucao = migrated_conn.execute(
        "SELECT * FROM execucao_avaliacao WHERE id = ?", (execucao_id,)
    ).fetchone()
    resposta = migrated_conn.execute("SELECT * FROM resposta_avaliacao").fetchone()
    assert execucao["endpoint"] == "https://openrouter.ai/api/v1"
    assert execucao["codebook_hash"] == "codebook-hash"
    assert execucao["status"] == "concluida"
    assert resposta["provider_upstream"] == "DeepSeek"
    assert resposta["tokens_cache_read"] == 20
    assert resposta["custo_faturado_usd"] == 0.001
    assert migrated_conn.execute("SELECT COUNT(*) FROM evento").fetchone()[0] == 0
