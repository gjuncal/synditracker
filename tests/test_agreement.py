"""IMPLEMENTATION_PLAN.md §7 M7 — tela 4 (Concordância). Cobre a variante nominal
(Camada A) e a generalização soft-match/Jaccard (Camadas B/C multi-label)."""

from __future__ import annotations

from synditracker.coding.agreement import alpha, alpha_nominal, alpha_soft_match


def test_alpha_nominal_acordo_perfeito() -> None:
    dados = {
        1: {"h1": ["greve_total"], "h2": ["greve_total"]},
        2: {"h1": ["boicote"], "h2": ["boicote"]},
    }
    resultado = alpha_nominal(dados)
    assert resultado.alpha == 1.0
    assert resultado.n_unidades_multiplas == 2
    assert resultado.variante == "nominal"


def test_alpha_nominal_desacordo_total_e_negativo() -> None:
    dados = {
        1: {"h1": ["greve_total"], "h2": ["boicote"]},
        2: {"h1": ["boicote"], "h2": ["greve_total"]},
    }
    resultado = alpha_nominal(dados)
    assert resultado.alpha is not None
    assert resultado.alpha < 0


def test_alpha_nominal_unica_unidade_pareavel_nao_retorna_nan() -> None:
    # bug real encontrado na verificação manual (M7): com só 1 unidade pareável e
    # acordo unânime nela, a lib `krippendorff` divide 0/0 e retorna NaN — deve virar
    # None (dado insuficiente), nunca vazar um float NaN para a UI.
    dados = {
        1: {"h1": ["greve_total"], "h2": ["greve_total"]},
        2: {"h1": ["greve_total"]},
        3: {"h1": ["solidariedade_transfronteirica"]},
    }
    resultado = alpha_nominal(dados)
    assert resultado.alpha is None
    assert resultado.n_unidades_multiplas == 1


def test_alpha_nominal_sem_dados_suficientes_retorna_none() -> None:
    # só um codificador — não dá para medir confiabilidade entre codificadores
    dados = {1: {"h1": ["greve_total"]}, 2: {"h1": ["boicote"]}}
    resultado = alpha_nominal(dados)
    assert resultado.alpha is None
    assert resultado.n_unidades_multiplas == 0


def test_alpha_soft_match_acordo_perfeito_multilabel() -> None:
    dados = {
        1: {"h1": ["estrutural", "associativo"], "h2": ["estrutural", "associativo"]},
        2: {"h1": ["institucional"], "h2": ["institucional"]},
    }
    resultado = alpha_soft_match(dados)
    assert resultado.alpha == 1.0
    assert resultado.variante == "soft_match"


def test_alpha_soft_match_penaliza_sobreposicao_parcial() -> None:
    dados = {
        1: {"h1": ["estrutural", "associativo"], "h2": ["estrutural"]},
        2: {"h1": ["institucional"], "h2": ["societal"]},
    }
    resultado = alpha_soft_match(dados)
    assert resultado.alpha is not None
    assert 0.0 < resultado.alpha < 1.0


def test_alpha_soft_match_sem_unidades_multiplas_retorna_none() -> None:
    dados = {1: {"h1": ["estrutural"]}}
    resultado = alpha_soft_match(dados)
    assert resultado.alpha is None
    assert resultado.n_unidades_multiplas == 0


def test_ponto_de_entrada_roteia_por_camada() -> None:
    dados_a = {1: {"h1": ["greve_total"], "h2": ["greve_total"]}}
    dados_b = {1: {"h1": ["estrutural"], "h2": ["estrutural"]}}

    assert alpha(dados_a, camada="A").variante == "nominal"
    assert alpha(dados_b, camada="B").variante == "soft_match"
    assert alpha(dados_b, camada="C", variante="soft_match").variante == "soft_match"
