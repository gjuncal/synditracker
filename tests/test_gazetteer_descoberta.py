"""IMPLEMENTACAO_DESCOBERTA.md §9 — gazetteer_descoberta.yaml real carrega, e a regra
`(ator OU genérico) E verbo` do modo descoberta, sem depender de nenhuma empresa."""

from __future__ import annotations

from pathlib import Path

import pytest

from synditracker.filter.gazetteer import (
    AtorSindical,
    GazetteerConfig,
    GazetteerDescobertaConfig,
    GazetteerError,
    TermoComAliases,
    load_gazetteer_descoberta,
)
from synditracker.filter.tier0 import CompiledGazetteer
from synditracker.settings import get_settings


def test_carrega_gazetteer_descoberta_real() -> None:
    settings = get_settings()
    caminho = settings.config_dir / "gazetteer_descoberta.yaml"
    config = load_gazetteer_descoberta(caminho)
    assert config.version == 1
    assert len(config.sindicatos_atores) >= 5
    assert "pt" in config.termos_genericos
    assert "en" in config.termos_genericos
    assert any(config.verbos_acao.values())


def test_arquivo_inexistente_levanta_gazetteer_error(tmp_path: Path) -> None:
    with pytest.raises(GazetteerError):
        load_gazetteer_descoberta(tmp_path / "nao-existe.yaml")


def test_sem_ator_nem_generico_e_rejeitado() -> None:
    with pytest.raises(Exception, match="ator ou termo genérico"):
        GazetteerDescobertaConfig(
            version=1,
            escopo="teste",
            sindicatos_atores=[],
            termos_genericos={"pt": []},
            verbos_acao={"pt": ["greve"]},
        )


def _config_descoberta() -> GazetteerDescobertaConfig:
    return GazetteerDescobertaConfig(
        version=1,
        escopo="teste",
        sindicatos_atores=[AtorSindical(termo="UNI Global Union", nivel="internacional")],
        termos_genericos={"pt": ["sindicato", "trabalhadores"], "en": ["union", "workers"]},
        verbos_acao={"pt": ["greve"], "en": ["strike"]},
    )


def test_descoberta_passa_via_termo_generico_sem_empresa_nem_ator() -> None:
    compilado = CompiledGazetteer(_config_descoberta(), modo="descoberta")
    resultado = compilado.passa(
        "Trabalhadores de uma fabrica desconhecida entraram em greve nesta semana."
    )
    assert resultado.passou
    assert "trabalhadores" in resultado.termos_generico
    assert resultado.termos_empresa == ()


def test_descoberta_passa_via_ator_sem_termo_generico() -> None:
    compilado = CompiledGazetteer(_config_descoberta(), modo="descoberta")
    resultado = compilado.passa("UNI Global Union apoiou a greve dos trabalhadores.")
    assert resultado.passou
    assert "UNI Global Union" in resultado.termos_ator


def test_descoberta_nao_passa_so_verbo() -> None:
    compilado = CompiledGazetteer(_config_descoberta(), modo="descoberta")
    resultado = compilado.passa("Houve uma greve de trens por problema tecnico na rede.")
    assert not resultado.passou


def test_descoberta_nao_passa_generico_sem_verbo() -> None:
    compilado = CompiledGazetteer(_config_descoberta(), modo="descoberta")
    resultado = compilado.passa("O sindicato divulgou seu balanco financeiro anual do trimestre.")
    assert not resultado.passou


def test_modo_alvo_e_o_default_e_nao_muda_comportamento() -> None:
    """Prova de não-regressão: o construtor sem `modo=` continua sendo o Tier 0 de
    sempre — nenhuma calibração do M3 se move."""
    gazetteer = GazetteerConfig(
        version=1,
        escopo="teste",
        empresas=[TermoComAliases(termo="Amazon")],
        sindicatos_atores=[AtorSindical(termo="Make Amazon Pay", nivel="internacional")],
        verbos_acao={"pt": ["greve"]},
    )
    padrao = CompiledGazetteer(gazetteer)
    explicito = CompiledGazetteer(gazetteer, modo="alvo")
    texto = "Trabalhadores da Amazon entraram em greve."
    assert padrao.passa(texto) == explicito.passa(texto)
