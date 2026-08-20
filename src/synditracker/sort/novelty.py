"""Detecção de novidade taxonômica — "outro" vira instrumento, não descarte.
PRECOLETA.md §5.5, IMPLEMENTACAO_DESCOBERTA.md §5.

Clusteriza os positivos com `repertorio="outro"` pela `descricao_do_tipo` (a
matéria-prima que `sort/schemas.py` exige preencher). Um cluster que cresce ao longo de
várias execuções é candidato a virar categoria nova no codebook — a decisão continua
humana (revisão de codebook); este módulo só agrupa e relata.

Regra dura: NUNCA reclassificação automática para a categoria mais próxima.
Reclassificar em silêncio apaga a descoberta — é o modo de falha que faria a varredura
inteira não servir para nada.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from synditracker.cluster.embeddings import GeradorEmbeddings

LIMIAR_SIMILARIDADE_CLUSTER = 0.70
TAMANHO_MINIMO_SIGNIFICATIVO = 3


@dataclass(frozen=True)
class ItemOutro:
    evento_id: int
    descricao: str


@dataclass(frozen=True)
class ClusterProposto:
    membros: tuple[int, ...]
    descricao_representativa: str
    tamanho: int


def clusterizar(
    itens: list[ItemOutro],
    gerador: GeradorEmbeddings,
    *,
    limiar: float = LIMIAR_SIMILARIDADE_CLUSTER,
) -> list[ClusterProposto]:
    """Linkagem única gulosa: cada item entra no primeiro cluster cujo representante
    (primeiro membro) tem similaridade >= limiar mais alta; senão abre cluster novo.
    Simples de propósito — o valor está em capturar o sinal, não em otimizar o
    agrupamento (refinar isso é trabalho de milestone futuro, se o volume exigir)."""
    if not itens:
        return []

    vetores = gerador.embed_lote([item.descricao for item in itens])
    clusters: list[list[int]] = []
    representantes: list[np.ndarray] = []

    for i in range(len(itens)):
        vetor = vetores[i]
        melhor_cluster: int | None = None
        melhor_sim = -1.0
        for c, rep in enumerate(representantes):
            sim = float(vetor @ rep)
            if sim >= limiar and sim > melhor_sim:
                melhor_sim = sim
                melhor_cluster = c
        if melhor_cluster is not None:
            clusters[melhor_cluster].append(i)
        else:
            clusters.append([i])
            representantes.append(vetor)

    return [
        ClusterProposto(
            membros=tuple(itens[i].evento_id for i in indices),
            descricao_representativa=itens[indices[0]].descricao,
            tamanho=len(indices),
        )
        for indices in clusters
    ]


def clusters_significativos(
    clusters: list[ClusterProposto], *, tamanho_minimo: int = TAMANHO_MINIMO_SIGNIFICATIVO
) -> list[ClusterProposto]:
    """Filtra ruído: cluster de 1-2 itens é provavelmente erro de classificação
    isolado, não repertório novo de verdade. Heurística, não validada contra dado
    real — ajustar quando houver volume de varredura de verdade."""
    return [c for c in clusters if c.tamanho >= tamanho_minimo]
