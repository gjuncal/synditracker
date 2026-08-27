"""Avaliação do Tier 2 contra o gold — `synditracker eval --stage tier2`.

Mede o que o CLAUDE.md lista como "riscos reais do modelo barato" e manda **medir contra
o gold standard da Fase 0, não presumir**: aderência a schema JSON e acerto de categoria.

Duas decisões de comparação que os testes prendem, porque as duas medem coisa diferente
se forem afrouxadas ou apertadas:

- **data**: comparada DEPOIS de `normalizar_data_iso`. O LLM devolve texto livre e
  "2025-07" já chegou como precisão parcial; comparar cru marcaria como erro o que o
  pipeline de produção aceita;
- **empresa**: contenção, não igualdade. O gold diz "Amazon" e o modelo pode dizer
  "Amazon.com" — exigir string idêntica mediria formatação, e resolução de entidade é
  responsabilidade de `resolve/entities.py`, não do Tier 2.

E o principal: **erro de chamada não derruba a avaliação**. Isso foi medido em
2026-08-27 — uma execução de 30 eventos morreu no meio com `'NoneType' object is not
iterable`, vinda de um provedor upstream do OpenRouter que devolveu resposta sem
`tool_calls`, e levou junto os 29 já processados.
"""

from __future__ import annotations

import pytest

from synditracker.eval.harness import GoldEvento, avaliar_tier1, avaliar_tier2
from synditracker.llm.schemas import AtorExtraido, ExtracaoEvento


def _extracao(**campos: object) -> ExtracaoEvento:
    base: dict[str, object] = {
        "tipo_repertorio": "greve_total",
        "data_evento": "2024-11-29",
        "paises": ["DE"],
        "empresas_alvo": ["Amazon"],
        "organizacoes_atores": [AtorExtraido(nome="ver.di", nivel="nacional")],
        "resumo": "r",
        "spans_evidencia": [],
        "confianca": 0.9,
    }
    base.update(campos)
    return ExtracaoEvento.model_validate(base)


def _gold(id_: str, **campos: object) -> GoldEvento:
    return GoldEvento(
        id=id_,
        documento_texto="t",
        fonte_url="https://exemplo.org/1",
        fonte_publisher="Exemplo",
        tier2_esperado=_extracao(**campos),
    )


class TestAderenciaASchema:
    def test_tudo_extraido_da_cem_por_cento(self) -> None:
        gold = [_gold("a"), _gold("b")]
        r = avaliar_tier2(gold, lambda e: _extracao())
        assert r.aderencia_schema == 1.0
        assert r.erros == ()

    def test_chamada_que_falha_nao_derruba_as_outras(self) -> None:
        """O modo de falha real: um documento mata a execução e leva junto o trabalho
        já feito."""
        gold = [_gold("a"), _gold("ruim"), _gold("c")]

        def _extrair(e: GoldEvento) -> ExtracaoEvento:
            if e.id == "ruim":
                raise RuntimeError("'NoneType' object is not iterable")
            return _extracao()

        r = avaliar_tier2(gold, _extrair)
        assert r.extraidos == 2
        assert [i for i, _ in r.erros] == ["ruim"]
        assert r.aderencia_schema == pytest.approx(2 / 3)

    def test_erro_nao_conta_como_discordancia_de_campo(self) -> None:
        """Erro e discordância são diagnósticos diferentes. Somá-los esconderia qual dos
        dois está acontecendo."""
        gold = [_gold("a"), _gold("ruim")]

        def _extrair(e: GoldEvento) -> ExtracaoEvento:
            if e.id == "ruim":
                raise RuntimeError("caiu")
            return _extracao()

        r = avaliar_tier2(gold, _extrair)
        repertorio = next(c for c in r.campos if c.campo == "tipo_repertorio")
        assert repertorio.comparaveis == 1  # só o que completou entra no denominador
        assert repertorio.taxa == 1.0


class TestComparacaoPorCampo:
    def test_categoria_errada_entra_na_confusao(self) -> None:
        gold = [_gold("a", tipo_repertorio="coalizao_com_ong")]
        r = avaliar_tier2(gold, lambda e: _extracao(tipo_repertorio="campanha_denuncia"))
        assert r.confusao_repertorio == (("coalizao_com_ong", "campanha_denuncia", 1),)
        assert next(c for c in r.campos if c.campo == "tipo_repertorio").taxa == 0.0

    def test_data_e_comparada_depois_de_normalizar(self) -> None:
        """"2024-11-29T00:00:00" e "2024-11-29" são a mesma data para o pipeline."""
        gold = [_gold("a", data_evento="2024-11-29")]
        r = avaliar_tier2(gold, lambda e: _extracao(data_evento="2024-11-29T00:00:00"))
        assert next(c for c in r.campos if c.campo == "data_evento").taxa == 1.0

    def test_data_diferente_conta_como_erro(self) -> None:
        gold = [_gold("a", data_evento="2024-11-29")]
        r = avaliar_tier2(gold, lambda e: _extracao(data_evento="2024-11-30"))
        assert next(c for c in r.campos if c.campo == "data_evento").taxa == 0.0

    def test_gold_sem_data_nao_entra_no_denominador(self) -> None:
        """Campo que o gold não afirma não é acerto nem erro — é ausência de dado, e
        contá-lo inventaria uma taxa."""
        gold = [_gold("a", data_evento=None)]
        r = avaliar_tier2(gold, lambda e: _extracao(data_evento="2024-01-01"))
        assert all(c.campo != "data_evento" for c in r.campos)

    def test_empresa_casa_por_contencao(self) -> None:
        gold = [_gold("a", empresas_alvo=["Amazon"])]
        r = avaliar_tier2(gold, lambda e: _extracao(empresas_alvo=["Amazon.com Inc"]))
        assert next(c for c in r.campos if c.campo == "empresas_alvo").taxa == 1.0

    def test_empresa_completamente_outra_nao_casa(self) -> None:
        gold = [_gold("a", empresas_alvo=["Amazon"])]
        r = avaliar_tier2(gold, lambda e: _extracao(empresas_alvo=["Mercado Livre"]))
        assert next(c for c in r.campos if c.campo == "empresas_alvo").taxa == 0.0

    def test_paises_comparados_como_conjunto_e_sem_caixa(self) -> None:
        gold = [_gold("a", paises=["DE", "FR"])]
        r = avaliar_tier2(gold, lambda e: _extracao(paises=["fr", "de"]))
        assert next(c for c in r.campos if c.campo == "paises").taxa == 1.0

    def test_pais_faltando_conta_como_erro(self) -> None:
        gold = [_gold("a", paises=["DE", "FR"])]
        r = avaliar_tier2(gold, lambda e: _extracao(paises=["DE"]))
        assert next(c for c in r.campos if c.campo == "paises").taxa == 0.0


class TestTier1Robusto:
    def test_erro_de_chamada_nao_derruba_e_fica_separado_da_discordancia(self) -> None:
        gold = [
            GoldEvento(id=x, documento_texto="t", fonte_url="https://e.org", fonte_publisher="E")
            for x in ("ok", "discorda", "erro")
        ]

        def _classificar(e: GoldEvento) -> bool:
            if e.id == "erro":
                raise RuntimeError("upstream sem tool_calls")
            return e.id == "ok"

        r = avaliar_tier1(gold, _classificar)
        assert r.corretos == 1
        assert r.discordancias == ("discorda",)
        assert [i for i, _ in r.erros] == ["erro"]

    def test_falhas_continua_valendo_como_nome_antigo(self) -> None:
        gold = [
            GoldEvento(id="x", documento_texto="t", fonte_url="https://e.org", fonte_publisher="E")
        ]
        r = avaliar_tier1(gold, lambda e: False)
        assert r.falhas == r.discordancias == ("x",)

    def test_concorrencia_preserva_a_ordem_do_relatorio(self) -> None:
        """A ordem dos ids no relatório é a ordem do gold, não a de conclusão — senão
        duas execuções da mesma avaliação listariam as discordâncias em ordens
        diferentes e pareceriam resultados distintos."""
        gold = [
            GoldEvento(id=x, documento_texto="t", fonte_url="https://e.org", fonte_publisher="E")
            for x in ("a", "b", "c", "d")
        ]
        r = avaliar_tier1(gold, lambda e: False, concorrencia=4)
        assert r.discordancias == ("a", "b", "c", "d")
