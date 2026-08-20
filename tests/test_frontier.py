from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from synditracker.discover.frontier import (
    aplicar_backoff,
    contar_ativos,
    desativar,
    registrar_alvo,
    registrar_resultado,
    selecionar,
)


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def test_registrar_alvo_e_idempotente_por_chave(migrated_conn: sqlite3.Connection) -> None:
    id1 = registrar_alvo(
        migrated_conn, tipo="dominio", chave="https://exemplo.org/", modalidade="vertical",
        criado_em=_agora(),
    )
    id2 = registrar_alvo(
        migrated_conn, tipo="dominio", chave="https://exemplo.org/", modalidade="vertical",
        criado_em=_agora(),
    )
    assert id1 == id2
    assert contar_ativos(migrated_conn) == 1


def test_selecionar_prioriza_menos_observado(migrated_conn: sqlite3.Connection) -> None:
    agora = _agora()
    id_a = registrar_alvo(
        migrated_conn, tipo="dominio", chave="a", modalidade="vertical", criado_em=agora
    )
    id_b = registrar_alvo(
        migrated_conn, tipo="dominio", chave="b", modalidade="vertical", criado_em=agora
    )
    registrar_resultado(migrated_conn, id_a, sucessos=1, agora_iso=agora)

    selecionados = selecionar(migrated_conn, k=10, agora_iso=agora)
    ids = [a.id for a in selecionados]
    assert ids.index(id_b) < ids.index(id_a)  # b nunca observado vem primeiro


def test_selecionar_respeita_backoff(migrated_conn: sqlite3.Connection) -> None:
    agora = datetime.now(UTC)
    id_a = registrar_alvo(
        migrated_conn, tipo="consulta", chave="q1", modalidade="consulta",
        criado_em=agora.isoformat(),
    )
    futuro = agora.replace(year=agora.year + 1).isoformat()
    aplicar_backoff(migrated_conn, id_a, ate_iso=futuro)

    selecionados = selecionar(migrated_conn, k=10, agora_iso=agora.isoformat())
    assert id_a not in [a.id for a in selecionados]


def test_selecionar_ignora_inativos(migrated_conn: sqlite3.Connection) -> None:
    agora = _agora()
    id_a = registrar_alvo(
        migrated_conn, tipo="dominio", chave="a", modalidade="vertical", criado_em=agora
    )
    desativar(migrated_conn, id_a)
    selecionados = selecionar(migrated_conn, k=10, agora_iso=agora)
    assert selecionados == []


def test_registrar_resultado_incrementa_observacoes(migrated_conn: sqlite3.Connection) -> None:
    agora = _agora()
    id_a = registrar_alvo(
        migrated_conn, tipo="dominio", chave="a", modalidade="vertical", criado_em=agora
    )
    registrar_resultado(migrated_conn, id_a, sucessos=2, agora_iso=agora)
    registrar_resultado(migrated_conn, id_a, sucessos=0, agora_iso=agora)
    alvo = selecionar(migrated_conn, k=10, agora_iso=agora)[0]
    assert alvo.n_observacoes == 2
