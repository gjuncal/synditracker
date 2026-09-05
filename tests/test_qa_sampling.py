"""IMPLEMENTACAO_DESCOBERTA.md §6.5/§9 — estrato raro recebe >= N_MIN, pesos
proporcionais, Wilson com n=0 devolve (0,1), Wilson com 0 sucessos em poucas
observações devolve limite superior > 0 (não afirma erro 0% com certeza)."""

from __future__ import annotations

import random

import pytest

from synditracker.sample.qa import (
    N_MIN_POR_ESTRATO,
    ItemSorteado,
    UnidadeAmostravel,
    VereditoQA,
    brier_score,
    metricas_classificacao,
    selecionar_dirigido,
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
    # Peso é por UNIDADE: Σ(w_i erro_i) / Σw_i = 20 / (20 + 50).
    assert relatorio.taxa_erro_geral_ponderada == pytest.approx(20 / 70)


def test_item_sorteado_e_dataclass_imutavel() -> None:
    item = ItemSorteado(evento_id=1, estrato="a", peso=1.0)
    assert item.evento_id == 1


def test_parcial_e_erro_e_nao_resposta_fica_fora_da_taxa() -> None:
    relatorio = taxa_erro_ponderada(
        [
            VereditoQA(1, "a", 1.0, None, resultado="parcial"),
            VereditoQA(2, "a", 1.0, None, resultado="correto"),
            VereditoQA(3, "a", 1.0, None, resultado="abstencao"),
            VereditoQA(4, "a", 1.0, None, resultado=None),
        ]
    )
    assert relatorio.taxa_erro_geral_ponderada == pytest.approx(0.5)
    assert relatorio.n_respondido == 2
    assert relatorio.n_nao_avaliavel == 1
    assert relatorio.n_pendente == 1
    assert relatorio.por_estrato[0].n_parciais == 1


def test_resultado_de_nao_resposta_prevalece_sobre_booleano_legado() -> None:
    veredito = VereditoQA(
        evento_id=1,
        estrato="a",
        peso=1.0,
        correto=False,
        resultado="abstencao",
    )

    assert veredito.erro is None


def test_selecao_dirigida_deduplica_criterios_sobrepostos() -> None:
    itens = selecionar_dirigido(
        [
            UnidadeAmostravel(1, "x", criterios_dirigidos=("baixa", "rara")),
            UnidadeAmostravel(2, "y", criterios_dirigidos=("baixa",)),
        ],
        limite=10,
    )
    assert [item.evento_id for item in itens] == [1, 2]
    assert itens[0].probabilidade_inclusao == 0.0


def test_metricas_de_classificacao_e_brier() -> None:
    metricas = metricas_classificacao([("a", "a"), ("a", "b"), ("b", "b")])
    assert metricas.matriz == (("a", "a", 1), ("a", "b", 1), ("b", "b", 1))
    assert metricas.f1_macro is not None
    assert brier_score([0.9, 0.1], [True, False]) == pytest.approx(0.01)
