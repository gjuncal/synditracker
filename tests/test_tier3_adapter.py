"""IMPLEMENTACAO_DESCOBERTA.md §5/§7.3/§9 — o adaptador IndustriALL contra o endpoint
JSON real verificado nesta sessão (mockado via respx), e o caminho de erro quando o
adapter não está registrado."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
import pytest

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier3_adapter import ingest_adapter
from synditracker.models import PlanoDeColeta

_POSTS_JSON = b"""
[
  {
    "slug": "greve-metalurgicos-exemplo",
    "title": {"rendered": "Greve dos metalurgicos entra no terceiro dia"},
    "date": "2026-08-01T10:00:00",
    "link": "https://admin.industriall-union.org/greve-metalurgicos-exemplo/"
  },
  {
    "slug": "acordo-marco-empresa-exemplo",
    "title": {"rendered": "Acordo marco global assinado com empresa exemplo"},
    "date": "2026-07-28T09:00:00",
    "link": "https://admin.industriall-union.org/acordo-marco-empresa-exemplo/"
  }
]
"""

_ARTIGO_HTML_1 = b"""
<html><body><article>
<h1>Greve dos metalurgicos entra no terceiro dia</h1>
<time datetime="2026-08-01T10:00:00+00:00">01/08/2026</time>
<p>Trabalhadores metalurgicos da fabrica exemplo mantem a greve pelo terceiro dia
consecutivo, exigindo reajuste salarial e melhores condicoes de seguranca no trabalho
para toda a categoria profissional da regiao industrial.</p>
<p>O sindicato local afirma que a paralisacao continua ate que a empresa apresente uma
nova proposta de negociacao coletiva para os trabalhadores da unidade fabril.</p>
</article></body></html>
"""

_ARTIGO_HTML_2 = b"""
<html><body><article>
<h1>Acordo marco global assinado com empresa exemplo</h1>
<time datetime="2026-07-28T09:00:00+00:00">28/07/2026</time>
<p>A federacao sindical internacional assinou um acordo marco global com a empresa
exemplo, estabelecendo padroes minimos de direitos trabalhistas em todas as operacoes
da companhia ao redor do mundo, incluindo liberdade sindical e negociacao coletiva.</p>
<p>O acordo cobre dezenas de milhares de trabalhadores em multiplos paises onde a
empresa opera fabricas e centros de distribuicao.</p>
</article></body></html>
"""


def _seed_fonte(conn: sqlite3.Connection) -> FonteDB:
    repo.upsert_fonte(
        conn,
        slug="industriall-teste",
        url="https://industriall.invalid/",
        publisher="Teste",
        idioma="en",
        tier=3,
        nivel="internacional",
        pais=None,
        cadencia_h=24,
    )
    return next(
        f for f in repo.fontes_ativas_por_tier(conn, tier=3) if f.slug == "industriall-teste"
    )


def test_ingest_adapter_industriall(
    respx_mock: object,
    migrated_conn: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from synditracker.ingest.adapters import industriall as industriall_mod

    monkeypatch.setattr(
        industriall_mod, "_ENDPOINT", "https://industriall.invalid/wp-json/wp/v2/article"
    )
    monkeypatch.setattr(industriall_mod, "_URL_PUBLICA_BASE", "https://industriall.invalid")
    fonte = _seed_fonte(migrated_conn)
    respx_mock.get("https://industriall.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get(
        "https://industriall.invalid/wp-json/wp/v2/article",
        params={"per_page": "20", "page": "1", "orderby": "date", "order": "desc"},
    ).mock(return_value=httpx.Response(200, content=_POSTS_JSON))
    respx_mock.get(
        "https://industriall.invalid/wp-json/wp/v2/article",
        params={"per_page": "20", "page": "2", "orderby": "date", "order": "desc"},
    ).mock(return_value=httpx.Response(200, content=b"[]"))
    respx_mock.get("https://industriall.invalid/greve-metalurgicos-exemplo/").mock(
        return_value=httpx.Response(200, content=_ARTIGO_HTML_1)
    )
    respx_mock.get("https://industriall.invalid/acordo-marco-empresa-exemplo/").mock(
        return_value=httpx.Response(200, content=_ARTIGO_HTML_2)
    )

    plano = PlanoDeColeta.model_validate({"tier": 3, "adapter": "industriall", "limite_paginas": 3})
    with Fetcher(user_agent="teste", respeitar_robots=True, rate_limit_rps=1000.0) as fetcher:
        resultado = ingest_adapter(migrated_conn, fonte, plano, fetcher, raw_base=tmp_path / "raw")

    assert resultado.status == "ok"
    assert resultado.itens_descobertos == 2
    assert resultado.novos == 2

    docs = migrated_conn.execute(
        "SELECT url_canonica, titulo FROM documento ORDER BY id"
    ).fetchall()
    urls = {row["url_canonica"] for row in docs}
    # a URL PÚBLICA reconstruída a partir do slug, não a de admin.* que a API devolve
    assert "https://industriall.invalid/greve-metalurgicos-exemplo/" in urls
    assert all("admin." not in u for u in urls)


def test_adapter_nao_registrado_retorna_erro(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    fonte = _seed_fonte(migrated_conn)
    plano = PlanoDeColeta.model_validate({"tier": 3, "adapter": "nao-existe"})
    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_adapter(migrated_conn, fonte, plano, fetcher, raw_base=tmp_path / "raw")
    assert resultado.status == "erro"
    assert resultado.erro is not None and "nao-existe" in resultado.erro
