"""IMPLEMENTACAO_DESCOBERTA.md §6.6/§9 — consultas.yaml real carrega, e todo template
com {termo_sindical} é preenchido com termo GENÉRICO, nunca nome nu de empresa (defesa
contra a armadilha "Amazon" -> Amazonas, medida ao vivo nesta sessão)."""

from __future__ import annotations

from pathlib import Path

import pytest

from synditracker.discover.queries import (
    ConsultasConfig,
    ConsultasError,
    TemplateConsulta,
    gerar,
    load_consultas,
)
from synditracker.settings import get_settings


def test_carrega_consultas_yaml_real() -> None:
    settings = get_settings()
    config = load_consultas(settings.consultas_path)
    assert config.version == 1
    assert config.provedor_padrao == "gdelt"
    categorias = {t.categoria for t in config.templates}
    # as seis categorias vazias do gold (PRECOLETA.md §3.1) — prioridade alta
    for categoria in (
        "queixa_ocde_pcn", "queixa_oit", "acao_lei_diligencia_devida",
        "acordo_marco_global", "boicote", "greve_parcial",
    ):
        assert categoria in categorias


def test_arquivo_inexistente_levanta_consultas_error(tmp_path: Path) -> None:
    with pytest.raises(ConsultasError):
        load_consultas(tmp_path / "nao-existe.yaml")


def _config_teste() -> ConsultasConfig:
    return ConsultasConfig(
        version=1,
        provedor_padrao="gdelt",
        rotacao_paises=["BR", "DE"],
        templates=[
            TemplateConsulta(
                categoria="boicote", prioridade="alta", idiomas=["pt", "en"],
                padrao='repeat2:"{termo_sindical}" boicote sourcecountry:{pais}',
            ),
            TemplateConsulta(
                categoria="greve_total", prioridade="media", idiomas=["pt"],
                padrao='(theme:STRIKE) repeat2:"{termo_sindical}"',
            ),
        ],
    )


def test_gerar_produz_um_por_template_idioma() -> None:
    consultas = gerar(_config_teste(), termos_genericos={"pt": ["sindicato"], "en": ["union"]})
    assert len(consultas) == 3  # boicote×(pt,en) + greve_total×pt


def test_gerar_usa_termo_generico_nunca_nome_de_empresa() -> None:
    consultas = gerar(_config_teste(), termos_genericos={"pt": ["sindicato"], "en": ["union"]})
    boicote_pt = next(c for c in consultas if c.categoria == "boicote" and c.idioma == "pt")
    assert "sindicato" in boicote_pt.texto
    assert "Amazon" not in boicote_pt.texto


def test_gerar_ordena_por_prioridade() -> None:
    consultas = gerar(_config_teste(), termos_genericos={"pt": ["sindicato"], "en": ["union"]})
    prioridades = [c.prioridade for c in consultas]
    assert prioridades.index("alta") < prioridades.index("media")


def test_gerar_faz_rotacao_de_pais_por_rodada() -> None:
    r0 = gerar(_config_teste(), termos_genericos={"pt": ["sindicato"]}, rodada=0)
    r1 = gerar(_config_teste(), termos_genericos={"pt": ["sindicato"]}, rodada=1)
    boicote_r0 = next(c for c in r0 if c.categoria == "boicote" and c.idioma == "pt")
    boicote_r1 = next(c for c in r1 if c.categoria == "boicote" and c.idioma == "pt")
    assert "BR" in boicote_r0.texto
    assert "DE" in boicote_r1.texto


def test_gerar_sem_termo_no_idioma_cai_para_ingles() -> None:
    consultas = gerar(_config_teste(), termos_genericos={"en": ["union"]})
    boicote_pt = next(c for c in consultas if c.categoria == "boicote" and c.idioma == "pt")
    assert "union" in boicote_pt.texto
