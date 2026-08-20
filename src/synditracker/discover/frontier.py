"""Fronteira da varredura: onde procurar, e o que já foi tentado.
IMPLEMENTACAO_DESCOBERTA.md §5.5.

**M2.6: priorização por frequência simples** — menos observado primeiro, respeitando
backoff. O bandit Beta-Bernoulli de verdade (Thompson sampling, IMPLEMENTACAO_DESCOBERTA
§6.3) é M2.8, GATEADO até existir ~4 execuções reais de varredura (CLAUDE.md decisão
travada #9): não há posterior para amostrar sem observação real. As colunas `alfa`/`beta`
já existem no schema para quando M2.8 entrar — esta versão não as lê para decidir.

SQL direto na tabela, não via db/repo.py — mesmo padrão de resolve/entities.py e
campaign/link.py: módulo de domínio bem definido, tabela própria, sem ORM.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Alvo:
    id: int
    tipo: str
    chave: str
    dominio: str | None
    idioma: str | None
    modalidade: str
    etag: str | None
    last_modified: str | None
    n_observacoes: int


def registrar_alvo(
    conn: sqlite3.Connection,
    *,
    tipo: str,
    chave: str,
    modalidade: str,
    dominio: str | None = None,
    idioma: str | None = None,
    criado_em: str,
) -> int:
    """Idempotente por `chave` — reinserir um alvo já conhecido não duplica nem reseta
    seu histórico de observações."""
    conn.execute(
        """
        INSERT INTO alvo_fronteira (tipo, chave, dominio, idioma, modalidade, criado_em)
        VALUES (:tipo, :chave, :dominio, :idioma, :modalidade, :criado_em)
        ON CONFLICT(chave) DO NOTHING
        """,
        {
            "tipo": tipo,
            "chave": chave,
            "dominio": dominio,
            "idioma": idioma,
            "modalidade": modalidade,
            "criado_em": criado_em,
        },
    )
    row = conn.execute("SELECT id FROM alvo_fronteira WHERE chave = ?", (chave,)).fetchone()
    assert row is not None
    return int(row["id"])


def selecionar(conn: sqlite3.Connection, *, k: int, agora_iso: str) -> list[Alvo]:
    """Ordem M2.6: menos observado primeiro (`n_observacoes ASC`), depois o que espera
    há mais tempo (`ultimo_visto ASC`, nulo primeiro). Respeita `backoff_ate` sempre."""
    rows = conn.execute(
        """
        SELECT id, tipo, chave, dominio, idioma, modalidade, etag, last_modified, n_observacoes
        FROM alvo_fronteira
        WHERE ativo = 1
          AND (backoff_ate IS NULL OR backoff_ate <= :agora)
          AND (proximo_em IS NULL OR proximo_em <= :agora)
        ORDER BY n_observacoes ASC, (ultimo_visto IS NOT NULL), ultimo_visto ASC
        LIMIT :k
        """,
        {"agora": agora_iso, "k": k},
    ).fetchall()
    return [
        Alvo(
            id=row["id"],
            tipo=row["tipo"],
            chave=row["chave"],
            dominio=row["dominio"],
            idioma=row["idioma"],
            modalidade=row["modalidade"],
            etag=row["etag"],
            last_modified=row["last_modified"],
            n_observacoes=row["n_observacoes"],
        )
        for row in rows
    ]


def registrar_resultado(
    conn: sqlite3.Connection,
    alvo_id: int,
    *,
    sucessos: int,
    agora_iso: str,
    etag: str | None = None,
    last_modified: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE alvo_fronteira
        SET n_observacoes = n_observacoes + 1,
            ultimo_visto = :agora,
            etag = COALESCE(:etag, etag),
            last_modified = COALESCE(:last_modified, last_modified)
        WHERE id = :id
        """,
        {"agora": agora_iso, "etag": etag, "last_modified": last_modified, "id": alvo_id},
    )
    _ = sucessos  # reservado para a recompensa do bandit real (M2.8) — não usado ainda


def aplicar_backoff(conn: sqlite3.Connection, alvo_id: int, *, ate_iso: str) -> None:
    """Nunca retry mais agressivo em 429/403 (PRECOLETA.md §11) — é isto que a
    fronteira usa para forçar a espera, sem exceção para o chamador tratar."""
    conn.execute("UPDATE alvo_fronteira SET backoff_ate = ? WHERE id = ?", (ate_iso, alvo_id))


def desativar(conn: sqlite3.Connection, alvo_id: int) -> None:
    conn.execute("UPDATE alvo_fronteira SET ativo = 0 WHERE id = ?", (alvo_id,))


def contar_ativos(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM alvo_fronteira WHERE ativo = 1").fetchone()
    return int(row["n"])
