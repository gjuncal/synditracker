"""IMPLEMENTACAO_DESCOBERTA.md §5.7/§9 — ordem de precedência do roteamento: novidade
ganha de tudo."""

from __future__ import annotations

from synditracker.sort.router import rotear


def test_outro_vira_novidade_mesmo_com_confianca_alta_em_vertical_de_foco() -> None:
    rota = rotear(
        e_acao_sindical=True,
        repertorio="outro", confianca_calibrada=0.95, e_vertical_foco=True,
        entidade_nova=False, orcamento_revisao_restante=10,
    )
    assert rota.destino == "novidade"


def test_entidade_nova_vira_novidade() -> None:
    rota = rotear(
        e_acao_sindical=True,
        repertorio="greve_total", confianca_calibrada=0.95, e_vertical_foco=True,
        entidade_nova=True, orcamento_revisao_restante=10,
    )
    assert rota.destino == "novidade"


def test_vertical_de_foco_confianca_alta_vai_para_humano() -> None:
    rota = rotear(
        e_acao_sindical=True,
        repertorio="greve_total", confianca_calibrada=0.80, e_vertical_foco=True,
        entidade_nova=False, orcamento_revisao_restante=10,
    )
    assert rota.destino == "humano"


def test_confianca_baixa_com_orcamento_vai_para_humano() -> None:
    rota = rotear(
        e_acao_sindical=True,
        repertorio="greve_total", confianca_calibrada=0.30, e_vertical_foco=False,
        entidade_nova=False, orcamento_revisao_restante=5,
    )
    assert rota.destino == "humano"


def test_confianca_baixa_sem_orcamento_vira_incerto() -> None:
    rota = rotear(
        e_acao_sindical=True,
        repertorio="greve_total", confianca_calibrada=0.30, e_vertical_foco=False,
        entidade_nova=False, orcamento_revisao_restante=0,
    )
    assert rota.destino == "incerto"


def test_fora_da_vertical_confianca_media_vira_proposto() -> None:
    rota = rotear(
        e_acao_sindical=True,
        repertorio="greve_total", confianca_calibrada=0.60, e_vertical_foco=False,
        entidade_nova=False, orcamento_revisao_restante=10,
    )
    assert rota.destino == "proposto"


def test_vertical_de_foco_confianca_media_tambem_vira_proposto() -> None:
    """Confiança média (entre 0.50 e 0.70) em vertical de foco não passa no limiar de
    humano — cai em proposto, e um humano só vê se sobrar orçamento em outra rodada."""
    rota = rotear(
        e_acao_sindical=True,
        repertorio="greve_total", confianca_calibrada=0.65, e_vertical_foco=True,
        entidade_nova=False, orcamento_revisao_restante=10,
    )
    assert rota.destino == "proposto"
