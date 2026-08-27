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


# ═════════ Cobertura de idioma e categorização (onda 2.1, MELHORIAS_DESCOBERTA.md) ═════════

# Vazio desde 2026-08-27. `de: gewerkschaft` ficou aqui como exceção conhecida por uma
# rodada inteira: era categorização errada, mas removê-la sozinha zerava o recall do
# alemão, porque era a ÚNICA coisa fazendo o idioma passar — pelo motivo errado, com a
# mesma palavra satisfazendo os dois lados do `E`. Fechada em §6c, medindo antes: os
# verbos alemães foram ampliados e a composição passou a ser resolvida no código
# (`IDIOMAS_QUE_COMPOEM`), e só então a palavra saiu. 3/10 → 11/13 em frases reais.
_SOBREPOSICAO_CONHECIDA: set[tuple[str, str]] = set()


def _real() -> GazetteerDescobertaConfig:
    return load_gazetteer_descoberta(get_settings().config_dir / "gazetteer_descoberta.yaml")


def test_todo_idioma_com_termo_generico_tem_verbo_de_acao() -> None:
    """A regra é `(ator OU genérico) E verbo`. Idioma com termo genérico e nenhum verbo
    tem recall estruturalmente NULO — o `E` nunca fecha. Era o caso de ar/zh/hi/bn/id
    até 2026-08-26, com `rotacao_paises` listando IN, ID, BD e PH."""
    config = _real()
    sem_verbo = sorted(set(config.termos_genericos) - set(config.verbos_acao))
    assert sem_verbo == [], f"idiomas com termo genérico e sem verbo de ação: {sem_verbo}"


def test_termo_generico_e_verbo_nao_se_sobrepoem() -> None:
    """Genérico é substantivo de ATOR/TEMA; verbo é AÇÃO. Um termo nas duas listas faz
    UMA palavra satisfazer a conjunção inteira, e o `E` vira um `OU` disfarçado — foi o
    que acontecia com a palavra de greve em ar/zh/hi/bn/id."""
    config = _real()
    sobrepostos = {
        (idioma, termo)
        for idioma, genericos in config.termos_genericos.items()
        for termo in set(genericos) & set(config.verbos_acao.get(idioma, []))
    }
    assert sobrepostos <= _SOBREPOSICAO_CONHECIDA, (
        "termo em `termos_genericos` E `verbos_acao`: "
        f"{sorted(sobrepostos - _SOBREPOSICAO_CONHECIDA)}"
    )


@pytest.mark.parametrize(
    ("idioma", "texto"),
    [
        ("zh", "全国总工会宣布工人举行罢工抗议新的劳动法，要求提高工资"),
        ("hi", "श्रमिक संघ ने नए श्रम कानून के विरोध में हड़ताल की घोषणा की"),
        ("bn", "শ্রমিক ইউনিয়ন নতুন শ্রম আইনের প্রতিবাদে ধর্মঘটের ঘোষণা দিয়েছে"),
        ("id", "Serikat pekerja mengumumkan mogok kerja memprotes undang-undang baru"),
        ("ar", "أعلن الاتحاد العام لنقابات العمال إضرابا عاما احتجاجا على قانون العمل"),
        ("pt", "O sindicato dos trabalhadores anunciou greve geral contra a nova lei"),
        ("en", "The trade union called a strike at the distribution centre"),
    ],
)
def test_gazetteer_real_reconhece_acao_no_idioma(idioma: str, texto: str) -> None:
    """Aceite da onda 2.1: os cinco idiomas antes bloqueados passam, com evidência
    independente dos dois lados da conjunção."""
    resultado = CompiledGazetteer(_real(), modo="descoberta").passa(texto)
    assert resultado.passou, f"{idioma} não passou"
    lado_ator = set(resultado.termos_ator) | set(resultado.termos_generico)
    assert lado_ator - set(resultado.termos_verbo), (
        f"{idioma}: toda a evidência veio de termos que estão nas duas listas"
    )


@pytest.mark.parametrize(
    ("idioma", "texto"),
    [
        ("zh", "该公司公布第三季度财务业绩，利润大幅增长"),
        ("id", "Perusahaan mengumumkan hasil keuangan kuartal ketiga dengan laba meningkat"),
        ("pt", "A empresa divulgou os resultados financeiros do trimestre"),
    ],
)
def test_gazetteer_real_recusa_noticia_sem_acao(idioma: str, texto: str) -> None:
    assert not CompiledGazetteer(_real(), modo="descoberta").passa(texto).passou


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
