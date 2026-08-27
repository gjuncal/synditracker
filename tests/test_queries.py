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


# ═══════ Janela de termos genéricos (onda 2.2, MELHORIAS_DESCOBERTA.md) ═══════
#
# Antes: `termos[0]` e ponto. O português tem 16 termos no gazetteer e só "sindicato"
# virava consulta — os outros 15 só serviam de peneira, depois que o documento já tinha
# chegado por outro caminho.

_MUITOS_PT = {"pt": ["sindicato", "sindical", "central sindical", "negociação coletiva"]}


class TestJanelaDeTermos:
    def test_um_braco_por_termo_da_janela(self) -> None:
        consultas = gerar(_config_teste(), termos_genericos=_MUITOS_PT, termos_por_braco=3)
        boicote_pt = [c for c in consultas if c.categoria == "boicote" and c.idioma == "pt"]
        assert len(boicote_pt) == 3
        assert len({c.texto for c in boicote_pt}) == 3, "cada braço tem texto próprio"
        assert len({c.chave for c in boicote_pt}) == 3, "chaves distintas por termo"

    def test_janela_gira_por_rodada_e_cobre_a_lista_inteira(self) -> None:
        vistos: set[str] = set()
        for rodada in range(4):
            for c in gerar(
                _config_teste(), termos_genericos=_MUITOS_PT, rodada=rodada, termos_por_braco=2
            ):
                if c.categoria == "boicote" and c.idioma == "pt":
                    vistos.update(t for t in _MUITOS_PT["pt"] if f'"{t}"' in c.texto)
        nunca = set(_MUITOS_PT["pt"]) - vistos
        assert vistos == set(_MUITOS_PT["pt"]), f"termos nunca consultados: {nunca}"

    def test_lista_menor_que_a_janela_nao_repete(self) -> None:
        consultas = gerar(
            _config_teste(), termos_genericos={"pt": ["sindicato"]}, termos_por_braco=3
        )
        boicote_pt = [c for c in consultas if c.categoria == "boicote" and c.idioma == "pt"]
        assert len(boicote_pt) == 1

    def test_janela_de_um_reproduz_o_comportamento_antigo(self) -> None:
        """Prova de que a mudança é uma generalização, não uma troca: com janela 1, a
        saída é exatamente a de antes."""
        consultas = gerar(_config_teste(), termos_genericos=_MUITOS_PT, termos_por_braco=1)
        assert len(consultas) == 3  # boicote×(pt,en) + greve_total×pt
        boicote_pt = next(c for c in consultas if c.categoria == "boicote" and c.idioma == "pt")
        assert '"sindicato"' in boicote_pt.texto


def test_config_real_gera_mais_bracos_que_templates() -> None:
    """Aceite da onda 2.2 contra o arquivo de verdade: 33 braços era o teto anterior
    (um por template×idioma)."""
    settings = get_settings()
    from synditracker.filter.gazetteer import load_gazetteer_descoberta

    config = load_consultas(settings.consultas_path)
    gaz = load_gazetteer_descoberta(settings.gazetteer_descoberta_path)
    consultas = gerar(config, termos_genericos=gaz.termos_genericos)
    pares_template_idioma = sum(len(t.idiomas) for t in config.templates)
    assert len(consultas) > pares_template_idioma

    # A identidade de uma busca é (texto, idioma), não o texto: `gdelt.buscar`
    # acrescenta `sourcelang:` no envio, então o mesmo texto em pt e es são DUAS buscas.
    # Já texto repetido no MESMO idioma é braço desperdiçado.
    pares = [(c.texto, c.idioma) for c in consultas]
    assert len(set(pares)) == len(pares), "braço duplicado dentro do mesmo idioma"


def test_template_sem_termo_sindical_nao_multiplica_bracos() -> None:
    """`acordo_marco_global` não usa `{termo_sindical}` — a consulta é a lista de nomes
    do instrumento. Girar a janela de termos nele produziria N braços de texto idêntico."""
    settings = get_settings()
    from synditracker.filter.gazetteer import load_gazetteer_descoberta

    config = load_consultas(settings.consultas_path)
    gaz = load_gazetteer_descoberta(settings.gazetteer_descoberta_path)
    consultas = gerar(config, termos_genericos=gaz.termos_genericos, termos_por_braco=3)

    sem_termo = next(t for t in config.templates if "{termo_sindical}" not in t.padrao)
    bracos = [c for c in consultas if c.categoria == sem_termo.categoria]
    assert len(bracos) == len(sem_termo.idiomas), (
        f"{sem_termo.categoria}: {len(bracos)} braços para {len(sem_termo.idiomas)} idiomas"
    )
