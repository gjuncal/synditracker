from __future__ import annotations

import numpy as np

from synditracker.cluster.events import propor_vinculo
from synditracker.cluster.store import NumpyVectorStore
from synditracker.resolve.blocking import chave_bloco


def _v(*vals: float) -> np.ndarray:
    arr = np.array(vals, dtype=np.float32)
    return arr / np.linalg.norm(arr)


def test_propoe_evento_novo_quando_bloco_vazio() -> None:
    store = NumpyVectorStore()
    chave = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    proposta = propor_vinculo(_v(1.0, 0.0), chave, store)
    assert proposta.evento_id_existente is None
    assert proposta.similaridade is None


def test_propoe_juntar_quando_similaridade_acima_do_limiar() -> None:
    store = NumpyVectorStore()
    chave = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    store.add(42, _v(1.0, 0.0), bloco=chave)

    proposta = propor_vinculo(_v(0.99, 0.05), chave, store, limiar=0.75)
    assert proposta.evento_id_existente == 42
    assert proposta.similaridade is not None
    assert proposta.similaridade >= 0.75


def test_propoe_evento_novo_quando_similaridade_abaixo_do_limiar() -> None:
    store = NumpyVectorStore()
    chave = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    store.add(42, _v(1.0, 0.0), bloco=chave)

    proposta = propor_vinculo(_v(0.0, 1.0), chave, store, limiar=0.75)
    assert proposta.evento_id_existente is None
    assert proposta.similaridade is not None
    assert proposta.similaridade < 0.75


def test_busca_considera_blocos_vizinhos_para_cobrir_borda() -> None:
    """Mesmo cenário de test_blocking.py::test_blocos_candidatos_cobre_borda_de_bucket —
    aqui provado ponta a ponta: um evento registrado no bucket de 2025-11-01 é
    encontrado por um documento de 2025-11-03, que cai num bucket fixo diferente."""
    store = NumpyVectorStore()
    chave_evento_existente = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-01")
    store.add(1, _v(1.0, 0.0), bloco=chave_evento_existente)

    chave_documento_novo = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-03")
    assert chave_documento_novo != chave_evento_existente  # bucket fixo diferente, de fato

    proposta = propor_vinculo(_v(1.0, 0.0), chave_documento_novo, store, limiar=0.75)
    assert proposta.evento_id_existente == 1


def test_nunca_propoe_alem_do_bloco_correto() -> None:
    """Mesmo com similaridade de texto altíssima, empresa diferente não deveria fundir —
    blocagem existe exatamente para impedir isso antes mesmo de chegar no cosseno."""
    store = NumpyVectorStore()
    bloco_amazon = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    bloco_outra_empresa = chave_bloco(empresa_id=2, pais="BR", data_evento="2025-11-28")
    store.add(1, _v(1.0, 0.0), bloco=bloco_amazon)

    proposta = propor_vinculo(_v(1.0, 0.0), bloco_outra_empresa, store, limiar=0.75)
    assert proposta.evento_id_existente is None
