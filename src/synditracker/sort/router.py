"""Roteamento pós-Sorter — decide fila humana, proposto, novidade ou incerto.
IMPLEMENTACAO_DESCOBERTA.md §5.7, PRECOLETA.md §5.3.

Ordem de precedência importa: novidade ganha de tudo, porque é onde mora o valor
analítico do escopo global (PRECOLETA.md §6.4 — "outro" é instrumento, não descarte).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Destino = Literal["descartado", "humano", "proposto", "novidade", "incerto"]

LIMIAR_CONFIANCA_ALTA = 0.70
LIMIAR_CONFIANCA_BAIXA = 0.50


@dataclass(frozen=True)
class Rota:
    destino: Destino
    motivo: str


def rotear(
    *,
    e_acao_sindical: bool,
    repertorio: str,
    confianca_calibrada: float,
    e_vertical_foco: bool,
    entidade_nova: bool,
    orcamento_revisao_restante: int,
) -> Rota:
    """`e_acao_sindical` vem PRIMEIRO, e essa ordem é a correção do portão da onda 3.2.

    Antes, a função só olhava `repertorio == "outro"` e mandava tudo para `novidade`.
    Isso confundia duas coisas que não têm nada a ver uma com a outra:

    - **é ação sindical, de um tipo que o codebook não tem** → novidade genuína, é
      exatamente onde mora o valor analítico do escopo global (PRECOLETA.md §6.4);
    - **não é ação sindical** → ruído que o Tier 0-D deixou passar, e que o LLM está
      justamente ali para barrar.

    As duas produziam `repertorio='outro'` e as duas iam para a fila humana, que é o
    recurso escasso do projeto (decisão travada nº 8). Era isso que sustentava o número
    do portão — "o Sorter classificou 65% como `outro`" foi medido sobre saída CRUA de
    varredura, onde boa parte dos documentos legitimamente não é ação sindical.

    Medido em 2026-08-27 contra os 30 documentos do gold, que SÃO ação sindical real:
    `outro` = **0 de 26**, e o acerto de categoria (88,5%) ficou acima do próprio Tier 2.
    O classificador nunca foi o problema.

    `descartado` nunca chega à coluna `rota` do banco: documento que não é ação sindical
    não vira evento nenhum, então não há linha onde gravar rota.
    """
    if not e_acao_sindical:
        return Rota(destino="descartado", motivo="LLM não reconheceu ação sindical coletiva")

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
