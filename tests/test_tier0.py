from __future__ import annotations

from synditracker.filter.gazetteer import AtorSindical, GazetteerConfig, TermoComAliases
from synditracker.filter.tier0 import CompiledGazetteer, normalizar


def _gazetteer_de_teste() -> GazetteerConfig:
    return GazetteerConfig(
        version=1,
        escopo="teste",
        empresas=[TermoComAliases(termo="Amazon", aliases=["Amazon.com"])],
        sindicatos_atores=[AtorSindical(termo="Make Amazon Pay", nivel="internacional")],
        verbos_acao={
            "pt": ["greve", "paralisação"],
            "en": ["strike", "boycott"],
        },
    )


def test_passa_quando_casa_empresa_e_verbo() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("Trabalhadores da Amazon entraram em greve hoje.")
    assert resultado.passou
    assert "Amazon" in resultado.termos_empresa
    assert "greve" in resultado.termos_verbo


def test_nao_passa_so_empresa_sem_verbo() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("A Amazon anunciou resultados financeiros do trimestre.")
    assert not resultado.passou
    assert "Amazon" in resultado.termos_empresa
    assert resultado.termos_verbo == ()


def test_nao_passa_so_verbo_sem_empresa_ou_ator() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("Trabalhadores entraram em greve por melhores salários.")
    assert not resultado.passou
    assert resultado.termos_empresa == ()
    assert resultado.termos_ator == ()


def test_passa_via_ator_sindical_mesmo_sem_nome_da_empresa() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("A coalizão Make Amazon Pay convocou um boycott mundial.")
    assert resultado.passou
    assert "Make Amazon Pay" in resultado.termos_ator
    assert "boycott" in resultado.termos_verbo


def test_insensivel_a_acento() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    # gazetteer tem "paralisação" (com acento); texto usa "paralisacao" (sem acento)
    resultado = compilado.passa("Amazon: paralisacao no centro de distribuicao.")
    assert resultado.passou
    assert "paralisação" in resultado.termos_verbo


def test_insensivel_a_maiusculas() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("AMAZON WORKERS ON STRIKE TODAY")
    assert resultado.passou


def test_titulo_tambem_e_considerado() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa(texto="Sem sinal nenhum aqui.", titulo="Amazon strike spreads")
    assert resultado.passou


def test_word_boundary_evita_falso_positivo_em_substring() -> None:
    gazetteer = GazetteerConfig(
        version=1,
        escopo="teste",
        empresas=[TermoComAliases(termo="Ring")],
        sindicatos_atores=[],
        verbos_acao={"en": ["strike"]},
    )
    compilado = CompiledGazetteer(gazetteer)
    # "Ring" não deveria casar dentro de "bring" ou "during"
    resultado = compilado.passa("Workers bring their demands during the strike.")
    assert resultado.termos_empresa == ()
    assert not resultado.passou


def test_texto_e_titulo_none_nao_quebra() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa(None, None)
    assert not resultado.passou


def test_normalizar_remove_acentos_e_baixa_caixa() -> None:
    assert normalizar("Paralisação") == "paralisacao"
    assert normalizar("GRÈVE") == "greve"
