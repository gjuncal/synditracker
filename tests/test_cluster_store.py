from __future__ import annotations

import numpy as np

from synditracker.cluster.store import NumpyVectorStore
from synditracker.resolve.blocking import chave_bloco


def _v(*vals: float) -> np.ndarray:
    arr = np.array(vals, dtype=np.float32)
    return arr / np.linalg.norm(arr)


def test_store_vazio_retorna_lista_vazia() -> None:
    store = NumpyVectorStore()
    assert store.buscar(_v(1.0, 0.0), k=1) == []


def test_busca_sem_filtro_de_bloco_ordena_por_similaridade() -> None:
    store = NumpyVectorStore()
    store.add(1, _v(1.0, 0.0))
    store.add(2, _v(0.0, 1.0))
    store.add(3, _v(0.9, 0.1))

    hits = store.buscar(_v(1.0, 0.0), k=3)
    assert [h.item_id for h in hits] == [1, 3, 2]
    assert hits[0].similaridade == 1.0


def test_busca_respeita_k() -> None:
    store = NumpyVectorStore()
    for i in range(5):
        store.add(i, _v(1.0, i * 0.01))
    hits = store.buscar(_v(1.0, 0.0), k=2)
    assert len(hits) == 2


def test_filtro_de_bloco_exclui_itens_de_outro_bloco() -> None:
    store = NumpyVectorStore()
    bloco_a = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    bloco_b = chave_bloco(empresa_id=2, pais="US", data_evento="2025-11-28")

    store.add(1, _v(1.0, 0.0), bloco=bloco_a)
    store.add(2, _v(1.0, 0.0), bloco=bloco_b)

    hits = store.buscar(_v(1.0, 0.0), k=5, blocos=[bloco_a])
    assert [h.item_id for h in hits] == [1]


def test_item_sem_bloco_nao_aparece_em_busca_filtrada() -> None:
    store = NumpyVectorStore()
    bloco = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    store.add(1, _v(1.0, 0.0), bloco=None)
    hits = store.buscar(_v(1.0, 0.0), k=5, blocos=[bloco])
    assert hits == []


def test_len() -> None:
    store = NumpyVectorStore()
    assert len(store) == 0
    store.add(1, _v(1.0, 0.0))
    assert len(store) == 1
