"""Localização de span de evidência — extract/spans.py.

Contexto: até 2026-08-25 os offsets vinham do próprio LLM, que os inventava (valores
redondos demais para serem reais no banco: 0-100, 2300-2400) e pagava 7-10× mais tokens
de raciocínio para produzi-los. Agora o modelo só cita e o código localiza.
"""

from __future__ import annotations

from synditracker.extract.spans import localizar

TEXTO = (
    "Trabalhadores da Amazon em Coventry entraram em greve nesta segunda.\n"
    "O sindicato GMB afirmou que a adesão foi majoritária."
)


def test_casamento_exato_devolve_offsets_reais() -> None:
    inicio, fim = localizar(TEXTO, "entraram em greve")
    assert TEXTO[inicio:fim] == "entraram em greve"


def test_citacao_com_quebra_de_linha_normalizada_ainda_casa() -> None:
    """O modelo devolve a citação com a quebra de linha virada espaço — comum, e não
    deve custar a proveniência. Os offsets têm que ser os do texto ORIGINAL."""
    citacao = "greve nesta segunda. O sindicato GMB"
    posicao = localizar(TEXTO, citacao)
    assert posicao is not None
    inicio, fim = posicao
    assert TEXTO[inicio:fim] == "greve nesta segunda.\nO sindicato GMB"


def test_parafrase_nao_vira_span() -> None:
    """Trecho que não está no documento não é evidência verificável. Quem chama conta
    isso como métrica de qualidade em vez de gravar proveniência falsa."""
    assert localizar(TEXTO, "os trabalhadores ficaram insatisfeitos") is None


def test_espaco_em_volta_da_citacao_e_ignorado() -> None:
    posicao = localizar(TEXTO, "  Amazon em Coventry  ")
    assert posicao is not None
    inicio, fim = posicao
    assert TEXTO[inicio:fim] == "Amazon em Coventry"


def test_entradas_vazias_nao_quebram() -> None:
    assert localizar("", "greve") is None
    assert localizar(TEXTO, "") is None
    assert localizar(TEXTO, "   ") is None


def test_primeira_ocorrencia_quando_repetida() -> None:
    texto = "greve na Amazon. Depois, greve na Amazon de novo."
    inicio, fim = localizar(texto, "greve na Amazon")
    assert inicio == 0
    assert texto[inicio:fim] == "greve na Amazon"
