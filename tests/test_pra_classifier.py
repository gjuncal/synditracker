"""coding/pra_classifier.py — chama llm/client.py::extract() com os schemas dinâmicos
de Camada B/C; regressão de cache do prefixo (mesma disciplina de test_sort_classifier.py)."""

from __future__ import annotations

import json

import httpx

from synditracker.coding.codebook import load_codebook
from synditracker.coding.pra_classifier import (
    capacidades_para_prompt,
    classificar_camada_b,
    classificar_camada_c,
    recursos_para_prompt,
)
from synditracker.llm.prompts import renderizar
from synditracker.llm.router import Precificacao, TierAlvo
from synditracker.settings import get_settings


def _tier_alvo() -> TierAlvo:
    return TierAlvo.model_validate(
        {
            "provider": "deepseek", "model": "deepseek-v4-flash", "mode": "TOOLS",
            "preco_usd_por_milhao": Precificacao(
                input_cache_hit=0.0028, input_cache_miss=0.14, output=0.28
            ),
        }
    )


def _resposta(nome_schema: str, argumentos: dict[str, object]) -> httpx.Response:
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
                        "function": {"name": nome_schema, "arguments": json.dumps(argumentos)},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 3000, "completion_tokens": 150, "total_tokens": 3150,
                       "prompt_tokens_details": {"cached_tokens": 2800}},
        },
    )


def test_classificar_camada_b_chama_llm_e_valida(respx_mock: object) -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)

    respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        return_value=_resposta(
            "RecursoCamadaBProposto",  # nome real não importa pro parsing de instructor
            {
                "estado": "avaliado",
                "justificativa_estado": "o texto descreve o uso do recurso",
                "recursos": [{
                    "recurso": "estrutural", "modo": "mobiliza", "justificativa": "greve",
                    "span_evidencia": {"inicio": 0, "fim": 5, "texto": "greve"},
                }],
                "confianca": 0.9,
            },
        )
    )

    resultado = classificar_camada_b(
        codebook=codebook, repertorio="greve_total",
        atores=[{"nome": "Sindicato X", "nivel": "local"}], paises=["BR"],
        texto="Trabalhadores entraram em greve geral hoje.",
        alvo=_tier_alvo(), prompt_nome="camada_b.jinja", prompts_dir=settings.prompts_dir,
        api_key="chave-de-teste",
    )

    assert resultado.dado.recursos[0].recurso == "estrutural"  # type: ignore[attr-defined]
    assert resultado.tokens_cache_read == 2800


def test_classificar_camada_c_chama_llm_e_valida(respx_mock: object) -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)

    respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        return_value=_resposta(
            "CapacidadeCamadaCProposta",
            {
                "capacidades": [
                    {
                        "capacidade": c,
                        "estado": "presente" if c == "articulacao" else "nao_avaliavel",
                        "justificativa": "x",
                        "spans_evidencia": (
                            [{"documento_id": 7, "texto": "mesmo ator"}]
                            if c == "articulacao" else []
                        ),
                    }
                    for c in codebook.valores_camada_c()
                ],
                "confianca": 0.8,
            },
        )
    )

    resultado = classificar_camada_c(
        codebook=codebook, alvo_descricao="Empresa Exemplo", paises=["BR", "DE"],
        evidencia_coordenacao="2 eventos, mesmo ator em ambos.",
        evidencias=[{
            "evento_id": 3, "documento_id": 7, "fonte_slug": "teste",
            "titulo": "Ação coordenada", "texto": "mesmo ator",
        }],
        alvo=_tier_alvo(), prompt_nome="camada_c.jinja", prompts_dir=settings.prompts_dir,
        api_key="chave-de-teste",
    )

    presentes = [
        c.capacidade for c in resultado.dado.capacidades if c.estado == "presente"
    ]  # type: ignore[attr-defined]
    assert presentes == ["articulacao"]


def test_prefixo_camada_b_e_byte_identico_entre_eventos() -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    recursos = recursos_para_prompt(codebook)

    a = renderizar(
        settings.prompts_dir, "camada_b.jinja",
        {"recursos": recursos, "repertorio": "greve_total", "atores": [], "paises": ["BR"],
         "texto": "texto A"},
    )
    b = renderizar(
        settings.prompts_dir, "camada_b.jinja",
        {"recursos": recursos, "repertorio": "boicote", "atores": [{"nome": "X", "nivel": "local"}],
         "paises": ["DE", "FR"], "texto": "texto B " * 30},
    )
    assert a.split("---")[0] == b.split("---")[0]


def test_prefixo_camada_c_e_byte_identico_entre_campanhas() -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    capacidades = capacidades_para_prompt(codebook)

    a = renderizar(
        settings.prompts_dir, "camada_c.jinja",
        {"capacidades": capacidades, "alvo": "Empresa A", "paises": ["BR"],
         "evidencia_coordenacao": "x", "evidencias": []},
    )
    b = renderizar(
        settings.prompts_dir, "camada_c.jinja",
        {"capacidades": capacidades, "alvo": "Empresa B", "paises": ["DE", "FR", "IT"],
         "evidencia_coordenacao": "y" * 50,
         "evidencias": [{"evento_id": 1, "documento_id": 2, "fonte_slug": "x",
                          "titulo": None, "texto": "a"}]},
    )
    assert a.split("---")[0] == b.split("---")[0]
