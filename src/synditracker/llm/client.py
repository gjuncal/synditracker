"""Porta única de saída para qualquer LLM. IMPLEMENTATION_PLAN.md §5.

`extract()` não toca o banco — grava a auditoria (`llm/audit.py`) é responsabilidade de
quem chama, que é quem sabe o `run_id`/`documento_id`. Mesma separação usada em
`ingest/fetch.py` (rede) vs. `ingest/tier1_rss.py` (orquestração + banco).

TODA chamada é limitada em tempo de conexão parada (`timeout_s`) e em tamanho de
geração (`max_tokens`) — ver `_construir_cliente` e a nota em `config/sindical/tiers.yaml`,
que explica por que os dois são necessários e o que cada um pega. Sem esses limites o
pipeline inteiro travava sem erro e sem log (bug de 2026-08-25: um documento sozinho
segurava a UI por até 30 min).
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import instructor
import openai
from instructor.core import IncompleteOutputException
from pydantic import BaseModel

from synditracker.llm.privacy import opcoes_privacidade, redigir_contexto, validar_provedor
from synditracker.llm.prompts import renderizar
from synditracker.llm.router import TierAlvo


class LLMError(Exception):
    pass


class LLMTimeout(LLMError):
    """Estourou `timeout_s` do tier. Subclasse de LLMError de propósito: quem já
    tratava LLMError (todos os estágios em jobs/stages.py) continua tratando esta sem
    mudança, e quem quiser distinguir "demorou" de "quebrou" agora consegue."""


class LLMSaidaIncompleta(LLMError):
    """O modelo bateu em `max_tokens` antes de fechar a resposta, em TODAS as
    tentativas. Também subclasse de LLMError, pela mesma razão."""


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    dado: T
    provider: str
    model: str
    tokens_in: int | None
    tokens_cache_read: int | None
    tokens_out: int | None
    latencia_ms: int
    endpoint: str
    provider_upstream: str | None
    model_resposta: str | None
    finish_reason: str | None
    tentativas: int
    saida_hash: str
    custo_faturado_usd: float | None


# Providers com API compatível com a da OpenAI: para estes o cliente HTTP é construído
# aqui, e não por `instructor.from_provider`, porque `from_provider` instancia o
# `openai.OpenAI` internamente com os defaults da SDK — `timeout=600s` e `max_retries=2`,
# ou seja, 30 MINUTOS de espera por documento antes de levantar qualquer erro. Como
# `instructor` captura `client.chat.completions.create` no construtor
# (`Instructor.create_fn`), trocar o cliente depois não adianta: tem que ser na criação.
_BASE_URL_OPENAI_COMPAT: dict[str, str | None] = {
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com",
    "openai": None,  # default da própria SDK
}


def _resolver_mode(nome: str) -> instructor.Mode:
    try:
        return instructor.Mode[nome]
    except KeyError as exc:
        validos = ", ".join(m.name for m in instructor.Mode)
        raise LLMError(f"mode '{nome}' não existe em instructor.Mode. Válidos: {validos}") from exc


@lru_cache(maxsize=8)
def _cliente_cacheado(
    provider: str, model: str, mode_nome: str, timeout_s: float, api_key: str
) -> instructor.Instructor:
    """Um cliente por (provider, model, mode, timeout) — antes era um `openai.OpenAI`
    novo POR DOCUMENTO, o que jogava fora o pool de conexões e pagava handshake
    TCP+TLS a cada chamada da cascata."""
    mode = _resolver_mode(mode_nome)

    if provider in _BASE_URL_OPENAI_COMPAT:
        # `max_retries=0`: quem faz retry é o `instructor` (`max_retries` do tier, para
        # falha de aderência ao schema). Deixar os dois camadas de retry ligadas
        # multiplica o pior caso — 3 tentativas da SDK × 3 do instructor × timeout.
        bruto = openai.OpenAI(
            api_key=api_key,
            base_url=_BASE_URL_OPENAI_COMPAT[provider],
            timeout=timeout_s,
            max_retries=0,
        )
        fabrica = instructor.from_openrouter if provider == "openrouter" else instructor.from_openai
        return fabrica(bruto, mode=mode)

    # Provider sem caminho compatível conhecido: cai no genérico. O `timeout` ainda é
    # aplicado por requisição em `extract()`, só não dá para desligar o retry da SDK.
    return instructor.from_provider(f"{provider}/{model}", api_key=api_key, mode=mode)


def _construir_cliente(alvo: TierAlvo, api_key: str | None) -> instructor.Instructor:
    try:
        validar_provedor(alvo)
    except ValueError as exc:
        raise LLMError(str(exc)) from exc
    if not api_key:
        raise LLMError(
            f"chave de API ausente para o provider '{alvo.provider}'. Defina "
            f"SYNDITRACKER_{alvo.provider.upper()}_API_KEY (ver .env.example) antes de "
            "rodar este estágio."
        )
    try:
        return _cliente_cacheado(alvo.provider, alvo.model, alvo.mode, alvo.timeout_s, api_key)
    except LLMError:
        raise
    except Exception as exc:  # noqa: BLE001 — qualquer erro de config vira LLMError legível
        raise LLMError(f"falha ao inicializar cliente {alvo.provider}/{alvo.model}: {exc}") from exc


def _e_timeout(exc: BaseException) -> bool:
    """`instructor` embrulha a exceção da SDK numa `InstructorRetryException`, então
    olhar só o tipo do topo não basta — percorre a cadeia de `__cause__`."""
    vista: set[int] = set()
    atual: BaseException | None = exc
    while atual is not None and id(atual) not in vista:
        vista.add(id(atual))
        if isinstance(atual, openai.APITimeoutError):
            return True
        atual = atual.__cause__ or atual.__context__
    return "timed out" in str(exc).lower()


def _e_saida_incompleta(exc: BaseException) -> bool:
    """Mesma travessia de `__cause__` de `_e_timeout` — `instructor` pode embrulhar."""
    vista: set[int] = set()
    atual: BaseException | None = exc
    while atual is not None and id(atual) not in vista:
        vista.add(id(atual))
        if isinstance(atual, IncompleteOutputException):
            return True
        atual = atual.__cause__ or atual.__context__
    return "max_tokens" in str(exc).lower()


def _atributo_extra(objeto: object, nome: str) -> object | None:
    valor = getattr(objeto, nome, None)
    if valor is not None:
        return cast(object, valor)
    extras = getattr(objeto, "model_extra", None)
    return cast(object | None, extras.get(nome)) if isinstance(extras, dict) else None


def _hash_resposta(resposta: object) -> str:
    serializar = getattr(resposta, "model_dump", None)
    if callable(serializar):
        bruto = json.dumps(
            serializar(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
    else:
        bruto = repr(resposta)
    return hashlib.sha256(bruto.encode("utf-8")).hexdigest()


def _custo_resposta(valor: object | None) -> float | None:
    if not isinstance(valor, int | float | str):
        return None
    try:
        return float(valor)
    except ValueError:
        return None


def _combinar_opcoes_privacidade(alvo: TierAlvo, opcoes_usuario: dict[str, Any]) -> dict[str, Any]:
    """Acrescenta ZDR sem apagar a seleção explícita de upstream do benchmark."""
    opcoes = dict(opcoes_usuario)
    politica = opcoes_privacidade(alvo)
    extra_politica = politica.get("extra_body")
    if not isinstance(extra_politica, dict):
        return opcoes
    extra_usuario = opcoes.get("extra_body", {})
    extra = dict(extra_usuario) if isinstance(extra_usuario, dict) else {}
    provider_usuario = extra.get("provider", {})
    provider = dict(provider_usuario) if isinstance(provider_usuario, dict) else {}
    provider.update(extra_politica["provider"])
    extra["provider"] = provider
    opcoes["extra_body"] = extra
    return opcoes


def extract[T: BaseModel](
    schema: type[T],
    contexto: dict[str, object],
    alvo: TierAlvo,
    *,
    prompt_nome: str,
    prompts_dir: Path,
    api_key: str | None,
    max_retries: int = 2,
    request_options: dict[str, object] | None = None,
) -> LLMResult[T]:
    """Renderiza o prompt, chama o provider configurado, valida contra `schema`.

    Levanta `LLMError`/`PromptError` em qualquer falha — nunca retorna um resultado
    parcial ou silenciosamente inválido. Quem chama decide se registra a falha em
    `llm_call` (json_valido=False) e segue, ou propaga.

    Sobre o tempo: `alvo.timeout_s` é read timeout — pega a conexão PARADA, não a
    resposta longa (ele reinicia a cada pedaço recebido). Quem limita o tempo de uma
    resposta que flui é `alvo.max_tokens`, via o tamanho da geração. O número de
    tentativas é o do laço abaixo, uma por vez: a SDK não retenta (`max_retries=0` no
    cliente HTTP) e o `instructor` também não (`max_retries=0` na chamada), então o
    total é a SOMA das tentativas, nunca o produto.
    """
    # Prompts e respostas brutos não são persistidos: a auditoria guarda somente
    # versões, hashes, custos e métricas. Contatos no conteúdo também saem antes da rede.
    prompt = renderizar(prompts_dir, prompt_nome, redigir_contexto(contexto))
    cliente = _construir_cliente(alvo, api_key)

    # O retry é NOSSO, não do `instructor` (por isso `max_retries=0` na chamada abaixo).
    # Dois motivos. (1) `instructor` re-levanta `IncompleteOutputException` sem retentar
    # — decisão correta para modelo determinístico, errada para um modelo de raciocínio:
    # o V4 Flash às vezes entra num raciocínio longo e estoura `max_tokens`, e às vezes
    # resolve o MESMO documento em ~2.400 tokens. Medido em 2026-08-25: a mesma chamada
    # falhou e passou com parâmetros idênticos. Reamostrar resolve; desistir joga o
    # documento fora à toa. (2) Com o retry dos dois lados ligado, o pior caso vira o
    # PRODUTO das tentativas (nosso × instructor × timeout) — impossível de prometer à
    # UI. Aqui o pior caso é exatamente `(1 + max_retries) × timeout_s`.
    tentativas = 1 + max(max_retries, 0)
    inicio = time.monotonic()
    orcamento_s = tentativas * alvo.timeout_s
    dado = resposta = None
    tentativa_usada = 0

    for tentativa in range(1, tentativas + 1):
        try:
            opcoes_usuario: dict[str, Any] = dict(request_options or {})
            proibidas = {
                "model",
                "messages",
                "response_model",
                "max_retries",
                "timeout",
                "max_tokens",
                "provider",
            }
            conflito = proibidas & opcoes_usuario.keys()
            if conflito:
                raise LLMError(
                    "request_options não pode sobrescrever: " + ", ".join(sorted(conflito))
                )
            opcoes = _combinar_opcoes_privacidade(alvo, opcoes_usuario)
            dado, resposta = cliente.create_with_completion(
                model=alvo.model,
                messages=[{"role": "user", "content": prompt}],
                response_model=schema,
                max_retries=0,
                timeout=alvo.timeout_s,
                max_tokens=alvo.max_tokens,
                **opcoes,
            )
            tentativa_usada = tentativa
            break
        except LLMError:
            raise
        except Exception as exc:
            if _e_timeout(exc):
                raise LLMTimeout(
                    f"{alvo.provider}/{alvo.model} não respondeu em {alvo.timeout_s:.0f}s "
                    f"(após {tentativa} tentativa(s))."
                ) from exc

            esgotou = tentativa >= tentativas or (time.monotonic() - inicio) >= orcamento_s
            if _e_saida_incompleta(exc):
                if esgotou:
                    raise LLMSaidaIncompleta(
                        f"{alvo.provider}/{alvo.model} estourou max_tokens="
                        f"{alvo.max_tokens} em {tentativa} tentativa(s)."
                    ) from exc
                continue

            raise LLMError(f"falha na chamada a {alvo.provider}/{alvo.model}: {exc}") from exc

    assert dado is not None and resposta is not None  # o `for` só sai por `break` ou raise
    latencia_ms = int((time.monotonic() - inicio) * 1000)

    uso = getattr(resposta, "usage", None)
    tokens_in = getattr(uso, "prompt_tokens", None) if uso is not None else None
    tokens_out = getattr(uso, "completion_tokens", None) if uso is not None else None
    detalhe_cache = getattr(uso, "prompt_tokens_details", None) if uso is not None else None
    tokens_cache_read = (
        getattr(detalhe_cache, "cached_tokens", None) if detalhe_cache is not None else None
    )
    escolhas = getattr(resposta, "choices", None)
    primeira_escolha = escolhas[0] if escolhas else None
    finish_reason_raw = getattr(primeira_escolha, "finish_reason", None)
    provider_upstream_raw = _atributo_extra(resposta, "provider")
    model_resposta_raw = getattr(resposta, "model", None)
    custo_raw = _atributo_extra(uso, "cost") if uso is not None else None

    return LLMResult(
        dado=dado,
        provider=alvo.provider,
        model=alvo.model,
        tokens_in=tokens_in,
        tokens_cache_read=tokens_cache_read,
        tokens_out=tokens_out,
        latencia_ms=latencia_ms,
        endpoint=str(_BASE_URL_OPENAI_COMPAT.get(alvo.provider) or "https://api.openai.com/v1"),
        provider_upstream=str(provider_upstream_raw) if provider_upstream_raw is not None else None,
        model_resposta=str(model_resposta_raw) if model_resposta_raw is not None else None,
        finish_reason=str(finish_reason_raw) if finish_reason_raw is not None else None,
        tentativas=tentativa_usada,
        saida_hash=_hash_resposta(resposta),
        custo_faturado_usd=_custo_resposta(custo_raw),
    )
