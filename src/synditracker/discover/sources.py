"""Ciclo de vida explícito de fontes descobertas (M4.5)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from synditracker.db.connection import transacao

TRANSICOES: dict[str, frozenset[str]] = {
    "candidata": frozenset({"em_teste", "suspensa"}),
    "em_teste": frozenset({"aprovada", "suspensa"}),
    "aprovada": frozenset({"ativa", "suspensa"}),
    "ativa": frozenset({"degradada", "suspensa"}),
    "degradada": frozenset({"ativa", "suspensa"}),
    "suspensa": frozenset({"em_teste"}),
}


@dataclass(frozen=True)
class MetricasFonte:
    fonte_id: int
    documentos: int
    extracoes_com_texto: int
    relevantes: int
    eventos: int
    dominios_duplicados: int


def transicionar(
    conn: sqlite3.Connection,
    fonte_id: int,
    *,
    novo_estado: str,
    agora: str,
    motivo: str | None = None,
) -> None:
    with transacao(conn, imediata=True):
        row = conn.execute(
            "SELECT estado_descoberta FROM fonte WHERE id = ?", (fonte_id,)
        ).fetchone()
        if row is None:
            raise ValueError(f"fonte inexistente: {fonte_id}")
        atual = str(row["estado_descoberta"])
        if novo_estado not in TRANSICOES.get(atual, frozenset()):
            raise ValueError(f"transição inválida de fonte: {atual} -> {novo_estado}")
        if novo_estado == "suspensa" and not motivo:
            raise ValueError("suspensão exige motivo")
        ativa = int(novo_estado in {"ativa", "degradada"})
        conn.execute(
            """UPDATE fonte SET estado_descoberta = ?, ativa = ?,
               motivo_suspensao = ?, estado_atualizado_em = ? WHERE id = ?""",
            (novo_estado, ativa, motivo if novo_estado == "suspensa" else None, agora, fonte_id),
        )


def metricas(conn: sqlite3.Connection, fonte_id: int) -> MetricasFonte:
    row = conn.execute(
        """SELECT f.id,
             COUNT(DISTINCT d.id) AS documentos,
             COUNT(DISTINCT CASE WHEN trim(COALESCE(d.texto, '')) <> '' THEN d.id END) AS texto,
             COUNT(DISTINCT CASE WHEN d.tier1_relevante = 1 THEN d.id END) AS relevantes,
             COUNT(DISTINCT d.evento_id) AS eventos,
             (SELECT COUNT(*) FROM fonte f2
                WHERE lower(replace(replace(f2.url, 'https://', ''), 'http://', '')) =
                      lower(replace(replace(f.url, 'https://', ''), 'http://', ''))
                  AND f2.id <> f.id) AS duplicados
           FROM fonte f LEFT JOIN documento d ON d.fonte_id = f.id
           WHERE f.id = ? GROUP BY f.id""",
        (fonte_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"fonte inexistente: {fonte_id}")
    return MetricasFonte(
        fonte_id=int(row["id"]),
        documentos=int(row["documentos"]),
        extracoes_com_texto=int(row["texto"]),
        relevantes=int(row["relevantes"]),
        eventos=int(row["eventos"]),
        dominios_duplicados=int(row["duplicados"]),
    )
