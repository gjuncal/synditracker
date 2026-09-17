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
    prioridade: str
    regiao: str | None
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
    prioridade: str = "media",
    regiao: str | None = None,
    criado_em: str,
) -> int:
    """Idempotente por `chave` — reinserir um alvo já conhecido não duplica nem reseta
    seu histórico de observações."""
    conn.execute(
        """
        INSERT INTO alvo_fronteira
          (tipo, chave, dominio, idioma, modalidade, prioridade, regiao, criado_em)
        VALUES (:tipo, :chave, :dominio, :idioma, :modalidade, :prioridade, :regiao,
                :criado_em)
        ON CONFLICT(chave) DO UPDATE SET
          prioridade = excluded.prioridade,
          regiao = COALESCE(excluded.regiao, alvo_fronteira.regiao)
        """,
        {
            "tipo": tipo,
            "chave": chave,
            "dominio": dominio,
            "idioma": idioma,
            "modalidade": modalidade,
            "prioridade": prioridade,
            "regiao": regiao,
            "criado_em": criado_em,
        },
    )
    row = conn.execute("SELECT id FROM alvo_fronteira WHERE chave = ?", (chave,)).fetchone()
    assert row is not None
    return int(row["id"])


_ELEGIVEL = """
    ativo = 1
    AND (backoff_ate IS NULL OR backoff_ate <= :agora)
    AND (proximo_em IS NULL OR proximo_em <= :agora)
"""

_ORDEM = "ORDER BY n_observacoes ASC, (ultimo_visto IS NOT NULL), ultimo_visto ASC"


def _linha_para_alvo(row: sqlite3.Row) -> Alvo:
    return Alvo(
        id=row["id"],
        tipo=row["tipo"],
        chave=row["chave"],
        dominio=row["dominio"],
        idioma=row["idioma"],
        modalidade=row["modalidade"],
        prioridade=row["prioridade"],
        regiao=row["regiao"],
        etag=row["etag"],
        last_modified=row["last_modified"],
        n_observacoes=row["n_observacoes"],
    )


def selecionar(conn: sqlite3.Connection, *, k: int, agora_iso: str) -> list[Alvo]:
    """Menos observado primeiro (`n_observacoes ASC`), depois o que espera há mais tempo
    (`ultimo_visto ASC`, nulo primeiro). Respeita `backoff_ate` sempre.

    A seleção é ESTRATIFICADA por modalidade, idioma, região e prioridade, não um
    `ORDER BY` global. Com ordenação
    global, a modalidade que tiver mais alvos consome o `k` inteiro e mata as outras de
    fome — medido em 2026-08-26, depois que a onda 2.2 (MELHORIAS_DESCOBERTA.md) levou
    os braços de consulta de 33 para 106: com `k=50`, os 50 selecionados eram TODOS
    `consulta` e os 5 alvos `vertical` (as fontes já conhecidas e boas) não entravam
    nunca. As modalidades existem justamente porque exploram de formas diferentes;
    deixar uma sufocar as outras anula o desenho.

    As modalidades são atendidas da MENOR para a maior, e a cota não usada por uma passa
    para as seguintes — assim um grupo pequeno nunca desperdiça vaga e o `k` é sempre
    preenchido enquanto houver alvo elegível.
    """
    contagens = conn.execute(
        f"""SELECT modalidade, COALESCE(idioma, '') AS idioma_estrato,
                   COALESCE(regiao, '') AS regiao_estrato, prioridade, COUNT(*) AS n
            FROM alvo_fronteira WHERE {_ELEGIVEL}
            GROUP BY modalidade, idioma_estrato, regiao_estrato, prioridade
            ORDER BY CASE prioridade WHEN 'alta' THEN 0 WHEN 'media' THEN 1 ELSE 2 END,
                     n ASC""",  # noqa: S608
        {"agora": agora_iso},
    ).fetchall()
    if not contagens:
        return []

    escolhidos: list[Alvo] = []
    restante = k
    for i, linha in enumerate(contagens):
        if restante <= 0:
            break
        cota = max(1, restante // (len(contagens) - i))
        rows = conn.execute(
            f"SELECT id, tipo, chave, dominio, idioma, modalidade, prioridade, regiao, "  # noqa: S608
            f"etag, last_modified, "
            f"n_observacoes FROM alvo_fronteira WHERE {_ELEGIVEL} "
            f"AND modalidade = :modalidade AND COALESCE(idioma, '') = :idioma "
            f"AND COALESCE(regiao, '') = :regiao AND prioridade = :prioridade "
            f"{_ORDEM} LIMIT :cota",
            {
                "agora": agora_iso,
                "modalidade": linha["modalidade"],
                "idioma": linha["idioma_estrato"],
                "regiao": linha["regiao_estrato"],
                "prioridade": linha["prioridade"],
                "cota": cota,
            },
        ).fetchall()
        escolhidos.extend(_linha_para_alvo(row) for row in rows)
        restante -= len(rows)
    return escolhidos[:k]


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


def dominios_na_fronteira(conn: sqlite3.Connection) -> set[str]:
    """Domínios que já são alvo, ativos ou não.

    Inclui os inativos de propósito: um domínio desativado foi desativado por algum
    motivo, e a modalidade lateral reintroduzi-lo a cada varredura desfaria a decisão em
    silêncio. `registrar_alvo` é idempotente por CHAVE (a URL), não por domínio — sem
    esta checagem, vinte artigos do mesmo veículo novo virariam vinte alvos.
    """
    linhas = conn.execute(
        "SELECT DISTINCT dominio FROM alvo_fronteira WHERE dominio IS NOT NULL"
    ).fetchall()
    return {str(linha["dominio"]) for linha in linhas}


def contar_ativos(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM alvo_fronteira WHERE ativo = 1").fetchone()
    return int(row["n"])
