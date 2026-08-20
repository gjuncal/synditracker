"""Testes de llm/client.py — o cliente OpenAI-compatível do `instructor` usa httpx por
baixo, então respx intercepta de ponta a ponta (verificado manualmente antes de escrever
estes testes). Nenhum teste toca a rede real nem gasta uma chave de verdade."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from synditracker.llm.client import LLMError, extract
from synditracker.llm.router import Precificacao, TierAlvo
from synditracker.llm.schemas import TriagemResultado


def _tier_alvo(**overrides: object) -> TierAlvo:
    base = {
        "provider": "deepseek",
        "model": "deepseek-v4-flash",
        "mode": "TOOLS",
        "preco_usd_por_milhao": Precificacao(
            input_cache_hit=0.0028, input_cache_miss=0.14, output=0.28
        ),
    }
    base.update(overrides)
    return TierAlvo.model_validate(base)


def _resposta_tool_call(
    nome_schema: str,
    argumentos: dict[str, object],
    *,
    prompt_tokens: int = 50,
    completion_tokens: int = 20,
    cached_tokens: int = 0,
) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "x",
            "object": "chat.completion",
            "created": 1,
            "model": "deepseek-v4-flash",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {
                                    "name": nome_schema,
                                    "arguments": json.dumps(argumentos),
                                },
                            }
                        ],
                    },
                }
            ],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "prompt_tokens_details": {"cached_tokens": cached_tokens},
            },
        },
    )


def test_extract_sucesso(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")

    respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        return_value=_resposta_tool_call(
            "TriagemResultado",
            {"e_acao_sindical": True, "confianca": 0.9, "justificativa": "greve na Amazon"},
            prompt_tokens=120,
            completion_tokens=15,
            cached_tokens=100,
        )
    )

    resultado = extract(
        TriagemResultado,
        {"texto": "Trabalhadores da Amazon entraram em greve."},
        _tier_alvo(),
        prompt_nome="triagem.jinja",
        prompts_dir=tmp_path,
        api_key="chave-de-teste",
        max_retries=1,
    )

    assert resultado.dado.e_acao_sindical is True
    assert resultado.dado.confianca == pytest.approx(0.9)
    assert resultado.provider == "deepseek"
    assert resultado.model == "deepseek-v4-flash"
    assert resultado.tokens_in == 120
    assert resultado.tokens_out == 15
    assert resultado.tokens_cache_read == 100
    assert resultado.latencia_ms >= 0


def test_extract_sem_chave_nao_toca_rede(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")

    # Nenhuma rota mockada — se o código tentasse a rede, respx levantaria erro de rota.
    with pytest.raises(LLMError, match="chave de API ausente"):
        extract(
            TriagemResultado,
            {"texto": "qualquer coisa"},
            _tier_alvo(),
            prompt_nome="triagem.jinja",
            prompts_dir=tmp_path,
            api_key=None,
        )


def test_extract_mode_invalido_nao_toca_rede(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")

    with pytest.raises(LLMError, match="mode"):
        extract(
            TriagemResultado,
            {"texto": "qualquer coisa"},
            _tier_alvo(mode="MODE_INEXISTENTE"),
            prompt_nome="triagem.jinja",
            prompts_dir=tmp_path,
            api_key="chave-de-teste",
        )


def test_extract_erro_http_vira_llmerror(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")

    respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        return_value=httpx.Response(
            401,
            json={"error": {"message": "Authentication Fails", "type": "authentication_error"}},
        )
    )

    with pytest.raises(LLMError):
        extract(
            TriagemResultado,
            {"texto": "qualquer coisa"},
            _tier_alvo(),
            prompt_nome="triagem.jinja",
            prompts_dir=tmp_path,
            api_key="chave-invalida",
            max_retries=1,
        )
