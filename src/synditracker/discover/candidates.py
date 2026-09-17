"""Fila persistente e auditoria de candidatos da descoberta (M4.2/M4.3)."""

from __future__ import annotations

import hashlib
import random
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from synditracker.db.connection import transacao
from synditracker.ingest.urlnorm import canonicalizar, dominio_de

ESTADOS_REJEITADOS = frozenset(
    {"rejeitado_tier0", "rejeitado_llm", "rejeitado_fetch", "expirado"}
)
MAX_TRECHO_AUDITORIA = 4000


@dataclass(frozen=True)
class Candidato:
    id: int
    url_original: str
    url_normalizada: str
    dominio: str
    estado: str
    documento_id: int | None
    n_tentativas_fetch: int


@dataclass(frozen=True)
class EstimativaRejeicoes:
    revisados: int
    relevantes: int
    proporcao_relevantes: float | None
    taxa_falsos_negativos: float | None


@dataclass(frozen=True)
class ItemAuditoria:
    id: int
    candidato_id: int
    estrato: str
    url: str
    dominio: str
    motivo: str | None
    trecho: str


def _linha(row: sqlite3.Row) -> Candidato:
    return Candidato(
        id=int(row["id"]),
        url_original=str(row["url_original"]),
        url_normalizada=str(row["url_normalizada"]),
        dominio=str(row["dominio"]),
        estado=str(row["estado"]),
        documento_id=int(row["documento_id"]) if row["documento_id"] is not None else None,
        n_tentativas_fetch=int(row["n_tentativas_fetch"]),
    )


def registrar(
    conn: sqlite3.Connection,
    *,
    url: str,
    varredura_id: int,
    alvo_id: int | None,
    provedor: str | None,
    consulta_normalizada: str | None,
    idioma: str | None,
    regiao: str | None,
    modalidade: str,
    prioridade: str,
    posicao: int | None,
    titulo: str | None,
    snippet: str | None,
    agora: str,
    retencao_dias: int = 30,
    expiracao_dias: int = 14,
) -> Candidato | None:
    url_norm = canonicalizar(url)
    dominio = dominio_de(url_norm)
    if not dominio:
        return None
    snippet_limpo = snippet[:1000] if snippet else None
    snippet_hash = (
        hashlib.sha256(snippet_limpo.encode("utf-8")).hexdigest() if snippet_limpo else None
    )
    reter_ate = (datetime.fromisoformat(agora) + timedelta(days=retencao_dias)).isoformat()
    expira_em = (datetime.fromisoformat(agora) + timedelta(days=expiracao_dias)).isoformat()
    with transacao(conn, imediata=True):
        documento = conn.execute(
            """SELECT id FROM documento WHERE url_normalizada = ?
               ORDER BY id LIMIT 1""",
            (url_norm,),
        ).fetchone()
        estado = "duplicado_vinculado" if documento is not None else "aguardando_fetch"
        documento_id = int(documento["id"]) if documento is not None else None
        conn.execute(
            """INSERT INTO candidato_descoberta
               (url_original, url_normalizada, dominio, idioma_estimado, titulo_busca,
                snippet, snippet_hash, estado, documento_id, descoberto_em, atualizado_em,
                expira_em, reter_ate)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(url_normalizada) DO UPDATE SET
                 atualizado_em = excluded.atualizado_em,
                 idioma_estimado = COALESCE(candidato_descoberta.idioma_estimado,
                                            excluded.idioma_estimado),
                 titulo_busca = COALESCE(candidato_descoberta.titulo_busca,
                                         excluded.titulo_busca),
                 snippet = COALESCE(candidato_descoberta.snippet, excluded.snippet),
                 snippet_hash = COALESCE(candidato_descoberta.snippet_hash,
                                         excluded.snippet_hash)""",
            (
                url,
                url_norm,
                dominio,
                idioma,
                titulo,
                snippet_limpo,
                snippet_hash,
                estado,
                documento_id,
                agora,
                agora,
                expira_em,
                reter_ate,
            ),
        )
        row = conn.execute(
            "SELECT id FROM candidato_descoberta WHERE url_normalizada = ?", (url_norm,)
        ).fetchone()
        assert row is not None
        candidato_id = int(row["id"])
        tem_primaria = conn.execute(
            "SELECT 1 FROM candidato_origem WHERE candidato_id = ? AND atribuicao_primaria = 1",
            (candidato_id,),
        ).fetchone()
        conn.execute(
            """INSERT OR IGNORE INTO candidato_origem
               (candidato_id, varredura_id, alvo_id, provedor, consulta_normalizada,
                idioma, regiao, modalidade, prioridade, posicao, atribuicao_primaria,
                descoberto_em)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                candidato_id,
                varredura_id,
                alvo_id,
                provedor,
                consulta_normalizada,
                idioma,
                regiao,
                modalidade,
                prioridade,
                posicao,
                int(tem_primaria is None),
                agora,
            ),
        )
        final = conn.execute(
            "SELECT * FROM candidato_descoberta WHERE id = ?", (candidato_id,)
        ).fetchone()
        assert final is not None
    return _linha(final)


def expirar_pendentes(conn: sqlite3.Connection, *, agora: str) -> int:
    """Expira somente trabalho que venceu na fila, sem tratá-lo como irrelevante."""
    cursor = conn.execute(
        """UPDATE candidato_descoberta
           SET estado = 'expirado', motivo = 'prazo_fila_excedido',
               trecho_auditoria = COALESCE(
                 trecho_auditoria,
                 substr(trim(COALESCE(titulo_busca, '') || char(10) ||
                             COALESCE(snippet, '')), 1, ?)
               ),
               reivindicado_por = NULL, reivindicado_ate = NULL, atualizado_em = ?
           WHERE estado IN ('aguardando_fetch','retry_agendado')
             AND expira_em IS NOT NULL AND expira_em <= ?""",
        (MAX_TRECHO_AUDITORIA, agora, agora),
    )
    return cursor.rowcount


def reivindicar(
    conn: sqlite3.Connection,
    candidato_id: int,
    *,
    worker: str,
    agora: str,
    ttl_segundos: int = 900,
) -> Candidato | None:
    ate = (datetime.fromisoformat(agora) + timedelta(seconds=ttl_segundos)).isoformat()
    with transacao(conn, imediata=True):
        cursor = conn.execute(
            """UPDATE candidato_descoberta
               SET reivindicado_por = ?, reivindicado_ate = ?, atualizado_em = ?
               WHERE id = ?
                 AND (estado = 'aguardando_fetch'
                      OR (estado = 'retry_agendado'
                          AND (proxima_tentativa_em IS NULL OR proxima_tentativa_em <= ?)))
                 AND (reivindicado_ate IS NULL OR reivindicado_ate <= ?)""",
            (worker, ate, agora, candidato_id, agora, agora),
        )
        if cursor.rowcount != 1:
            return None
        row = conn.execute(
            "SELECT * FROM candidato_descoberta WHERE id = ?", (candidato_id,)
        ).fetchone()
        assert row is not None
    return _linha(row)


def pendentes(
    conn: sqlite3.Connection, *, agora: str, limite: int | None = None
) -> list[Candidato]:
    sql = """SELECT * FROM candidato_descoberta
             WHERE (estado = 'aguardando_fetch'
                    OR (estado = 'retry_agendado'
                        AND (proxima_tentativa_em IS NULL OR proxima_tentativa_em <= ?)))
               AND (reivindicado_ate IS NULL OR reivindicado_ate <= ?)
             ORDER BY descoberto_em, id"""
    params: list[object] = [agora, agora]
    if limite is not None:
        sql += " LIMIT ?"
        params.append(limite)
    return [_linha(row) for row in conn.execute(sql, params)]


def iniciar_tentativa_fetch(
    conn: sqlite3.Connection, candidato_id: int, *, varredura_id: int, agora: str
) -> int:
    with transacao(conn, imediata=True):
        conn.execute(
            """UPDATE candidato_descoberta
               SET n_tentativas_fetch = n_tentativas_fetch + 1, atualizado_em = ?
               WHERE id = ?""",
            (agora, candidato_id),
        )
        numero = int(
            conn.execute(
                "SELECT n_tentativas_fetch FROM candidato_descoberta WHERE id = ?",
                (candidato_id,),
            ).fetchone()[0]
        )
        cursor = conn.execute(
            """INSERT INTO candidato_tentativa
               (candidato_id, varredura_id, etapa, numero, iniciada_em, status)
               VALUES (?, ?, 'fetch', ?, ?, 'reservada')""",
            (candidato_id, varredura_id, numero, agora),
        )
        assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def concluir_tentativa(
    conn: sqlite3.Connection,
    tentativa_id: int,
    *,
    status: str,
    agora: str,
    motivo: str | None = None,
    duracao_ms: int | None = None,
) -> None:
    conn.execute(
        """UPDATE candidato_tentativa SET concluida_em = ?, status = ?, motivo = ?,
           duracao_ms = ? WHERE id = ?""",
        (agora, status, motivo, duracao_ms, tentativa_id),
    )


def agendar_retry_ou_rejeitar(
    conn: sqlite3.Connection,
    candidato_id: int,
    *,
    agora: str,
    motivo: str,
    max_tentativas: int = 3,
) -> str:
    row = conn.execute(
        "SELECT n_tentativas_fetch FROM candidato_descoberta WHERE id = ?", (candidato_id,)
    ).fetchone()
    if row is None:
        raise ValueError(f"candidato inexistente: {candidato_id}")
    tentativa = int(row["n_tentativas_fetch"])
    if tentativa >= max_tentativas:
        estado = "rejeitado_fetch"
        proxima = None
    else:
        estado = "retry_agendado"
        minutos = min(24 * 60, 5 * (2 ** max(0, tentativa - 1)))
        proxima = (datetime.fromisoformat(agora) + timedelta(minutes=minutos)).isoformat()
    conn.execute(
        """UPDATE candidato_descoberta SET estado = ?, motivo = ?,
           proxima_tentativa_em = ?, reivindicado_por = NULL, reivindicado_ate = NULL,
           atualizado_em = ? WHERE id = ?""",
        (estado, motivo[:500], proxima, agora, candidato_id),
    )
    return estado


def registrar_extracao(
    conn: sqlite3.Connection,
    candidato_id: int,
    *,
    documento_id: int,
    idioma: str,
    agora: str,
) -> None:
    conn.execute(
        """UPDATE candidato_descoberta
           SET estado = 'aguardando_classificacao', documento_id = ?, idioma_estimado = ?,
               motivo = NULL, reivindicado_por = NULL, reivindicado_ate = NULL,
               atualizado_em = ? WHERE id = ?""",
        (documento_id, idioma, agora, candidato_id),
    )


def registrar_rejeicao(
    conn: sqlite3.Connection,
    candidato_id: int,
    *,
    estado: str,
    motivo: str,
    titulo: str | None,
    texto: str | None,
    insumo_hash: str | None,
    agora: str,
) -> None:
    if estado not in ESTADOS_REJEITADOS:
        raise ValueError(f"estado não é rejeição auditável: {estado}")
    trecho = "\n\n".join(parte for parte in (titulo, texto) if parte).strip()
    conn.execute(
        """UPDATE candidato_descoberta SET estado = ?, motivo = ?, trecho_auditoria = ?,
           insumo_hash = ?, reivindicado_por = NULL, reivindicado_ate = NULL,
           atualizado_em = ? WHERE id = ?""",
        (estado, motivo[:500], trecho[:MAX_TRECHO_AUDITORIA] or None, insumo_hash, agora,
         candidato_id),
    )


def marcar_classificacao_de_documento(
    conn: sqlite3.Connection, documento_id: int, *, relevante: bool, agora: str
) -> None:
    estado = "classificado" if relevante else "rejeitado_llm"
    documento = conn.execute(
        "SELECT titulo, texto, content_hash FROM documento WHERE id = ?", (documento_id,)
    ).fetchone()
    trecho = None
    insumo_hash = None
    if documento is not None and not relevante:
        trecho = "\n\n".join(
            parte for parte in (documento["titulo"], documento["texto"]) if parte
        )[:MAX_TRECHO_AUDITORIA] or None
        insumo_hash = documento["content_hash"]
    conn.execute(
        """UPDATE candidato_descoberta
           SET estado = ?, motivo = ?, trecho_auditoria = COALESCE(trecho_auditoria, ?),
               insumo_hash = COALESCE(insumo_hash, ?), atualizado_em = ?
           WHERE documento_id = ?""",
        (estado, None if relevante else "llm_nao_relevante", trecho, insumo_hash,
         agora, documento_id),
    )


def sortear_auditoria(
    conn: sqlite3.Connection,
    *,
    por_estrato: int,
    semente: int,
    agora: str,
) -> int:
    rng = random.Random(semente)
    rows = conn.execute(
        """SELECT c.id, c.estado || '|' || COALESCE(c.idioma_estimado, 'und') AS estrato
           FROM candidato_descoberta c
           WHERE c.estado IN ('rejeitado_tier0','rejeitado_llm','rejeitado_fetch','expirado')
             AND c.trecho_auditoria IS NOT NULL
             AND NOT EXISTS (SELECT 1 FROM auditoria_rejeicao a WHERE a.candidato_id = c.id)
           ORDER BY c.id"""
    ).fetchall()
    grupos: dict[str, list[int]] = {}
    for row in rows:
        grupos.setdefault(str(row["estrato"]), []).append(int(row["id"]))
    inseridos = 0
    for estrato, ids in sorted(grupos.items()):
        n = min(por_estrato, len(ids))
        selecionados = rng.sample(ids, n)
        probabilidade = n / len(ids)
        conn.executemany(
            """INSERT INTO auditoria_rejeicao
               (candidato_id, estrato, probabilidade_inclusao, sorteado_em)
               VALUES (?, ?, ?, ?)""",
            ((candidato_id, estrato, probabilidade, agora) for candidato_id in selecionados),
        )
        inseridos += n
    return inseridos


def estimar_rejeicoes(
    conn: sqlite3.Connection, *, total_relevantes_universo: int | None = None
) -> EstimativaRejeicoes:
    rows = conn.execute(
        """SELECT resultado, probabilidade_inclusao FROM auditoria_rejeicao
           WHERE estado = 'revisado' AND resultado IN ('relevante','irrelevante')"""
    ).fetchall()
    if not rows:
        return EstimativaRejeicoes(0, 0, None, None)
    pesos = [1.0 / float(row["probabilidade_inclusao"]) for row in rows]
    relevantes = [row["resultado"] == "relevante" for row in rows]
    estimado_relevantes = sum(peso for peso, relevante in zip(pesos, relevantes, strict=True)
                              if relevante)
    estimado_total = sum(pesos)
    proporcao = estimado_relevantes / estimado_total if estimado_total else None
    taxa_fn = None
    if total_relevantes_universo is not None and total_relevantes_universo > 0:
        taxa_fn = min(1.0, estimado_relevantes / total_relevantes_universo)
    return EstimativaRejeicoes(
        revisados=len(rows),
        relevantes=sum(relevantes),
        proporcao_relevantes=proporcao,
        taxa_falsos_negativos=taxa_fn,
    )


def fila_auditoria(conn: sqlite3.Connection, *, limite: int = 25) -> list[ItemAuditoria]:
    rows = conn.execute(
        """SELECT a.id, a.candidato_id, a.estrato, c.url_original, c.dominio,
                  c.motivo, c.trecho_auditoria
           FROM auditoria_rejeicao a
           JOIN candidato_descoberta c ON c.id = a.candidato_id
           WHERE a.estado = 'pendente'
           ORDER BY a.sorteado_em, a.id LIMIT ?""",
        (limite,),
    ).fetchall()
    return [
        ItemAuditoria(
            id=int(row["id"]),
            candidato_id=int(row["candidato_id"]),
            estrato=str(row["estrato"]),
            url=str(row["url_original"]),
            dominio=str(row["dominio"]),
            motivo=row["motivo"],
            trecho=str(row["trecho_auditoria"]),
        )
        for row in rows
    ]


def julgar_auditoria(
    conn: sqlite3.Connection,
    auditoria_id: int,
    *,
    resultado: str,
    revisado_em: str,
    revisor_id: str,
    nota: str | None = None,
) -> None:
    permitidos = {"relevante", "irrelevante", "falha_tecnica", "conteudo_indisponivel"}
    if resultado not in permitidos:
        raise ValueError(f"resultado de auditoria inválido: {resultado}")
    estado = "nao_avaliavel" if resultado == "conteudo_indisponivel" else "revisado"
    cursor = conn.execute(
        """UPDATE auditoria_rejeicao SET estado = ?, resultado = ?, revisado_em = ?,
           revisor_id = ?, nota = ? WHERE id = ? AND estado = 'pendente'""",
        (estado, resultado, revisado_em, revisor_id, nota, auditoria_id),
    )
    if cursor.rowcount != 1:
        raise ValueError("item de auditoria inexistente ou já decidido")


def aplicar_retencao(conn: sqlite3.Connection, *, agora: str) -> int:
    """Redige insumo/URL após a janela, mantendo somente hash, domínio e métricas."""
    rows = conn.execute(
        """SELECT id, url_normalizada FROM candidato_descoberta
           WHERE estado IN ('rejeitado_tier0','rejeitado_llm','rejeitado_fetch','expirado')
             AND reter_ate IS NOT NULL AND reter_ate <= ?
             AND url_original NOT LIKE 'redigido:%'""",
        (agora,),
    ).fetchall()
    for row in rows:
        digest = hashlib.sha256(str(row["url_normalizada"]).encode("utf-8")).hexdigest()
        conn.execute(
            """UPDATE candidato_descoberta SET url_original = ?, url_normalizada = ?,
               titulo_busca = NULL, snippet = NULL, trecho_auditoria = NULL,
               atualizado_em = ? WHERE id = ?""",
            (f"redigido:{digest}", f"redigido:{digest}", agora, row["id"]),
        )
    return len(rows)
