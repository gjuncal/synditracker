"""Roteamento pós-Sorter — decide fila humana, proposto, novidade ou incerto.
IMPLEMENTACAO_DESCOBERTA.md §5.7, PRECOLETA.md §5.3.

Ordem de precedência importa: novidade ganha de tudo, porque é onde mora o valor
analítico do escopo global (PRECOLETA.md §6.4 — "outro" é instrumento, não descarte).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Destino = Literal["humano", "proposto", "novidade", "incerto"]

LIMIAR_CONFIANCA_ALTA = 0.70
LIMIAR_CONFIANCA_BAIXA = 0.50


@dataclass(frozen=True)
class Rota:
    destino: Destino
    motivo: str


def rotear(
    *,
    repertorio: str,
    confianca_calibrada: float,
    e_vertical_foco: bool,
    entidade_nova: bool,
    orcamento_revisao_restante: int,
) -> Rota:
    if repertorio == "outro" or entidade_nova:
        return Rota(
            destino="novidade",
            motivo="repertorio='outro'" if repertorio == "outro" else "entidade nunca vista",
        )

    if e_vertical_foco and confianca_calibrada >= LIMIAR_CONFIANCA_ALTA:
        return Rota(destino="humano", motivo="vertical de foco, confiança alta")

    if confianca_calibrada < LIMIAR_CONFIANCA_BAIXA:
        if orcamento_revisao_restante > 0:
            return Rota(destino="humano", motivo="confiança baixa, orçamento disponível")
        return Rota(destino="incerto", motivo="confiança baixa, sem orçamento de revisão")

    return Rota(destino="proposto", motivo="fora da vertical de foco ou confiança média")
