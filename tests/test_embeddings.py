"""Testes com o modelo de embeddings REAL (não mockado) — verificado nesta sessão que
`paraphrase-multilingual-MiniLM-L12-v2` baixa e roda (ver cluster/embeddings.py). Baixa
~470MB na primeira execução em qualquer máquina (fica em cache do HuggingFace depois,
`~/.cache/huggingface`); requer rede só nesse primeiro uso. Não mockei isto de propósito
— é exatamente o componente que precisa ser validado contra comportamento real (cache
cross-lingual, dimensão do vetor), não contra uma resposta fabricada."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from synditracker.cluster.embeddings import GeradorEmbeddings


@pytest.fixture(scope="module")
def gerador() -> GeradorEmbeddings:
    return GeradorEmbeddings()


def test_dimensao_do_modelo(gerador: GeradorEmbeddings) -> None:
    assert gerador.dim == 384


def test_vetor_normalizado(gerador: GeradorEmbeddings) -> None:
    vetor = gerador.embed("Trabalhadores entraram em greve.")
    assert vetor.shape == (384,)
    assert np.linalg.norm(vetor) == pytest.approx(1.0, abs=1e-4)


def test_similaridade_cross_lingual_mesma_frase(gerador: GeradorEmbeddings) -> None:
    """Achado desta sessão: a mesma frase em pt/en tem similaridade ~0.986 nesse
    modelo — é a capacidade que justifica usar um modelo multilíngue aqui."""
    v_pt = gerador.embed("Trabalhadores da Amazon entraram em greve.")
    v_en = gerador.embed("Amazon workers went on strike.")
    sim = float(np.dot(v_pt, v_en))
    assert sim > 0.9


def test_eventos_diferentes_tem_similaridade_bem_menor(gerador: GeradorEmbeddings) -> None:
    v_greve = gerador.embed(
        "Greve de trabalhadores no centro de distribuicao da Amazon em Cajamar "
        "por reajuste salarial."
    )
    v_contratacao = gerador.embed(
        "A Amazon anunciou a contratacao de 5 mil temporarios para a Black Friday."
    )
    sim = float(np.dot(v_greve, v_contratacao))
    assert sim < 0.6  # bem abaixo do limiar de clusterização (0.75, cluster/events.py)


def test_cache_em_disco_evita_recomputar(gerador: GeradorEmbeddings, tmp_path: Path) -> None:
    gerador_com_cache = GeradorEmbeddings(cache_dir=tmp_path)
    v1 = gerador_com_cache.embed("texto de teste para cache")
    arquivos_apos_primeira_chamada = list(tmp_path.glob("*.npy"))
    assert len(arquivos_apos_primeira_chamada) == 1

    v2 = gerador_com_cache.embed("texto de teste para cache")  # deveria vir do cache
    assert list(tmp_path.glob("*.npy")) == arquivos_apos_primeira_chamada  # nenhum arquivo novo
    np.testing.assert_array_equal(v1, v2)


def test_embed_lote_bate_com_embed_individual(gerador: GeradorEmbeddings) -> None:
    textos = ["primeiro texto", "segundo texto bem diferente"]
    lote = gerador.embed_lote(textos)
    assert lote.shape == (2, 384)
    individual = gerador.embed(textos[0])
    np.testing.assert_allclose(lote[0], individual, atol=1e-5)
