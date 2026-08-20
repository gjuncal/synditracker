"""IMPLEMENTACAO_DESCOBERTA.md §7/§9 — clusteriza descrições semelhantes de 'outro',
com o modelo real (mesma convenção de tests/test_embeddings.py: gerador é caro, escopo
de módulo)."""

from __future__ import annotations

import pytest

from synditracker.cluster.embeddings import GeradorEmbeddings
from synditracker.sort.novelty import ItemOutro, clusterizar, clusters_significativos


@pytest.fixture(scope="module")
def gerador() -> GeradorEmbeddings:
    return GeradorEmbeddings()


def test_lista_vazia_nao_produz_cluster(gerador: GeradorEmbeddings) -> None:
    assert clusterizar([], gerador) == []


def test_descricoes_parecidas_formam_um_cluster(gerador: GeradorEmbeddings) -> None:
    itens = [
        ItemOutro(evento_id=1, descricao="assembleia geral extraordinária dos trabalhadores"),
        ItemOutro(evento_id=2, descricao="assembleia geral dos trabalhadores da fábrica"),
        ItemOutro(evento_id=3, descricao="reunião geral extraordinária de trabalhadores"),
    ]
    clusters = clusterizar(itens, gerador)
    assert len(clusters) == 1
    assert clusters[0].tamanho == 3
    assert set(clusters[0].membros) == {1, 2, 3}


def test_descricoes_diferentes_formam_clusters_separados(gerador: GeradorEmbeddings) -> None:
    itens = [
        ItemOutro(evento_id=1, descricao="assembleia geral extraordinária dos trabalhadores"),
        ItemOutro(evento_id=2, descricao="lançamento de relatório anual de sustentabilidade"),
    ]
    clusters = clusterizar(itens, gerador)
    assert len(clusters) == 2


def test_um_item_forma_cluster_de_tamanho_um(gerador: GeradorEmbeddings) -> None:
    itens = [ItemOutro(evento_id=1, descricao="algo bem específico e único")]
    clusters = clusterizar(itens, gerador)
    assert len(clusters) == 1
    assert clusters[0].tamanho == 1


def test_clusters_significativos_filtra_ruido() -> None:
    from synditracker.sort.novelty import ClusterProposto

    clusters = [
        ClusterProposto(membros=(1,), descricao_representativa="x", tamanho=1),
        ClusterProposto(membros=(2, 3, 4), descricao_representativa="y", tamanho=3),
    ]
    significativos = clusters_significativos(clusters, tamanho_minimo=3)
    assert len(significativos) == 1
    assert significativos[0].tamanho == 3
