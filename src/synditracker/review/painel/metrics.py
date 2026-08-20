"""Agregações do painel + componente de proveniência. DASHBOARD.md §2/§4.

Princípio inegociável do dashboard: todo número exibido carrega proveniência (quantos
foram vistos por humano vs. propostos por máquina) e o erro medido do que é de
máquina. `RodapeProveniencia` é o tipo que toda rota do painel usa para isso — é uma
trava de implementação: uma tela que não consegue produzir este objeto não é
publicada. Toda consulta aqui lê as views de `005_painel.sql`, nunca reimplementa a
lógica de precedência humano-ganha-de-máquina numa rota.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from synditracker.sample.qa import RelatorioQA


@dataclass(frozen=True)
class RodapeProveniencia:
    total: int
    ratificados_humano: int
    propostos_maquina: int
    novidade: int
    incerto: int
    taxa_erro_medida: float | None
    ic_erro: tuple[float, float] | None
    n_amostra_qa: int


def rodape_de_eventos(
    conn: sqlite3.Connection, *, relatorio_qa: RelatorioQA | None = None
) -> RodapeProveniencia:
    """`v_proveniencia` já resolve `COALESCE(rota, 'humano')` — evento sem `rota`
    setada (todo o backlog pré-M2.7) conta como humano, porque era exatamente o que
    o pipeline antigo fazia: tudo ia para a fila de revisão."""
    rows = conn.execute(
        "SELECT rota, status_verificacao, SUM(n) AS n FROM v_proveniencia GROUP BY rota"
    ).fetchall()

    por_rota: dict[str, int] = {}
    ratificados = 0
    for row in rows:
        por_rota[row["rota"]] = por_rota.get(row["rota"], 0) + row["n"]
        if row["status_verificacao"] == "ratificado":
            ratificados += row["n"]

    total = sum(por_rota.values())
    n_amostra = 0
    taxa_erro = None
    ic = None
    if relatorio_qa is not None:
        n_amostra = sum(e.n_amostrado for e in relatorio_qa.por_estrato)
        if n_amostra > 0:
            taxa_erro = relatorio_qa.taxa_erro_geral_ponderada

    return RodapeProveniencia(
        total=total,
        ratificados_humano=ratificados,
        propostos_maquina=por_rota.get("proposto", 0),
        novidade=por_rota.get("novidade", 0),
        incerto=por_rota.get("incerto", 0),
        taxa_erro_medida=taxa_erro,
        ic_erro=ic,
        n_amostra_qa=n_amostra,
    )


@dataclass(frozen=True)
class PontoSemanal:
    semana: str  # ISO, ex.: "2026-W31"
    n: int


def eventos_por_semana(conn: sqlite3.Connection, *, limite_semanas: int = 12) -> list[PontoSemanal]:
    rows = conn.execute(
        """
        SELECT strftime('%Y-W%W', criado_em) AS semana, COUNT(*) AS n
        FROM evento
        WHERE criado_em IS NOT NULL
        GROUP BY semana
        ORDER BY semana DESC
        LIMIT ?
        """,
        (limite_semanas,),
    ).fetchall()
    return list(reversed([PontoSemanal(semana=r["semana"], n=r["n"]) for r in rows]))


@dataclass(frozen=True)
class DominioRendimento:
    dominio: str
    documentos: int
    passaram_tier0: int
    eventos: int


def top_dominios(conn: sqlite3.Connection, *, limite: int = 10) -> list[DominioRendimento]:
    rows = conn.execute(
        """
        SELECT dominio,
          COUNT(*) AS documentos,
          SUM(CASE WHEN tier0_passou = 1 THEN 1 ELSE 0 END) AS passaram_tier0,
          SUM(CASE WHEN evento_id IS NOT NULL THEN 1 ELSE 0 END) AS eventos
        FROM documento
        WHERE dominio IS NOT NULL
        GROUP BY dominio
        ORDER BY documentos DESC
        LIMIT ?
        """,
        (limite,),
    ).fetchall()
    return [
        DominioRendimento(
            dominio=r["dominio"], documentos=r["documentos"],
            passaram_tier0=r["passaram_tier0"] or 0, eventos=r["eventos"] or 0,
        )
        for r in rows
    ]


@dataclass(frozen=True)
class ResumoVarredura:
    id: int
    iniciada_em: str
    status: str
    fetches: int
    orcamento_fetches: int
    novos_para_revisao: int
    tokens_economizados: int


def ultima_varredura(conn: sqlite3.Connection) -> ResumoVarredura | None:
    row = conn.execute("SELECT * FROM v_varreduras LIMIT 1").fetchone()
    if row is None:
        return None
    return ResumoVarredura(
        id=row["id"], iniciada_em=row["iniciada_em"], status=row["status"],
        fetches=row["fetches"], orcamento_fetches=row["orcamento_fetches"],
        novos_para_revisao=row["novos_para_revisao"],
        tokens_economizados=row["tokens_economizados"],
    )


@dataclass(frozen=True)
class SaldoIdioma:
    idioma: str
    docs: int
    eventos: int


def saldo_cobertura_idioma(conn: sqlite3.Connection) -> list[SaldoIdioma]:
    rows = conn.execute(
        "SELECT idioma, docs, eventos FROM v_cobertura_idioma ORDER BY docs DESC"
    ).fetchall()
    return [SaldoIdioma(idioma=r["idioma"], docs=r["docs"], eventos=r["eventos"]) for r in rows]
