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
    origem_humana: int
    origem_maquina: int
    origem_legada: int
    status_propostos: int
    status_ratificados: int
    status_rejeitados: int
    rota_novidade: int
    rota_incerto: int
    taxa_erro_medida: float | None
    ic_erro: tuple[float, float] | None
    n_amostra_qa: int


def rodape_de_eventos(
    conn: sqlite3.Connection, *, relatorio_qa: RelatorioQA | None = None
) -> RodapeProveniencia:
    """Mantém proveniência, status e rota como eixos independentes."""
    rows = conn.execute("SELECT proveniencia, status_verificacao, n FROM v_proveniencia").fetchall()

    por_origem: dict[str, int] = {}
    por_status: dict[str, int] = {}
    for row in rows:
        por_origem[row["proveniencia"]] = por_origem.get(row["proveniencia"], 0) + row["n"]
        por_status[row["status_verificacao"]] = (
            por_status.get(row["status_verificacao"], 0) + row["n"]
        )

    rotas = conn.execute(
        """SELECT
             SUM(CASE WHEN rota = 'novidade' THEN 1 ELSE 0 END) AS novidade,
             SUM(CASE WHEN rota = 'incerto' THEN 1 ELSE 0 END) AS incerto
           FROM evento"""
    ).fetchone()

    total = sum(por_origem.values())
    n_amostra = 0
    taxa_erro = None
    ic = None
    if relatorio_qa is not None:
        n_amostra = relatorio_qa.n_respondido
        if n_amostra > 0:
            taxa_erro = relatorio_qa.taxa_erro_geral_ponderada
            ic = relatorio_qa.ic_95_geral

    return RodapeProveniencia(
        total=total,
        origem_humana=por_origem.get("humano", 0),
        origem_maquina=por_origem.get("maquina", 0),
        origem_legada=por_origem.get("legado", 0),
        status_propostos=por_status.get("proposto", 0),
        status_ratificados=por_status.get("ratificado", 0),
        status_rejeitados=por_status.get("rejeitado", 0),
        rota_novidade=rotas["novidade"] or 0,
        rota_incerto=rotas["incerto"] or 0,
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
            dominio=r["dominio"],
            documentos=r["documentos"],
            passaram_tier0=r["passaram_tier0"] or 0,
            eventos=r["eventos"] or 0,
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
    aguardando_revisao: int
    tokens_economizados: int
    tokens_cache_lidos: int
    estado_metricas: str


def ultima_varredura(conn: sqlite3.Connection) -> ResumoVarredura | None:
    row = conn.execute("SELECT * FROM v_varreduras LIMIT 1").fetchone()
    if row is None:
        return None
    return ResumoVarredura(
        id=row["id"],
        iniciada_em=row["iniciada_em"],
        status=row["status"],
        fetches=row["fetches"],
        orcamento_fetches=row["orcamento_fetches"],
        novos_para_revisao=row["novos_para_revisao"],
        aguardando_revisao=row["aguardando_revisao"],
        tokens_economizados=row["tokens_economizados"],
        tokens_cache_lidos=row["tokens_cache_lidos"],
        estado_metricas=row["estado_metricas"],
    )


@dataclass(frozen=True)
class RepertorioContado:
    """Um tipo de ação da Camada A, com a proveniência já separada.

    `humano` e `maquina` são campos distintos, não um total com nota de rodapé: a
    diferença entre "13 campanhas de denúncia ratificadas" e "13 propostas por LLM" é a
    diferença entre um número publicável e uma hipótese, e um gráfico que soma os dois
    apaga exatamente isso."""

    repertorio: str
    humano: int
    maquina: int
    legado: int

    @property
    def total(self) -> int:
        return self.humano + self.maquina + self.legado


def repertorio_por_origem(conn: sqlite3.Connection) -> list[RepertorioContado]:
    """Distribuição da Camada A — o eixo analítico primário do projeto, e o único que o
    painel não mostrava.

    Lê `repertorio_efetivo` de `v_evento_analitico`, que já resolve a precedência
    humano-ganha-de-máquina no SQL (005_painel.sql). Reimplementar a precedência aqui
    era o caminho para a mesma métrica ter dois valores em duas telas.

    `COALESCE(repertorio_efetivo, tipo_repertorio)`: evento anterior à Camada A ter
    codificação própria ainda carrega o tipo na coluna do evento — sem o COALESCE, o
    backlog inteiro sumiria do gráfico sem aviso."""
    rows = conn.execute(
        """
        SELECT COALESCE(repertorio_efetivo, tipo_repertorio) AS repertorio,
               SUM(CASE WHEN repertorio_origem = 'humano' THEN 1 ELSE 0 END) AS humano,
               SUM(CASE WHEN repertorio_origem = 'maquina' THEN 1 ELSE 0 END) AS maquina,
               SUM(CASE WHEN repertorio_origem = 'legado' THEN 1 ELSE 0 END) AS legado
        FROM v_evento_analitico
        WHERE COALESCE(repertorio_efetivo, tipo_repertorio) IS NOT NULL
        GROUP BY 1
        ORDER BY (humano + maquina) DESC, repertorio
        """
    ).fetchall()
    return [
        RepertorioContado(
            repertorio=r["repertorio"],
            humano=r["humano"] or 0,
            maquina=r["maquina"] or 0,
            legado=r["legado"] or 0,
        )
        for r in rows
    ]


@dataclass(frozen=True)
class SaldoTransnacional:
    """`transnacional` é ≥2 países, que é a definição do projeto (decisão travada nº 3:
    atributo DERIVADO por junção, nunca extraído de um documento isolado)."""

    transnacionais: int
    nacionais: int
    sem_pais: int

    @property
    def total(self) -> int:
        return self.transnacionais + self.nacionais + self.sem_pais

    @property
    def fracao_transnacional(self) -> float | None:
        com_pais = self.transnacionais + self.nacionais
        return (self.transnacionais / com_pais) if com_pais else None


def saldo_transnacional(conn: sqlite3.Connection) -> SaldoTransnacional:
    """`sem_pais` é campo próprio, não somado aos nacionais: evento sem país é falha de
    extração, e escondê-lo entre os nacionais faria a fração transnacional parecer
    menor sem que nada explicasse por quê."""
    row = conn.execute(
        """
        SELECT SUM(CASE WHEN n_paises >= 2 THEN 1 ELSE 0 END) AS transnacionais,
               SUM(CASE WHEN n_paises = 1 THEN 1 ELSE 0 END) AS nacionais,
               SUM(CASE WHEN COALESCE(n_paises, 0) = 0 THEN 1 ELSE 0 END) AS sem_pais
        FROM v_evento_analitico
        """
    ).fetchone()
    return SaldoTransnacional(
        transnacionais=row["transnacionais"] or 0,
        nacionais=row["nacionais"] or 0,
        sem_pais=row["sem_pais"] or 0,
    )


@dataclass(frozen=True)
class RotaDeEntrada:
    """Por qual caminho o documento entrou. `descoberta` a zero com `rotina` alta é o
    sinal de que a varredura global não está contribuindo — invisível hoje, porque o
    painel só contava documentos no total."""

    rotina: int
    descoberta: int

    @property
    def total(self) -> int:
        return self.rotina + self.descoberta


def rota_de_entrada(conn: sqlite3.Connection) -> RotaDeEntrada:
    row = conn.execute(
        """
        SELECT SUM(CASE WHEN varredura_id IS NULL THEN 1 ELSE 0 END) AS rotina,
               SUM(CASE WHEN varredura_id IS NOT NULL THEN 1 ELSE 0 END) AS descoberta
        FROM documento
        """
    ).fetchone()
    return RotaDeEntrada(rotina=row["rotina"] or 0, descoberta=row["descoberta"] or 0)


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
