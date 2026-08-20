"""Porta única de saída para qualquer LLM. IMPLEMENTATION_PLAN.md §5.

`extract()` não toca o banco — grava a auditoria (`llm/audit.py`) é responsabilidade de
quem chama, que é quem sabe o `run_id`/`documento_id`. Mesma separação usada em
`ingest/fetch.py` (rede) vs. `ingest/tier1_rss.py` (orquestração + banco).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import instructor
from pydantic import BaseModel

from synditracker.llm.prompts import renderizar
from synditracker.llm.router import TierAlvo


class LLMError(Exception):
    pass


@dataclass(frozen=True)
class LLMResult[T: BaseModel]:
    dado: T
    provider: str
    model: str
    tokens_in: int | None
    tokens_cache_read: int | None
    tokens_out: int | None
    latencia_ms: int


def _resolver_mode(nome: str) -> instructor.Mode:
    try:
        return instructor.Mode[nome]
    except KeyError as exc:
        validos = ", ".join(m.name for m in instructor.Mode)
        raise LLMError(f"mode '{nome}' não existe em instructor.Mode. Válidos: {validos}") from exc


def _construir_cliente(alvo: TierAlvo, api_key: str | None) -> instructor.Instructor:
    if not api_key:
        raise LLMError(
            f"chave de API ausente para o provider '{alvo.provider}'. Defina "
            f"SYNDITRACKER_{alvo.provider.upper()}_API_KEY (ver .env.example) antes de "
            "rodar este estágio."
        )
    mode = _resolver_mode(alvo.mode)
    try:
        return instructor.from_provider(
            f"{alvo.provider}/{alvo.model}", api_key=api_key, mode=mode
        )
    except Exception as exc:  # noqa: BLE001 — qualquer erro de config vira LLMError legível
        raise LLMError(f"falha ao inicializar cliente {alvo.provider}/{alvo.model}: {exc}") from exc


def extract[T: BaseModel](
    schema: type[T],
    contexto: dict[str, object],
    alvo: TierAlvo,
    *,
    prompt_nome: str,
    prompts_dir: Path,
    api_key: str | None,
    max_retries: int = 2,
) -> LLMResult[T]:
    """Renderiza o prompt, chama o provider configurado, valida contra `schema`.

    Levanta `LLMError`/`PromptError` em qualquer falha — nunca retorna um resultado
    parcial ou silenciosamente inválido. Quem chama decide se registra a falha em
    `llm_call` (json_valido=False) e segue, ou propaga.
    """
    prompt = renderizar(prompts_dir, prompt_nome, contexto)  # pode levantar PromptError
    cliente = _construir_cliente(alvo, api_key)

    inicio = time.monotonic()
    try:
        dado, resposta = cliente.create_with_completion(
            model=alvo.model,
            messages=[{"role": "user", "content": prompt}],
            response_model=schema,
            max_retries=max_retries,
        )
    except Exception as exc:
        raise LLMError(f"falha na chamada a {alvo.provider}/{alvo.model}: {exc}") from exc
    latencia_ms = int((time.monotonic() - inicio) * 1000)

    uso = getattr(resposta, "usage", None)
    tokens_in = getattr(uso, "prompt_tokens", None) if uso is not None else None
    tokens_out = getattr(uso, "completion_tokens", None) if uso is not None else None
    detalhe_cache = getattr(uso, "prompt_tokens_details", None) if uso is not None else None
    tokens_cache_read = (
        getattr(detalhe_cache, "cached_tokens", None) if detalhe_cache is not None else None
    )

    return LLMResult(
        dado=dado,
        provider=alvo.provider,
        model=alvo.model,
        tokens_in=tokens_in,
        tokens_cache_read=tokens_cache_read,
        tokens_out=tokens_out,
        latencia_ms=latencia_ms,
    )
