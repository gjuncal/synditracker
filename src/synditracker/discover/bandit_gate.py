"""Gate factual para política adaptativa; não implementa nem ativa um bandit (M4.7)."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class GateBandit:
    elegivel: bool
    varreduras_maduras: int
    origens_com_feedback: int
    julgamentos_qa: int
    motivos: tuple[str, ...]


def avaliar(
    conn: sqlite3.Connection,
    *,
    minimo_varreduras: int = 4,
    minimo_origens: int = 12,
    minimo_julgamentos_qa: int = 50,
) -> GateBandit:
    varreduras = int(
        conn.execute(
            """SELECT COUNT(*) FROM varredura
               WHERE estado_metricas = 'final' AND estado_execucao = 'concluida'"""
        ).fetchone()[0]
    )
    origens = int(
        conn.execute(
            """SELECT COUNT(DISTINCT o.alvo_id)
               FROM candidato_origem o
               JOIN candidato_descoberta c ON c.id = o.candidato_id
               JOIN documento d ON d.id = c.documento_id
               JOIN evento e ON e.id = d.evento_id
               WHERE o.atribuicao_primaria = 1
                 AND e.status_verificacao IN ('ratificado','rejeitado')"""
        ).fetchone()[0]
    )
    julgamentos = int(
        conn.execute(
            """SELECT COUNT(DISTINCT amostra_id) FROM qa_julgamento
               WHERE resultado IN ('correto','incorreto','parcial')"""
        ).fetchone()[0]
    )
    motivos: list[str] = []
    if varreduras < minimo_varreduras:
        motivos.append(f"varreduras maduras {varreduras}/{minimo_varreduras}")
    if origens < minimo_origens:
        motivos.append(f"origens com feedback {origens}/{minimo_origens}")
    if julgamentos < minimo_julgamentos_qa:
        motivos.append(f"julgamentos QA {julgamentos}/{minimo_julgamentos_qa}")
    # Elegibilidade só autoriza experimento canário posterior; não ativa política.
    return GateBandit(
        elegivel=not motivos,
        varreduras_maduras=varreduras,
        origens_com_feedback=origens,
        julgamentos_qa=julgamentos,
        motivos=tuple(motivos),
    )
