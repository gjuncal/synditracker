"""Livro de orçamento persistente da descoberta (M4.1).

Reserva e consumo são operações distintas: um lote concorrente reserva antes de sair
para a rede e só depois converte a reserva em consumo. Assim, dois workers não podem
ambos observar o mesmo saldo. Cancelamento devolve a parte ainda não consumida.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from synditracker.db.connection import transacao

Dimensao = str


@dataclass(frozen=True)
class SaldoOrcamento:
    dimensao: str
    limite: float
    reservado: float
    consumido: float
    tolerancia: float

    @property
    def disponivel(self) -> float:
        return max(0.0, self.limite + self.tolerancia - self.reservado)


def inicializar(
    conn: sqlite3.Connection,
    varredura_id: int,
    limites: dict[str, float],
    *,
    tolerancias: dict[str, float] | None = None,
) -> None:
    tolerancias = tolerancias or {}
    conn.executemany(
        """INSERT INTO orcamento_descoberta
           (varredura_id, dimensao, limite, tolerancia)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(varredura_id, dimensao) DO NOTHING""",
        (
            (varredura_id, dimensao, float(limite), float(tolerancias.get(dimensao, 0)))
            for dimensao, limite in limites.items()
        ),
    )


def saldo(conn: sqlite3.Connection, varredura_id: int, dimensao: Dimensao) -> SaldoOrcamento:
    row = conn.execute(
        """SELECT dimensao, limite, reservado, consumido, tolerancia
           FROM orcamento_descoberta WHERE varredura_id = ? AND dimensao = ?""",
        (varredura_id, dimensao),
    ).fetchone()
    if row is None:
        raise ValueError(f"orçamento não inicializado: {varredura_id}/{dimensao}")
    return SaldoOrcamento(
        dimensao=str(row["dimensao"]),
        limite=float(row["limite"]),
        reservado=float(row["reservado"]),
        consumido=float(row["consumido"]),
        tolerancia=float(row["tolerancia"]),
    )


def reservar(
    conn: sqlite3.Connection, varredura_id: int, dimensao: Dimensao, quantidade: float
) -> bool:
    if quantidade < 0:
        raise ValueError("quantidade de reserva não pode ser negativa")
    with transacao(conn, imediata=True):
        cursor = conn.execute(
            """UPDATE orcamento_descoberta
               SET reservado = reservado + :quantidade
               WHERE varredura_id = :varredura_id AND dimensao = :dimensao
                 AND reservado + :quantidade <= limite + tolerancia""",
            {
                "quantidade": float(quantidade),
                "varredura_id": varredura_id,
                "dimensao": dimensao,
            },
        )
    return cursor.rowcount == 1


def consumir(
    conn: sqlite3.Connection, varredura_id: int, dimensao: Dimensao, quantidade: float
) -> None:
    if quantidade < 0:
        raise ValueError("consumo não pode ser negativo")
    with transacao(conn, imediata=True):
        cursor = conn.execute(
            """UPDATE orcamento_descoberta
               SET consumido = consumido + :quantidade
               WHERE varredura_id = :varredura_id AND dimensao = :dimensao
                 AND consumido + :quantidade <= reservado + tolerancia""",
            {
                "quantidade": float(quantidade),
                "varredura_id": varredura_id,
                "dimensao": dimensao,
            },
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"consumo sem reserva: {varredura_id}/{dimensao}")


def liberar(
    conn: sqlite3.Connection, varredura_id: int, dimensao: Dimensao, quantidade: float
) -> None:
    """Libera apenas reserva ainda não consumida; útil em cancelamento/falha pré-despacho."""
    if quantidade < 0:
        raise ValueError("liberação não pode ser negativa")
    with transacao(conn, imediata=True):
        cursor = conn.execute(
            """UPDATE orcamento_descoberta
               SET reservado = reservado - :quantidade
               WHERE varredura_id = :varredura_id AND dimensao = :dimensao
                 AND reservado - :quantidade >= consumido""",
            {
                "quantidade": float(quantidade),
                "varredura_id": varredura_id,
                "dimensao": dimensao,
            },
        )
        if cursor.rowcount != 1:
            raise RuntimeError(f"liberação excede reserva livre: {varredura_id}/{dimensao}")
