"""IMPLEMENTACAO_DESCOBERTA.md §5.2/§9 — classificar() chama llm/client.py::extract()
com o schema dinâmico do codebook; teste de regressão de cache: o prefixo do prompt
(a lista de categorias) é byte-idêntico entre chamadas com documentos diferentes."""

from __future__ import annotations

import json

import httpx

from synditracker.coding.codebook import load_codebook
from synditracker.llm.prompts import renderizar
from synditracker.llm.router import Precificacao, TierAlvo
from synditracker.settings import get_settings
from synditracker.sort.classifier import categorias_para_prompt, classificar


def _tier_alvo() -> TierAlvo:
    return TierAlvo.model_validate(
        {
            "provider": "deepseek",
            "model": "deepseek-v4-flash",
            "mode": "TOOLS",
            "preco_usd_por_milhao": Precificacao(
                input_cache_hit=0.0028, input_cache_miss=0.14, output=0.28
            ),
        }
    )


def _resposta(argumentos: dict[str, object]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "x", "object": "chat.completion", "created": 1, "model": "deepseek-v4-flash",
            "choices": [{
                "index": 0, "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{
                        "id": "call_1", "type": "function",
                        "function": {
                            "name": "AcaoClassificadaComCodebook",
                            "arguments": json.dumps(argumentos),
                        },
                    }],
                },
            }],
            "usage": {"prompt_tokens": 3000, "completion_tokens": 200, "total_tokens": 3200,
                       "prompt_tokens_details": {"cached_tokens": 2800}},
        },
    )


_ARGUMENTOS = {
    "e_acao_sindical": True,
    "confianca": 0.9,
    "repertorio": "greve_total",
    "repertorio_confianca": 0.85,
    "alvo": {"tipo": "empresa", "nome": "Fabrica Exemplo"},
    "atores": [],
    "paises": ["BR"],
    "e_transnacional_aparente": False,
    "spans_evidencia": [{"inicio": 0, "fim": 5, "texto": "greve"}],
}


def test_classificar_chama_llm_e_valida_schema(respx_mock: object) -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)

    respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        return_value=_resposta(_ARGUMENTOS)
    )

    resultado = classificar(
        codebook=codebook,
        idioma="pt",
        titulo="Greve na fabrica",
        texto="Trabalhadores entraram em greve geral hoje.",
        alvo=_tier_alvo(),
        prompt_nome="sorter.jinja",
        prompts_dir=settings.prompts_dir,
        api_key="chave-de-teste",
    )

    assert resultado.dado.e_acao_sindical is True
    assert resultado.dado.repertorio == "greve_total"
    assert resultado.tokens_cache_read == 2800


def test_prefixo_do_prompt_e_byte_identico_entre_documentos_diferentes() -> None:
    """Regressão de cache (IMPLEMENTACAO_DESCOBERTA.md §7.1): qualquer interpolação que
    vaze pro bloco estável destrói o cache-hit e multiplica o custo por 50, em
    silêncio. O prefixo (tudo antes de 'Idioma declarado') tem que ser idêntico."""
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    categorias = categorias_para_prompt(codebook)

    prompt_a = renderizar(
        settings.prompts_dir, "sorter.jinja",
        {
            "categorias": categorias,
            "regras_desambiguacao": codebook.regras_desambiguacao,
            "idioma": "pt", "titulo": "Título A", "texto": "Texto A",
        },
    )
    prompt_b = renderizar(
        settings.prompts_dir, "sorter.jinja",
        {
            "categorias": categorias,
            "regras_desambiguacao": codebook.regras_desambiguacao,
            "idioma": "en", "titulo": "Title B", "texto": "Text B " * 50,
        },
    )

    prefixo_a = prompt_a.split("Idioma declarado")[0]
    prefixo_b = prompt_b.split("Idioma declarado")[0]
    assert prefixo_a == prefixo_b


def test_categorias_preserva_ordem_do_codebook() -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    categorias = categorias_para_prompt(codebook)
    assert [c["id"] for c in categorias] == [item.id for item in codebook.camada_a]
    assert categorias[0]["exemplos_positivos"]
