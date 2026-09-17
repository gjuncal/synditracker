from __future__ import annotations

from pathlib import Path

import pytest

from synditracker.coding.codebook import contexto_camada_a_para_prompt, load_codebook
from synditracker.llm.prompts import PromptError, renderizar
from synditracker.settings import get_settings


def test_renderiza_tier1_triagem_real() -> None:
    settings = get_settings()
    saida = renderizar(
        settings.prompts_dir,
        "tier1_triagem.jinja",
        {"idioma": "pt", "titulo": "Greve na Amazon", "texto": "Trabalhadores pararam hoje."},
    )
    assert "Greve na Amazon" in saida
    assert "Trabalhadores pararam hoje." in saida
    assert "e_acao_sindical" in saida
    assert "LGPD" in saida  # instrução de não extrair indivíduos precisa estar presente


def test_renderiza_tier2_extracao_real() -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    saida = renderizar(
        settings.prompts_dir,
        "tier2_extracao.jinja",
        {
            **contexto_camada_a_para_prompt(codebook),
            "idioma": "en", "titulo": None,
            "texto": "Amazon workers went on strike.",
        },
    )
    assert "tipo_repertorio" in saida
    assert "(sem título)" in saida  # titulo None cai no fallback do template
    assert "Amazon workers went on strike." in saida
    assert "Não confundir com" in saida


def test_prefixo_estavel_vem_antes_do_texto_variavel() -> None:
    """IMPLEMENTATION_PLAN.md §4.4: instruções fixas primeiro, documento por último —
    é o que faz o cache de prefixo da DeepSeek funcionar."""
    settings = get_settings()
    texto_marcador = "MARCADOR-UNICO-DO-DOCUMENTO-DE-TESTE"
    contexto = {"idioma": "en", "titulo": None, "texto": texto_marcador}
    saida = renderizar(settings.prompts_dir, "tier1_triagem.jinja", contexto)
    pos_instrucoes = saida.find("e_acao_sindical")
    pos_documento = saida.find(texto_marcador)
    assert 0 <= pos_instrucoes < pos_documento


def test_template_inexistente_levanta_prompt_error() -> None:
    settings = get_settings()
    with pytest.raises(PromptError):
        renderizar(settings.prompts_dir, "nao-existe.jinja", {})


def test_variavel_faltando_levanta_prompt_error(tmp_path: Path) -> None:
    template = tmp_path / "quebrado.jinja"
    template.write_text("{{ variavel_que_nao_existe }}", encoding="utf-8")
    with pytest.raises(PromptError):
        renderizar(tmp_path, "quebrado.jinja", {})
