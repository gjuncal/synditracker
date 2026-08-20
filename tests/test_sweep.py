"""IMPLEMENTACAO_DESCOBERTA.md §9 — orçamentos nunca ultrapassados, Tier 0-D reprovado
não persiste, 429 aplica backoff (não repete o alvo na mesma execução), dry-run não
toca rede."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx

from synditracker.discover.frontier import registrar_alvo
from synditracker.discover.gdelt import ArtigoBusca, ResultadoBusca
from synditracker.discover.sweep import executar
from synditracker.filter.gazetteer import AtorSindical, GazetteerDescobertaConfig
from synditracker.ingest.fetch import Fetcher


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def _gazetteer_descoberta() -> GazetteerDescobertaConfig:
    return GazetteerDescobertaConfig(
        version=1,
        escopo="teste",
        sindicatos_atores=[AtorSindical(termo="UNI Global Union", nivel="internacional")],
        termos_genericos={"pt": ["sindicato", "trabalhadores"], "en": ["union", "workers"]},
        verbos_acao={"pt": ["greve"], "en": ["strike"]},
    )


class _ProvedorFalso:
    nome = "falso"

    def __init__(self, respostas: list[ResultadoBusca]) -> None:
        self._respostas = respostas
        self.chamadas = 0

    def buscar(self, consulta, *, idioma=None, maxrecords=75, timespan="7d") -> ResultadoBusca:
        r = self._respostas[min(self.chamadas, len(self._respostas) - 1)]
        self.chamadas += 1
        return r


_ARTIGO_RELEVANTE = b"""
<html><body><article>
<h1>Trabalhadores em greve por reajuste salarial</h1>
<p>O sindicato local convocou uma greve geral entre os trabalhadores da fabrica nesta
semana, exigindo reajuste salarial e melhores condicoes de trabalho para toda a
categoria profissional envolvida na producao industrial da regiao metropolitana.</p>
<p>A negociacao coletiva com a empresa segue sem acordo ate o momento presente.</p>
</article></body></html>
"""

_ARTIGO_IRRELEVANTE = b"""
<html><body><article>
<h1>Previsao do tempo para o fim de semana</h1>
<p>Teremos sol forte na maior parte do territorio nacional neste fim de semana, com
temperaturas acima da media historica para a epoca do ano em quase todas as regioes.</p>
</article></body></html>
"""


def test_tier0d_reprovado_nao_persiste(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    registrar_alvo(
        migrated_conn, tipo="link_a_explorar", chave="https://exemplo.org/tempo",
        modalidade="lateral", dominio="exemplo.org", criado_em=_agora(),
    )
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/tempo").mock(
        return_value=httpx.Response(200, content=_ARTIGO_IRRELEVANTE)
    )

    with Fetcher(user_agent="teste", rate_limit_rps=1000.0) as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path / "raw",
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=_ProvedorFalso([]),
        )

    assert resultado.novos == 0
    n_docs = migrated_conn.execute("SELECT COUNT(*) AS n FROM documento").fetchone()["n"]
    assert n_docs == 0


def test_tier0d_aprovado_persiste_com_varredura_id(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    registrar_alvo(
        migrated_conn, tipo="link_a_explorar", chave="https://exemplo.org/greve",
        modalidade="lateral", dominio="exemplo.org", criado_em=_agora(),
    )
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/greve").mock(
        return_value=httpx.Response(200, content=_ARTIGO_RELEVANTE)
    )

    with Fetcher(user_agent="teste", rate_limit_rps=1000.0) as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path / "raw",
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=_ProvedorFalso([]),
        )

    assert resultado.novos == 1
    doc = migrated_conn.execute(
        "SELECT varredura_id, dominio, via_extracao FROM documento"
    ).fetchone()
    assert doc["varredura_id"] == resultado.varredura_id
    assert doc["dominio"] == "exemplo.org"

    fonte = migrated_conn.execute(
        "SELECT slug, tier, ativa FROM fonte WHERE slug = 'descoberta:exemplo.org'"
    ).fetchone()
    assert fonte["tier"] == 4
    assert fonte["ativa"] == 0


def test_429_aplica_backoff_e_nao_derruba(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    registrar_alvo(
        migrated_conn, tipo="consulta", chave='"greve" near20:"sindicato"',
        modalidade="consulta", idioma="portuguese", criado_em=_agora(),
    )
    provedor = _ProvedorFalso([ResultadoBusca(status="429", erro="rate limit")])

    with Fetcher(user_agent="teste", rate_limit_rps=1000.0) as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path / "raw",
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=provedor,
        )

    assert resultado.erros == 0  # 429 não conta como erro genérico — é backoff
    assert resultado.novos == 0
    alvo = migrated_conn.execute(
        "SELECT backoff_ate FROM alvo_fronteira WHERE tipo = 'consulta'"
    ).fetchone()
    assert alvo["backoff_ate"] is not None


def test_orcamento_fetches_nunca_e_ultrapassado(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    artigos = [ArtigoBusca(url=f"https://exemplo.org/artigo-{i}", titulo=None, idioma=None,
                            pais_fonte=None, publicado_em=None) for i in range(20)]
    registrar_alvo(
        migrated_conn, tipo="consulta", chave='"greve"', modalidade="consulta",
        idioma="portuguese", criado_em=_agora(),
    )
    provedor = _ProvedorFalso([ResultadoBusca(status="ok", artigos=tuple(artigos))])

    class _FetcherFalso:
        def fetch(self, url, **kwargs):
            from synditracker.ingest.fetch import FetchResult
            return FetchResult(status="ok", status_code=200, body=_ARTIGO_IRRELEVANTE)

    resultado = executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherFalso(),  # type: ignore[arg-type]
        raw_base=tmp_path / "raw",
        run_id=None,
        orcamento_fetches=5,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=provedor,
    )
    assert resultado.fetches <= 5


def test_dry_run_nao_toca_rede(migrated_conn: sqlite3.Connection, tmp_path: Path) -> None:
    registrar_alvo(
        migrated_conn, tipo="dominio", chave="https://exemplo.org/", modalidade="vertical",
        dominio="exemplo.org", criado_em=_agora(),
    )

    class _FetcherProibido:
        def fetch(self, *args, **kwargs):
            raise AssertionError("dry-run não deveria fazer fetch nenhum")

    resultado = executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherProibido(),  # type: ignore[arg-type]
        raw_base=tmp_path / "raw",
        run_id=None,
        orcamento_fetches=10,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=_ProvedorFalso([]),
        dry_run=True,
    )
    assert resultado.fetches == 0
    assert resultado.alvos_processados == 1
