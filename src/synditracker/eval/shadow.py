"""Shadow do Sorter: mesmos documentos, orçamento próprio, nenhuma escrita produtiva."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from synditracker.eval.benchmark import (
    ChamadaBenchmark,
    OrcamentoBenchmark,
    estimar_custo,
    normalizar_upstream,
    status_erro,
)
from synditracker.eval.matrix import CandidatoLLM, MatrizLLM


class ShadowError(ValueError):
    pass


@dataclass(frozen=True)
class DocumentoShadow:
    id: int
    titulo: str | None
    texto: str
    idioma: str
    producao: dict[str, object] | None


InvocadorShadow = Callable[[DocumentoShadow, CandidatoLLM], ChamadaBenchmark]


@dataclass(frozen=True)
class ResultadoShadow:
    execucao_id: int
    populacao: int
    selecionados: int
    sucessos: int
    falhas: int
    divergencias: int
    custo_usd: float
    motivo_termino: str


@dataclass(frozen=True)
class ItemRevisaoShadow:
    resposta_id: int
    documento_id: int
    divergente: bool
    producao: dict[str, object] | None
    desafiante: dict[str, object] | None


def _documentos_da_varredura(
    conn: sqlite3.Connection, varredura_id: int
) -> list[DocumentoShadow]:
    existe = conn.execute("SELECT 1 FROM varredura WHERE id = ?", (varredura_id,)).fetchone()
    if existe is None:
        raise ShadowError(f"varredura {varredura_id} não existe")
    linhas = conn.execute(
        """
        SELECT d.id, d.titulo, COALESCE(d.texto, '') AS texto,
               COALESCE(d.idioma, 'und') AS idioma, d.tier1_relevante,
               d.tier1_confianca, e.tipo_repertorio
        FROM documento d
        LEFT JOIN evento e ON e.id = d.evento_id
        WHERE d.varredura_id = ?
          AND EXISTS (
            SELECT 1 FROM llm_call lc
            WHERE lc.documento_id = d.id AND lc.tier = 4
          )
        ORDER BY d.id
        """,
        (varredura_id,),
    ).fetchall()
    return [
        DocumentoShadow(
            id=int(linha["id"]),
            titulo=linha["titulo"],
            texto=str(linha["texto"]),
            idioma=str(linha["idioma"]),
            producao=(
                {
                    "e_acao_sindical": bool(linha["tier1_relevante"]),
                    "confianca": linha["tier1_confianca"],
                    "repertorio": linha["tipo_repertorio"],
                }
                if linha["tier1_relevante"] is not None
                else None
            ),
        )
        for linha in linhas
    ]


def _amostra(documentos: list[DocumentoShadow], limite: int, semente: int) -> list[DocumentoShadow]:
    if limite >= len(documentos):
        return documentos
    return sorted(
        documentos,
        key=lambda doc: hashlib.sha256(f"{semente}:{doc.id}".encode()).digest(),
    )[:limite]


def executar_shadow(
    conn: sqlite3.Connection,
    *,
    varredura_id: int,
    matriz: MatrizLLM,
    candidato: CandidatoLLM,
    modelo_producao: str,
    orcamento: OrcamentoBenchmark,
    semente: int,
    prompt_hash: str,
    schema_hash: str,
    codebook_hash: str,
    invocar: InvocadorShadow,
    agora: Callable[[], str],
) -> ResultadoShadow:
    """Compara o desafiante depois da produção; falha dele nunca interrompe a varredura."""
    if candidato.papel == "incumbent":
        raise ShadowError("shadow exige desafiante ou árbitro, não o incumbent")
    if candidato.disponibilidade != "disponivel":
        raise ShadowError(f"candidato {candidato.id} não está disponível")
    if "sort" not in candidato.tarefas:
        raise ShadowError(f"candidato {candidato.id} não declara suporte a sort")
    documentos = _documentos_da_varredura(conn, varredura_id)
    if not documentos:
        raise ShadowError("varredura não possui chamadas do Sorter para espelhar")
    selecionados = _amostra(documentos, orcamento.max_documentos, semente)
    probabilidade = len(selecionados) / len(documentos)
    existente = conn.execute(
        """SELECT id FROM execucao_shadow
           WHERE varredura_id = ? AND tarefa = 'sort' AND candidato_id = ?
             AND matriz_versao = ?""",
        (varredura_id, candidato.id, matriz.versao),
    ).fetchone()
    if existente is not None:
        raise ShadowError(f"shadow já registrado como execução {existente['id']}")
    cursor = conn.execute(
        """
        INSERT INTO execucao_shadow
          (varredura_id, tarefa, candidato_id, modelo_producao, modelo_desafiante,
           matriz_versao, prompt_hash, schema_hash, codebook_hash, parametros,
           orcamento, populacao, selecionados, probabilidade_inclusao, semente, iniciada_em)
        VALUES (?, 'sort', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            varredura_id,
            candidato.id,
            modelo_producao,
            candidato.modelo,
            matriz.versao,
            prompt_hash,
            schema_hash,
            codebook_hash,
            json.dumps(candidato.request_options, sort_keys=True),
            json.dumps(
                {
                    "max_documentos": orcamento.max_documentos,
                    "max_custo_usd": orcamento.max_custo_usd,
                },
                sort_keys=True,
            ),
            len(documentos),
            len(selecionados),
            probabilidade,
            semente,
            agora(),
        ),
    )
    assert cursor.lastrowid is not None
    execucao_id = cursor.lastrowid
    sucessos = falhas = divergencias = 0
    custo = 0.0
    motivo = "itens_esgotados"
    try:
        for documento in selecionados:
            if custo >= orcamento.max_custo_usd:
                motivo = "orcamento_custo"
                break
            try:
                chamada = invocar(documento, candidato)
                previsto = chamada.dado.model_dump(mode="json")
                estimado = estimar_custo(chamada, candidato)
                custo += chamada.custo_faturado_usd or estimado or 0.0
                upstream_ok = (
                    chamada.provider_upstream is not None
                    and normalizar_upstream(chamada.provider_upstream)
                    == normalizar_upstream(candidato.upstream_exigido)
                )
                modelo_ok = chamada.modelo_resposta in {None, candidato.modelo}
                fallback = not upstream_ok or not modelo_ok
                status = "erro" if fallback else "ok"
                divergente = (
                    fallback
                    or documento.producao is None
                    or previsto.get("e_acao_sindical")
                    != documento.producao.get("e_acao_sindical")
                    or (
                        previsto.get("e_acao_sindical") is True
                        and previsto.get("repertorio") != documento.producao.get("repertorio")
                    )
                )
                sucessos += int(not fallback)
                falhas += int(fallback)
                divergencias += int(divergente)
                conn.execute(
                    """
                    INSERT INTO resposta_shadow
                      (execucao_id, documento_id, status, producao, desafiante, divergente,
                       provider_upstream, modelo_resposta, finish_reason, tentativas,
                       fallback_usado, schema_valido, saida_hash, erro_tipo, tokens_in,
                       tokens_cache_read, tokens_out, latencia_ms, custo_faturado_usd,
                       custo_estimado_usd, custo_retries_usd, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        execucao_id,
                        documento.id,
                        status,
                        json.dumps(documento.producao, ensure_ascii=False, sort_keys=True)
                        if documento.producao is not None
                        else None,
                        json.dumps(previsto, ensure_ascii=False, sort_keys=True),
                        int(divergente),
                        chamada.provider_upstream,
                        chamada.modelo_resposta,
                        chamada.finish_reason,
                        chamada.tentativas,
                        int(fallback),
                        chamada.saida_hash,
                        "roteamento_divergente" if fallback else None,
                        chamada.tokens_in,
                        chamada.tokens_cache_read,
                        chamada.tokens_out,
                        chamada.latencia_ms,
                        chamada.custo_faturado_usd,
                        estimado,
                        chamada.custo_retries_usd,
                        agora(),
                    ),
                )
            except Exception as exc:  # noqa: BLE001 — desafiante nunca derruba a produção
                falhas += 1
                divergencias += 1
                tipo = status_erro(exc)
                conn.execute(
                    """
                    INSERT INTO resposta_shadow
                      (execucao_id, documento_id, status, producao, divergente,
                       schema_valido, erro_tipo, erro_mensagem, criado_em)
                    VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)
                    """,
                    (
                        execucao_id,
                        documento.id,
                        tipo,
                        json.dumps(documento.producao, ensure_ascii=False, sort_keys=True)
                        if documento.producao is not None
                        else None,
                        0 if tipo == "schema_invalido" else None,
                        type(exc).__name__,
                        str(exc)[:500],
                        agora(),
                    ),
                )
        conn.execute(
            """
            UPDATE execucao_shadow
            SET status = 'concluida', concluida_em = ?, motivo_termino = ?, metricas = ?
            WHERE id = ? AND status = 'rodando'
            """,
            (
                agora(),
                motivo,
                json.dumps(
                    {
                        "sucessos": sucessos,
                        "falhas": falhas,
                        "divergencias": divergencias,
                        "custo_usd": round(custo, 8),
                    },
                    sort_keys=True,
                ),
                execucao_id,
            ),
        )
    except BaseException:
        conn.execute(
            """UPDATE execucao_shadow SET status = 'interrompida', concluida_em = ?,
               motivo_termino = 'excecao_nao_tratada' WHERE id = ? AND status = 'rodando'""",
            (agora(), execucao_id),
        )
        raise
    return ResultadoShadow(
        execucao_id=execucao_id,
        populacao=len(documentos),
        selecionados=len(selecionados),
        sucessos=sucessos,
        falhas=falhas,
        divergencias=divergencias,
        custo_usd=round(custo, 8),
        motivo_termino=motivo,
    )


def itens_para_revisao(
    conn: sqlite3.Connection, execucao_id: int, *, acordos: int = 1
) -> tuple[ItemRevisaoShadow, ...]:
    linhas = conn.execute(
        """
        SELECT rs.* FROM resposta_shadow rs
        WHERE rs.execucao_id = ?
          AND NOT EXISTS (SELECT 1 FROM revisao_shadow rv WHERE rv.resposta_id = rs.id)
        ORDER BY rs.divergente DESC, rs.id
        """,
        (execucao_id,),
    ).fetchall()
    divergentes = [linha for linha in linhas if linha["divergente"]]
    concordantes = [linha for linha in linhas if not linha["divergente"]]
    escolhidas = divergentes + sorted(
        concordantes,
        key=lambda linha: hashlib.sha256(f"{execucao_id}:{linha['id']}".encode()).digest(),
    )[:acordos]
    return tuple(
        ItemRevisaoShadow(
            resposta_id=int(linha["id"]),
            documento_id=int(linha["documento_id"]),
            divergente=bool(linha["divergente"]),
            producao=json.loads(linha["producao"]) if linha["producao"] else None,
            desafiante=json.loads(linha["desafiante"]) if linha["desafiante"] else None,
        )
        for linha in escolhidas
    )


def registrar_revisao(
    conn: sqlite3.Connection,
    resposta_id: int,
    *,
    revisor: str,
    veredito: str,
    nota: str | None,
    criado_em: str,
) -> int:
    cursor = conn.execute(
        """INSERT INTO revisao_shadow (resposta_id, revisor, veredito, nota, criado_em)
           VALUES (?, ?, ?, ?, ?)""",
        (resposta_id, revisor, veredito, nota, criado_em),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid
