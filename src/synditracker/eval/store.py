"""Persistência do benchmark M5, isolada das tabelas de produção."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from typing import Literal

from synditracker.db.connection import transacao
from synditracker.eval.protocol import CorpusCarregado


def _hash_json(valor: object) -> str:
    serializado = json.dumps(valor, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serializado.encode("utf-8")).hexdigest()


def registrar_corpus_classificacao(
    conn: sqlite3.Connection, corpus: CorpusCarregado, *, criado_em: str
) -> int:
    """Registra somente hashes/metadados: texto e rótulo integral ficam no artefato."""
    manifesto = corpus.manifesto
    with transacao(conn, imediata=True):
        cursor = conn.execute(
            """
            INSERT INTO corpus_avaliacao
              (tipo, nome, versao, manifesto_hash, congelado_em, criado_em, notas)
            VALUES ('classificacao', ?, ?, ?, ?, ?, ?)
            ON CONFLICT(tipo, nome, versao, manifesto_hash) DO NOTHING
            """,
            (
                manifesto.nome,
                manifesto.versao,
                corpus.manifesto_hash,
                manifesto.congelado_em.isoformat() if manifesto.congelado_em else None,
                criado_em,
                manifesto.notas,
            ),
        )
        if cursor.rowcount == 1:
            assert cursor.lastrowid is not None
            corpus_id = cursor.lastrowid
        else:
            row = conn.execute(
                """SELECT id FROM corpus_avaliacao
                   WHERE tipo = 'classificacao' AND nome = ? AND versao = ?
                     AND manifesto_hash = ?""",
                (manifesto.nome, manifesto.versao, corpus.manifesto_hash),
            ).fetchone()
            assert row is not None
            corpus_id = int(row["id"])

        for item, documento in corpus.documentos:
            metadados = item.model_dump(mode="json", exclude={"arquivo"})
            rotulo = {
                "tier1_esperado": documento.tier1_esperado,
                "tier2_esperado": (
                    documento.tier2_esperado.model_dump(mode="json")
                    if documento.tier2_esperado
                    else None
                ),
            }
            conn.execute(
                """
                INSERT INTO item_corpus_avaliacao
                  (corpus_id, chave, particao, familia_documental_id, evento_grupo_id,
                   campanha_grupo_id, conteudo_hash, rotulo_hash, metadados)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(corpus_id, chave) DO NOTHING
                """,
                (
                    corpus_id,
                    item.id,
                    item.particao,
                    item.familia_documental_id,
                    item.evento_id,
                    item.campanha_id,
                    _hash_json(
                        {
                            "titulo": documento.documento_titulo,
                            "texto": documento.documento_texto,
                            "idioma": documento.documento_idioma,
                        }
                    ),
                    _hash_json(rotulo),
                    json.dumps(metadados, ensure_ascii=False, sort_keys=True),
                ),
            )
    return int(corpus_id)


@dataclass(frozen=True)
class ConfiguracaoExecucao:
    tarefa: str
    modelo_solicitado: str
    endpoint: str
    provider: str
    upstream_exigido: str | None
    prompt_versao: str
    prompt_hash: str
    schema_versao: str
    schema_hash: str
    codebook_versao: str
    codebook_hash: str
    parametros: dict[str, object]
    preco_versao: str | None
    orcamento: dict[str, object]
    fallback_permitido: bool = False
    repeticao: int = 1


def iniciar_execucao(
    conn: sqlite3.Connection,
    *,
    corpus_id: int,
    config: ConfiguracaoExecucao,
    iniciada_em: str,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO execucao_avaliacao
          (corpus_id, tarefa, modelo_solicitado, endpoint, provider, upstream_exigido,
           prompt_versao, prompt_hash, schema_versao, schema_hash, codebook_versao,
           codebook_hash, parametros, preco_versao, orcamento, fallback_permitido,
           repeticao, iniciada_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            corpus_id,
            config.tarefa,
            config.modelo_solicitado,
            config.endpoint,
            config.provider,
            config.upstream_exigido,
            config.prompt_versao,
            config.prompt_hash,
            config.schema_versao,
            config.schema_hash,
            config.codebook_versao,
            config.codebook_hash,
            json.dumps(config.parametros, ensure_ascii=False, sort_keys=True),
            config.preco_versao,
            json.dumps(config.orcamento, ensure_ascii=False, sort_keys=True),
            int(config.fallback_permitido),
            config.repeticao,
            iniciada_em,
        ),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


StatusResposta = Literal["ok", "abstencao", "timeout", "schema_invalido", "erro"]


@dataclass(frozen=True)
class RespostaAvaliacao:
    status: StatusResposta
    provider_upstream: str | None = None
    modelo_resposta: str | None = None
    finish_reason: str | None = None
    tentativas: int = 1
    fallback_usado: bool = False
    schema_valido: bool | None = None
    saida_hash: str | None = None
    saida_referencia: str | None = None
    previsto: dict[str, object] | None = None
    esperado: dict[str, object] | None = None
    erro_tipo: str | None = None
    erro_mensagem: str | None = None
    tokens_in: int | None = None
    tokens_cache_read: int | None = None
    tokens_out: int | None = None
    latencia_ms: int | None = None
    custo_faturado_usd: float | None = None
    custo_estimado_usd: float | None = None
    custo_retries_usd: float | None = None
    metricas: dict[str, object] | None = None
    llm_call_id: int | None = None


def registrar_resposta(
    conn: sqlite3.Connection,
    *,
    execucao_id: int,
    item_id: int,
    resposta: RespostaAvaliacao,
    criado_em: str,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO resposta_avaliacao
          (execucao_id, item_id, llm_call_id, status, provider_upstream, modelo_resposta,
           finish_reason, tentativas, fallback_usado, schema_valido, saida_hash,
           saida_referencia, previsto, esperado, erro_tipo, erro_mensagem, tokens_in,
           tokens_cache_read, tokens_out, latencia_ms, custo_faturado_usd,
           custo_estimado_usd, custo_retries_usd, metricas, criado_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            execucao_id,
            item_id,
            resposta.llm_call_id,
            resposta.status,
            resposta.provider_upstream,
            resposta.modelo_resposta,
            resposta.finish_reason,
            resposta.tentativas,
            int(resposta.fallback_usado),
            int(resposta.schema_valido) if resposta.schema_valido is not None else None,
            resposta.saida_hash,
            resposta.saida_referencia,
            json.dumps(resposta.previsto, ensure_ascii=False, sort_keys=True)
            if resposta.previsto is not None
            else None,
            json.dumps(resposta.esperado, ensure_ascii=False, sort_keys=True)
            if resposta.esperado is not None
            else None,
            resposta.erro_tipo,
            resposta.erro_mensagem,
            resposta.tokens_in,
            resposta.tokens_cache_read,
            resposta.tokens_out,
            resposta.latencia_ms,
            resposta.custo_faturado_usd,
            resposta.custo_estimado_usd,
            resposta.custo_retries_usd,
            json.dumps(resposta.metricas or {}, ensure_ascii=False, sort_keys=True),
            criado_em,
        ),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def finalizar_execucao(
    conn: sqlite3.Connection,
    execucao_id: int,
    *,
    status: Literal["concluida", "interrompida", "cancelada"],
    concluida_em: str,
    motivo_termino: str | None = None,
    metricas: dict[str, object] | None = None,
) -> None:
    cursor = conn.execute(
        """UPDATE execucao_avaliacao
           SET status = ?, concluida_em = ?, motivo_termino = ?, metricas = ?
           WHERE id = ? AND status = 'rodando'""",
        (
            status,
            concluida_em,
            motivo_termino,
            json.dumps(metricas or {}, ensure_ascii=False, sort_keys=True),
            execucao_id,
        ),
    )
    if cursor.rowcount != 1:
        raise ValueError(f"execução {execucao_id} ausente ou já finalizada")
