"""Testes de llm/client.py — o cliente OpenAI-compatível do `instructor` usa httpx por
baixo, então respx intercepta de ponta a ponta (verificado manualmente antes de escrever
estes testes). Nenhum teste toca a rede real nem gasta uma chave de verdade."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from synditracker.llm.client import LLMError, LLMTimeout, _cliente_cacheado, extract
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
    provider: str | None = None,
    cost: float | None = None,
) -> httpx.Response:
    corpo: dict[str, object] = {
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
    }
    if provider is not None:
        corpo["provider"] = provider
    if cost is not None:
        corpo["usage"]["cost"] = cost  # type: ignore[index]
    return httpx.Response(200, json=corpo)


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
            provider="DeepInfra",
            cost=0.0012,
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
    assert resultado.endpoint == "https://api.deepseek.com"
    assert resultado.provider_upstream == "DeepInfra"
    assert resultado.model_resposta == "deepseek-v4-flash"
    assert resultado.finish_reason == "tool_calls"
    assert resultado.tentativas == 1
    assert len(resultado.saida_hash) == 64
    assert resultado.custo_faturado_usd == pytest.approx(0.0012)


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


# ───────────────────── Limites de chamada (regressão do bug de 2026-08-25) ─────────────────────
#
# Sem `timeout_s`/`max_tokens` o pipeline travava sem erro e sem log: o cliente HTTP
# herdava os defaults da SDK da OpenAI (read timeout 600 s × max_retries 2 = 30 min por
# documento) e nada limitava a saída do modelo. Os testes abaixo prendem os dois limites.


def test_cliente_usa_timeout_do_tier_e_desliga_retry_da_sdk() -> None:
    """O retry tem que ficar SÓ no `instructor` (aderência a schema). Com o retry da SDK
    também ligado, o pior caso vira `sdk × instructor × timeout` em vez de
    `instructor × timeout` — e é o pior caso que a UI sente."""
    _cliente_cacheado.cache_clear()
    cliente = _cliente_cacheado("openrouter", "modelo-x", "TOOLS", 42.0, "chave-de-teste")

    assert cliente.client.timeout == 42.0
    assert cliente.client.max_retries == 0
    assert str(cliente.client.base_url).startswith("https://openrouter.ai/api/v1")


def test_cliente_e_reaproveitado_entre_chamadas_iguais() -> None:
    """Antes era um `openai.OpenAI` novo por documento — handshake TCP+TLS a cada item
    da cascata, jogando fora o pool de conexões."""
    _cliente_cacheado.cache_clear()
    a = _cliente_cacheado("openrouter", "modelo-x", "TOOLS", 90.0, "chave-de-teste")
    b = _cliente_cacheado("openrouter", "modelo-x", "TOOLS", 90.0, "chave-de-teste")
    c = _cliente_cacheado("openrouter", "modelo-x", "TOOLS", 30.0, "chave-de-teste")

    assert a is b
    assert a is not c  # timeout diferente = cliente diferente


def test_extract_envia_max_tokens_do_tier(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")

    rota = respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        return_value=_resposta_tool_call(
            "TriagemResultado",
            {"e_acao_sindical": True, "confianca": 0.9, "justificativa": "greve"},
        )
    )

    extract(
        TriagemResultado,
        {"texto": "Trabalhadores entraram em greve."},
        _tier_alvo(max_tokens=777),
        prompt_nome="triagem.jinja",
        prompts_dir=tmp_path,
        api_key="chave-de-teste",
        max_retries=1,
    )

    corpo = json.loads(rota.calls.last.request.content)
    assert corpo["max_tokens"] == 777


def test_extract_envia_roteamento_fixo_do_benchmark(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")
    rota = respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=_resposta_tool_call(
            "TriagemResultado",
            {"e_acao_sindical": True, "confianca": 0.9, "justificativa": "greve"},
        )
    )

    extract(
        TriagemResultado,
        {"texto": "Greve."},
        _tier_alvo(provider="openrouter", model="modelo-x"),
        prompt_nome="triagem.jinja",
        prompts_dir=tmp_path,
        api_key="chave-de-teste",
        request_options={
            "temperature": 0,
            "extra_body": {
                "provider": {
                    "only": ["deepinfra"],
                    "allow_fallbacks": False,
                    "require_parameters": True,
                }
            },
        },
    )

    corpo = json.loads(rota.calls.last.request.content)
    assert corpo["temperature"] == 0
    assert corpo["provider"]["only"] == ["deepinfra"]
    assert corpo["provider"]["allow_fallbacks"] is False


def test_extract_timeout_vira_llmtimeout_legivel(respx_mock: object, tmp_path: Path) -> None:
    template = tmp_path / "triagem.jinja"
    template.write_text("Texto: {{ texto }}", encoding="utf-8")

    respx_mock.post("https://api.deepseek.com/chat/completions").mock(
        side_effect=httpx.ReadTimeout("estourou")
    )

    with pytest.raises(LLMTimeout) as exc_info:
        extract(
            TriagemResultado,
            {"texto": "qualquer coisa"},
            _tier_alvo(timeout_s=5),
            prompt_nome="triagem.jinja",
            prompts_dir=tmp_path,
            api_key="chave-de-teste",
            max_retries=0,
        )

    # Subclasse de LLMError: quem já tratava LLMError (jobs/stages.py) segue tratando.
    assert isinstance(exc_info.value, LLMError)
    assert "5s" in str(exc_info.value)
