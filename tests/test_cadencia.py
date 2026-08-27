"""`cadencia_h` como filtro de coleta (repo.fontes_ativas_por_tier(vencidas_em=...)).

O campo existia em sources.yaml e no schema desde o M1 e nunca era lido — toda
execução de `ingest` buscava toda fonte ativa. Sem isso a coleta automática não teria
como ser educada: só o intervalo do agendador não distingue um agregador que publica
de hora em hora de um site institucional que publica uma vez por semana.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

from synditracker.db import repo

AGORA = datetime(2026, 8, 26, 12, 0, tzinfo=UTC)


def _fonte(
    conn: sqlite3.Connection, slug: str, *, cadencia_h: int, ultimo_fetch: str | None
) -> None:
    repo.upsert_fonte(
        conn, slug=slug, url=f"https://{slug}.invalid/feed", publisher="Teste", idioma="en",
        tier=1, nivel="internacional", pais=None, cadencia_h=cadencia_h,
    )
    if ultimo_fetch is not None:
        conn.execute("UPDATE fonte SET ultimo_fetch = ? WHERE slug = ?", (ultimo_fetch, slug))


def _slugs(conn: sqlite3.Connection, *, vencidas_em: str | None) -> list[str]:
    return [f.slug for f in repo.fontes_ativas_por_tier(conn, tier=1, vencidas_em=vencidas_em)]


def test_sem_vencidas_em_devolve_tudo(migrated_conn: sqlite3.Connection) -> None:
    """O default tem que continuar sendo "traga tudo": quem digita `ingest` ou clica
    "Buscar novidades" está pedindo AGORA, e a cadência não pode fazer o botão mentir."""
    _fonte(migrated_conn, "recem-buscada", cadencia_h=6, ultimo_fetch=AGORA.isoformat())
    _fonte(migrated_conn, "nunca-buscada", cadencia_h=6, ultimo_fetch=None)
    assert _slugs(migrated_conn, vencidas_em=None) == ["nunca-buscada", "recem-buscada"]


def test_fonte_nunca_buscada_sempre_vence(migrated_conn: sqlite3.Connection) -> None:
    _fonte(migrated_conn, "nova", cadencia_h=168, ultimo_fetch=None)
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == ["nova"]


def test_dentro_da_cadencia_e_pulada(migrated_conn: sqlite3.Connection) -> None:
    _fonte(
        migrated_conn, "ha-2h", cadencia_h=6,
        ultimo_fetch=(AGORA - timedelta(hours=2)).isoformat(),
    )
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == []


def test_cadencia_vencida_volta_para_a_fila(migrated_conn: sqlite3.Connection) -> None:
    _fonte(
        migrated_conn, "ha-7h", cadencia_h=6,
        ultimo_fetch=(AGORA - timedelta(hours=7)).isoformat(),
    )
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == ["ha-7h"]


def test_cadencias_diferentes_no_mesmo_instante(migrated_conn: sqlite3.Connection) -> None:
    """O caso que a função existe para resolver: um ciclo automático de 4 em 4 horas
    coleta o agregador de 3 h e não encosta no institucional de 24 h."""
    ha_4h = (AGORA - timedelta(hours=4)).isoformat()
    _fonte(migrated_conn, "agregador", cadencia_h=3, ultimo_fetch=ha_4h)
    _fonte(migrated_conn, "institucional", cadencia_h=24, ultimo_fetch=ha_4h)
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == ["agregador"]


def test_ultimo_fetch_ilegivel_nao_esconde_a_fonte_para_sempre(
    migrated_conn: sqlite3.Connection,
) -> None:
    """`julianday` devolve NULL no que não parseia, e sem o `IS NULL` explícito a
    comparação viraria NULL — a fonte sumiria da coleta em silêncio, que é o pior
    modo de falhar possível aqui."""
    _fonte(migrated_conn, "data-corrompida", cadencia_h=6, ultimo_fetch="ontem de tarde")
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == ["data-corrompida"]


def test_microssegundos_e_fuso_do_isoformat_sao_parseados(
    migrated_conn: sqlite3.Connection,
) -> None:
    """`ultimo_fetch` é gravado por `datetime.now(UTC).isoformat()`, que traz
    microssegundos e `+00:00`. Uma comparação textual erraria pela largura do campo."""
    _fonte(
        migrated_conn, "com-micro", cadencia_h=1,
        ultimo_fetch="2026-08-26T11:59:59.999999+00:00",
    )
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == []
    daqui_a_2h = (AGORA + timedelta(hours=2)).isoformat()
    assert _slugs(migrated_conn, vencidas_em=daqui_a_2h) == ["com-micro"]


def test_fonte_inativa_nunca_volta(migrated_conn: sqlite3.Connection) -> None:
    _fonte(migrated_conn, "desligada", cadencia_h=1, ultimo_fetch=None)
    migrated_conn.execute("UPDATE fonte SET ativa = 0 WHERE slug = 'desligada'")
    assert _slugs(migrated_conn, vencidas_em=AGORA.isoformat()) == []
