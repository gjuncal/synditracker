"""Vector store em memória — NumPy puro, busca por cosseno O(n) dentro do bloco.
IMPLEMENTATION_PLAN.md §1, §7 M5, §9.1.

Interface pensada para ser trocável por `sqlite-vec` sem tocar quem chama (gatilho de
troca documentado: IMPLEMENTATION_PLAN.md §9.1 — > ~50-100 mil vetores ou startup
lento). Vetores aqui já vêm normalizados (norma 1) de `cluster/embeddings.py`, então
cosseno = produto escalar — não precisa dividir por norma a cada busca.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from synditracker.resolve.blocking import ChaveBloco


@dataclass(frozen=True)
class Hit:
    item_id: int
    similaridade: float


class VectorStore(Protocol):
    def add(self, item_id: int, vetor: np.ndarray, *, bloco: ChaveBloco | None = None) -> None: ...

    def buscar(
        self, vetor: np.ndarray, k: int, *, blocos: list[ChaveBloco] | None = None
    ) -> list[Hit]: ...


class NumpyVectorStore:
    def __init__(self) -> None:
        self._ids: list[int] = []
        self._vetores: list[np.ndarray] = []
        self._blocos: list[ChaveBloco | None] = []

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, item_id: int, vetor: np.ndarray, *, bloco: ChaveBloco | None = None) -> None:
        self._ids.append(item_id)
        self._vetores.append(vetor)
        self._blocos.append(bloco)

    def buscar(
        self, vetor: np.ndarray, k: int, *, blocos: list[ChaveBloco] | None = None
    ) -> list[Hit]:
        indices = self._indices_do_bloco(blocos)
        if not indices:
            return []
        matriz = np.stack([self._vetores[i] for i in indices])
        similaridades = matriz @ vetor  # vetores unitários -> produto escalar = cosseno
        ordem = np.argsort(-similaridades)[:k]
        return [
            Hit(item_id=self._ids[indices[i]], similaridade=float(similaridades[i]))
            for i in ordem
        ]

    def _indices_do_bloco(self, blocos: list[ChaveBloco] | None) -> list[int]:
        if blocos is None:
            return list(range(len(self._ids)))
        blocos_set = set(blocos)
        return [i for i, b in enumerate(self._blocos) if b in blocos_set]
