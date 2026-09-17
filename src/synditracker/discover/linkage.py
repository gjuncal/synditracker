"""Propostas humanas e fusão/desfusão auditável de eventos (M4.6).

Reconhecer a mesma ação é diferente de deduplicar documento e de formar campanha. Este
módulo não cria proposta automaticamente: o algoritmo só pode ser ligado após avaliação
em pares humanos. A aplicação de uma decisão move vínculos documentais, preserva ambos
os IDs de evento e registra informação suficiente para desfazer a operação.
"""

from __future__ import annotations

import sqlite3

from synditracker.db.connection import transacao


def propor(
    conn: sqlite3.Connection,
    evento_a_id: int,
    evento_b_id: int,
    *,
    similaridade: float | None,
    metodo: str,
    criado_em: str,
) -> int:
    a, b = sorted((evento_a_id, evento_b_id))
    if a == b:
        raise ValueError("linkage exige dois eventos distintos")
    conn.execute(
        """INSERT INTO proposta_linkage_evento
           (evento_a_id, evento_b_id, similaridade, metodo, criado_em)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(evento_a_id, evento_b_id, metodo) DO NOTHING""",
        (a, b, similaridade, metodo, criado_em),
    )
    row = conn.execute(
        """SELECT id FROM proposta_linkage_evento
           WHERE evento_a_id = ? AND evento_b_id = ? AND metodo = ?""",
        (a, b, metodo),
    ).fetchone()
    assert row is not None
    return int(row["id"])


def decidir(
    conn: sqlite3.Connection,
    proposta_id: int,
    *,
    estado: str,
    decidido_em: str,
    decidido_por: str,
    nota: str | None = None,
) -> None:
    if estado not in {"mesma_acao", "acoes_distintas", "incerto"}:
        raise ValueError(f"decisão de linkage inválida: {estado}")
    conn.execute(
        """UPDATE proposta_linkage_evento SET estado = ?, decidido_em = ?,
           decidido_por = ?, nota = ? WHERE id = ? AND estado = 'pendente'""",
        (estado, decidido_em, decidido_por, nota, proposta_id),
    )


def fundir(
    conn: sqlite3.Connection,
    *,
    evento_origem_id: int,
    evento_destino_id: int,
    proposta_id: int,
    aplicada_em: str,
    aplicada_por: str,
    motivo: str,
) -> int:
    with transacao(conn, imediata=True):
        proposta = conn.execute(
            """SELECT estado, evento_a_id, evento_b_id FROM proposta_linkage_evento
               WHERE id = ?""",
            (proposta_id,),
        ).fetchone()
        if proposta is None or proposta["estado"] != "mesma_acao":
            raise ValueError("fusão exige proposta decidida como mesma ação")
        if {evento_origem_id, evento_destino_id} != {
            int(proposta["evento_a_id"]), int(proposta["evento_b_id"])
        }:
            raise ValueError("eventos não correspondem à proposta")
        origem = conn.execute(
            "SELECT estado_linkage FROM evento WHERE id = ?", (evento_origem_id,)
        ).fetchone()
        destino = conn.execute(
            "SELECT estado_linkage FROM evento WHERE id = ?", (evento_destino_id,)
        ).fetchone()
        if origem is None or destino is None or origem[0] != "ativo" or destino[0] != "ativo":
            raise ValueError("fusão exige dois eventos ativos")
        cursor = conn.execute(
            """INSERT INTO fusao_evento
               (evento_origem_id, evento_destino_id, proposta_id, aplicada_em,
                aplicada_por, motivo)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (evento_origem_id, evento_destino_id, proposta_id, aplicada_em, aplicada_por, motivo),
        )
        assert cursor.lastrowid is not None
        fusao_id = int(cursor.lastrowid)
        documentos = conn.execute(
            "SELECT id FROM documento WHERE evento_id = ? ORDER BY id", (evento_origem_id,)
        ).fetchall()
        conn.executemany(
            """INSERT INTO fusao_evento_documento
               (fusao_id, documento_id, evento_anterior_id) VALUES (?, ?, ?)""",
            ((fusao_id, row["id"], evento_origem_id) for row in documentos),
        )
        conn.execute(
            "UPDATE documento SET evento_id = ? WHERE evento_id = ?",
            (evento_destino_id, evento_origem_id),
        )
        conn.execute(
            """UPDATE candidato_descoberta SET documento_id = documento_id
               WHERE documento_id IN (SELECT documento_id FROM fusao_evento_documento
                                      WHERE fusao_id = ?)""",
            (fusao_id,),
        )
        conn.execute(
            """UPDATE evento SET estado_linkage = 'fundido', fundido_em_evento_id = ?
               WHERE id = ?""",
            (evento_destino_id, evento_origem_id),
        )
    return fusao_id


def desfazer(
    conn: sqlite3.Connection,
    fusao_id: int,
    *,
    desfeita_em: str,
    desfeita_por: str,
) -> None:
    with transacao(conn, imediata=True):
        fusao = conn.execute(
            "SELECT * FROM fusao_evento WHERE id = ? AND estado = 'aplicada'", (fusao_id,)
        ).fetchone()
        if fusao is None:
            raise ValueError("fusão inexistente ou já desfeita")
        conn.execute(
            """UPDATE documento SET evento_id = (
                 SELECT fd.evento_anterior_id FROM fusao_evento_documento fd
                 WHERE fd.fusao_id = ? AND fd.documento_id = documento.id)
               WHERE id IN (SELECT documento_id FROM fusao_evento_documento WHERE fusao_id = ?)""",
            (fusao_id, fusao_id),
        )
        conn.execute(
            """UPDATE evento SET estado_linkage = 'ativo', fundido_em_evento_id = NULL
               WHERE id = ?""",
            (fusao["evento_origem_id"],),
        )
        conn.execute(
            """UPDATE fusao_evento SET estado = 'desfeita', desfeita_em = ?,
               desfeita_por = ? WHERE id = ?""",
            (desfeita_em, desfeita_por, fusao_id),
        )
