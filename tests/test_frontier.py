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


# ═════ Estratificação por modalidade (revisão das ondas 1-2, 2026-08-26) ═════
#
# Com `ORDER BY` global, a modalidade com mais alvos consome o `k` inteiro. Medido
# depois da onda 2.2, que levou os braços de consulta de 33 para 106: com k=50, os 50
# selecionados eram TODOS `consulta` e os 5 alvos `vertical` — as fontes já conhecidas e
# boas — não entravam nunca.


def _muitos(conn: sqlite3.Connection, modalidade: str, n: int, prefixo: str) -> None:
    for i in range(n):
        registrar_alvo(
            conn, tipo="consulta", chave=f"{prefixo}-{i}", modalidade=modalidade,
            criado_em=_agora(),
        )


def test_modalidade_grande_nao_mata_a_pequena_de_fome(
    migrated_conn: sqlite3.Connection,
) -> None:
    _muitos(migrated_conn, "consulta", 106, "q")
    _muitos(migrated_conn, "vertical", 5, "v")

    selecionados = selecionar(migrated_conn, k=50, agora_iso=_agora())

    modalidades = {a.modalidade for a in selecionados}
    assert modalidades == {"consulta", "vertical"}
    assert sum(1 for a in selecionados if a.modalidade == "vertical") == 5


def test_cota_nao_usada_passa_para_a_proxima_modalidade(
    migrated_conn: sqlite3.Connection,
) -> None:
    """Grupo pequeno não desperdiça vaga: `k` continua sendo preenchido enquanto houver
    alvo elegível."""
    _muitos(migrated_conn, "consulta", 106, "q")
    _muitos(migrated_conn, "vertical", 5, "v")
    assert len(selecionar(migrated_conn, k=50, agora_iso=_agora())) == 50


def test_uma_modalidade_so_se_comporta_como_antes(
    migrated_conn: sqlite3.Connection,
) -> None:
    """Não-regressão: com uma modalidade só, a estratificação é transparente."""
    _muitos(migrated_conn, "consulta", 10, "q")
    selecionados = selecionar(migrated_conn, k=4, agora_iso=_agora())
    assert len(selecionados) == 4
    assert all(a.modalidade == "consulta" for a in selecionados)


def test_k_maior_que_a_fronteira_traz_tudo(migrated_conn: sqlite3.Connection) -> None:
    _muitos(migrated_conn, "consulta", 3, "q")
    _muitos(migrated_conn, "vertical", 2, "v")
    assert len(selecionar(migrated_conn, k=50, agora_iso=_agora())) == 5


def test_fronteira_vazia_devolve_lista_vazia(migrated_conn: sqlite3.Connection) -> None:
    assert selecionar(migrated_conn, k=10, agora_iso=_agora()) == []
