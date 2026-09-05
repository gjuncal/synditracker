"""Grava llm_call: tokens, custo, cache hits, json_valido, latência.
IMPLEMENTATION_PLAN.md §4.4, §9.

O cálculo de custo é função pura e testável separada da escrita no banco — os preços
usados são os declarados em tiers.yaml (`Precificacao`), nunca hardcoded aqui.
"""

from __future__ import annotations

import sqlite3

from synditracker.llm.router import Precificacao


def calcular_custo_usd(
    *,
    tokens_in: int | None,
    tokens_cache_read: int | None,
    tokens_out: int | None,
    precos: Precificacao | None,
) -> float | None:
    """`tokens_in` inclui os tokens de cache hit — o cache miss é a diferença."""
    if precos is None:
        return None
    tokens_in = tokens_in or 0
    tokens_cache_read = min(tokens_cache_read or 0, tokens_in)
    tokens_out = tokens_out or 0
    tokens_cache_miss = tokens_in - tokens_cache_read

    custo = (
        tokens_cache_miss / 1_000_000 * precos.input_cache_miss
        + tokens_cache_read / 1_000_000 * precos.input_cache_hit
        + tokens_out / 1_000_000 * precos.output
    )
    return round(custo, 8)


def registrar(
    conn: sqlite3.Connection,
    *,
    run_id: int | None,
    tier: int,
    provider: str,
    model: str,
    prompt_versao: str,
    documento_id: int | None,
    tokens_in: int | None,
    tokens_cache_read: int | None,
    tokens_out: int | None,
    precos: Precificacao | None,
    json_valido: bool,
    latencia_ms: int | None,
    criado_em: str,
) -> int:
    custo_usd = calcular_custo_usd(
        tokens_in=tokens_in,
        tokens_cache_read=tokens_cache_read,
        tokens_out=tokens_out,
        precos=precos,
    )
    cursor = conn.execute(
        """
        INSERT INTO llm_call
          (run_id, tier, provider, model, prompt_versao, documento_id, tokens_in,
           tokens_cache_read, tokens_out, custo_usd, json_valido, latencia_ms, criado_em)
        VALUES
          (:run_id, :tier, :provider, :model, :prompt_versao, :documento_id, :tokens_in,
           :tokens_cache_read, :tokens_out, :custo_usd, :json_valido, :latencia_ms, :criado_em)
        """,
        {
            "run_id": run_id,
            "tier": tier,
            "provider": provider,
            "model": model,
            "prompt_versao": prompt_versao,
            "documento_id": documento_id,
            "tokens_in": tokens_in,
            "tokens_cache_read": tokens_cache_read,
            "tokens_out": tokens_out,
            "custo_usd": custo_usd,
            "json_valido": int(json_valido),
            "latencia_ms": latencia_ms,
            "criado_em": criado_em,
        },
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid
