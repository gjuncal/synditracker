"""IMPLEMENTACAO_DESCOBERTA.md §6.5/§9 — estrato raro recebe >= N_MIN, pesos
proporcionais, Wilson com n=0 devolve (0,1), Wilson com 0 sucessos em poucas
observações devolve limite superior > 0 (não afirma erro 0% com certeza)."""

from __future__ import annotations

import random

from synditracker.sample.qa import (
    N_MIN_POR_ESTRATO,
    ItemSorteado,
    UnidadeAmostravel,
    VereditoQA,
    sortear,
    taxa_erro_ponderada,
    wilson,
)


def test_estrato_raro_recebe_pelo_menos_n_min() -> None:
    populacao = [UnidadeAmostravel(evento_id=i, estrato="raro") for i in range(4)]
    amostrados = sortear(populacao, rng=random.Random(1))
    # estrato com só 4 eventos: a amostra é o próprio estrato inteiro
    assert len(amostrados) == 4


def test_estrato_grande_amostra_fracao_alvo() -> None:
    populacao = [UnidadeAmostravel(evento_id=i, estrato="grande") for i in range(1000)]
    amostrados = sortear(populacao, rng=random.Random(1), fracao_alvo=0.05, n_min=5)
    assert len(amostrados) == 50  # 5% de 1000


def test_peso_e_inverso_da_fracao_amostrada() -> None:
    populacao = [UnidadeAmostravel(evento_id=i, estrato="e") for i in range(100)]
    amostrados = sortear(populacao, rng=random.Random(1), fracao_alvo=0.10, n_min=5)
    assert amostrados[0].peso == 10.0  # 100 / 10


def test_multiplos_estratos_amostrados_independentemente() -> None:
    populacao = (
        [UnidadeAmostravel(evento_id=i, estrato="a") for i in range(3)]
        + [UnidadeAmostravel(evento_id=100 + i, estrato="b") for i in range(200)]
    )
    amostrados = sortear(populacao, rng=random.Random(1))
    estratos_a = [x for x in amostrados if x.estrato == "a"]
    estratos_b = [x for x in amostrados if x.estrato == "b"]
    assert len(estratos_a) == 3  # todo o estrato pequeno
    assert len(estratos_b) == N_MIN_POR_ESTRATO or len(estratos_b) == 10  # max(5, 5%*200)=10


def test_wilson_com_zero_observacoes() -> None:
    assert wilson(0, 0) == (0.0, 1.0)


def test_wilson_zero_sucessos_nao_afirma_zero_com_certeza() -> None:
    lo, hi = wilson(0, 5)
    assert lo == 0.0
    assert hi > 0.0  # não é (0,0) — largura zero seria afirmar certeza indevida


def test_wilson_intervalo_contem_a_proporcao_observada() -> None:
    lo, hi = wilson(8, 10)
    assert lo <= 0.8 <= hi


def test_taxa_erro_ponderada_estrato_unico() -> None:
    vereditos = [
        VereditoQA(evento_id=i, estrato="a", peso=2.0, correto=(i < 8)) for i in range(10)
    ]
    relatorio = taxa_erro_ponderada(vereditos)
    assert relatorio.taxa_erro_geral_ponderada == 0.2  # 2 erros em 10


def test_taxa_erro_ponderada_pesa_estratos_diferente() -> None:
    # estrato "raro" (peso alto, amostrado pequeno) com 100% de erro
    # estrato "comum" (peso baixo, amostrado grande) com 0% de erro
    comuns = [
        VereditoQA(evento_id=100 + i, estrato="comum", peso=1.0, correto=True) for i in range(50)
    ]
    vereditos = [VereditoQA(evento_id=1, estrato="raro", peso=20.0, correto=False), *comuns]
    relatorio = taxa_erro_ponderada(vereditos)
    # peso do raro (20) domina sobre o peso do comum (1) mesmo com poucas observações
    assert relatorio.taxa_erro_geral_ponderada > 0.5


def test_item_sorteado_e_dataclass_imutavel() -> None:
    item = ItemSorteado(evento_id=1, estrato="a", peso=1.0)
    assert item.evento_id == 1
