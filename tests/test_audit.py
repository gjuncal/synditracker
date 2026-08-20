from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from synditracker.llm.audit import calcular_custo_usd, registrar
from synditracker.llm.router import Precificacao

_PRECOS = Precificacao(input_cache_hit=0.0028, input_cache_miss=0.14, output=0.28)


def test_calcula_custo_com_cache_parcial() -> None:
    custo = calcular_custo_usd(
        tokens_in=1000, tokens_cache_read=700, tokens_out=200, precos=_PRECOS
    )
    esperado = (300 / 1_000_000 * 0.14) + (700 / 1_000_000 * 0.0028) + (200 / 1_000_000 * 0.28)
    assert custo == pytest.approx(esperado)


def test_calcula_custo_sem_cache() -> None:
    custo = calcular_custo_usd(tokens_in=1000, tokens_cache_read=0, tokens_out=100, precos=_PRECOS)
    esperado = (1000 / 1_000_000 * 0.14) + (100 / 1_000_000 * 0.28)
    assert custo == pytest.approx(esperado)


def test_calcula_custo_sem_precos_retorna_none() -> None:
    custo = calcular_custo_usd(
        tokens_in=1000, tokens_cache_read=0, tokens_out=100, precos=None
    )
    assert custo is None


def test_calcula_custo_com_tokens_none_nao_quebra() -> None:
    custo = calcular_custo_usd(
        tokens_in=None, tokens_cache_read=None, tokens_out=None, precos=_PRECOS
    )
    assert custo == 0.0


def test_cache_read_maior_que_input_nao_gera_custo_negativo() -> None:
    """Guarda defensiva: se por algum motivo tokens_cache_read > tokens_in (não deveria
    acontecer, mas é dado externo vindo da API), o cache-miss não deve ficar negativo."""
    custo = calcular_custo_usd(tokens_in=100, tokens_cache_read=500, tokens_out=0, precos=_PRECOS)
    assert custo is not None
    assert custo >= 0


def test_registrar_grava_linha_em_llm_call(migrated_conn: sqlite3.Connection) -> None:
    registrar(
        migrated_conn,
        run_id=None,
        tier=1,
        provider="deepseek",
        model="deepseek-v4-flash",
        prompt_versao="tier1_triagem.jinja",
        documento_id=None,
        tokens_in=1000,
        tokens_cache_read=700,
        tokens_out=200,
        precos=_PRECOS,
        json_valido=True,
        latencia_ms=350,
        criado_em=datetime.now(UTC).isoformat(),
    )
    row = migrated_conn.execute("SELECT * FROM llm_call").fetchone()
    assert row["tier"] == 1
    assert row["provider"] == "deepseek"
    assert row["json_valido"] == 1
    assert row["custo_usd"] is not None
    assert row["custo_usd"] > 0


def test_registrar_falha_grava_json_invalido_sem_tokens(migrated_conn: sqlite3.Connection) -> None:
    registrar(
        migrated_conn,
        run_id=None,
        tier=1,
        provider="deepseek",
        model="deepseek-v4-flash",
        prompt_versao="tier1_triagem.jinja",
        documento_id=None,
        tokens_in=None,
        tokens_cache_read=None,
        tokens_out=None,
        precos=_PRECOS,
        json_valido=False,
        latencia_ms=None,
        criado_em=datetime.now(UTC).isoformat(),
    )
    row = migrated_conn.execute("SELECT * FROM llm_call").fetchone()
    assert row["json_valido"] == 0
    assert row["tokens_in"] is None
