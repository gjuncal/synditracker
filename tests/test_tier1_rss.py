"""Testes de integração da ingestão Tier 1, com fixtures congelados dos feeds reais
(UNI Global, ITF, LabourStart — ver tests/fixtures/ e as notas em config/sindical/sources.yaml)
e HTTP inteiramente mockado via respx. Nenhum destes testes toca a rede."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier1_rss import ingest_fonte

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _seed_fonte(conn: sqlite3.Connection, *, slug: str, url: str, idioma: str = "en") -> FonteDB:
    repo.upsert_fonte(
        conn,
        slug=slug,
        url=url,
        publisher="Teste",
        idioma=idioma,
        tier=1,
        nivel="internacional",
        pais=None,
        cadencia_h=6,
    )
    return next(f for f in repo.fontes_ativas_por_tier(conn, tier=1) if f.slug == slug)


def test_uni_usa_conteudo_do_feed_sem_segunda_requisicao(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="uni-teste", url="https://feed.teste.invalid/uni")
    corpo = (FIXTURES_DIR / "uni_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    # Só a URL do feed está mockada (além do robots.txt do próprio host). Se o código
    # tentasse buscar a página do artigo (uniglobalunion.org, que está dentro do fixture
    # mas não mockada aqui), o respx levantaria erro de rota não coberta — provando que
    # o content:encoded já bastou.
    respx_mock.get("https://feed.teste.invalid/uni").mock(
        return_value=httpx.Response(200, content=corpo, headers={"etag": '"v1"'})
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 2
    assert resultado.novos == 2
    assert resultado.vazios == 0


def test_itf_extrai_do_description_sem_segunda_requisicao(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="itf-teste", url="https://feed.teste.invalid/itf")
    corpo = (FIXTURES_DIR / "itf_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/itf").mock(
        return_value=httpx.Response(200, content=corpo)
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 2
    assert resultado.novos == 2
    assert resultado.vazios == 0


def _artigo_html(assunto: str) -> bytes:
    paragrafo = f"Trabalhadores organizaram uma acao relacionada a {assunto}. " * 8
    return f"<html><body><article><p>{paragrafo}</p></article></body></html>".encode()


def test_labourstart_busca_pagina_quando_feed_so_tem_stub(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """Replica o achado real de ago/2026 (ver sources.yaml): o feed do LabourStart só dá um
    stub por item; a página de origem precisa ser buscada — e uma delas (buzzsprout.com)
    bloqueia via robots.txt, exatamente como acontece com o feed real."""
    fonte = _seed_fonte(migrated_conn, slug="labourstart-teste", url="https://feed.teste.invalid/ls")
    corpo = (FIXTURES_DIR / "labourstart_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ls").mock(
        return_value=httpx.Response(200, content=corpo)
    )

    respx_mock.get("https://www.buzzsprout.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    for host in ("www.industriall-union.org", "theconversation.com", "uniglobalunion.org"):
        respx_mock.get(f"https://{host}/robots.txt").mock(return_value=httpx.Response(404))

    respx_mock.get(
        "https://www.industriall-union.org/mineworkers-ratify-mining-safety-convention"
    ).mock(
        return_value=httpx.Response(200, content=_artigo_html("saude e seguranca na mineracao"))
    )
    respx_mock.get(
        "https://theconversation.com/after-a-decade-leading-the-actu-what-is-the-legacy-of-"
        "sally-mcmanus-and-michele-oneil-288492"
    ).mock(
        return_value=httpx.Response(200, content=_artigo_html("lideranca sindical na Australia"))
    )
    respx_mock.get(
        "https://uniglobalunion.org/news/amazon-workers-in-italy-win-first-national-agreement-"
        "in-any-country/"
    ).mock(
        return_value=httpx.Response(200, content=_artigo_html("acordo com trabalhadores da Amazon"))
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 4
    assert resultado.novos == 4
    assert resultado.vazios == 1, "só o item do buzzsprout, bloqueado por robots.txt"

    bloqueado = migrated_conn.execute(
        "SELECT titulo, texto FROM documento WHERE url_canonica LIKE '%buzzsprout%'"
    ).fetchone()
    assert bloqueado["texto"] is None
    assert "Taiwan" in bloqueado["titulo"]  # titulo sobrevive mesmo sem corpo

    italia = migrated_conn.execute(
        "SELECT texto FROM documento WHERE url_canonica LIKE '%amazon-workers-in-italy%'"
    ).fetchone()
    assert italia["texto"] and "Amazon" in italia["texto"]


def test_segunda_rodada_not_modified_nao_gera_documentos_novos(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="uni-teste", url="https://feed.teste.invalid/uni2")
    corpo = (FIXTURES_DIR / "uni_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/uni2").mock(
        return_value=httpx.Response(200, content=corpo, headers={"etag": '"v1"'})
    )

    with Fetcher(user_agent="teste") as fetcher:
        primeira = ingest_fonte(migrated_conn, fonte, fetcher)
        assert primeira.novos == 2

        fonte_atualizada = next(
            f for f in repo.fontes_ativas_por_tier(migrated_conn, tier=1) if f.slug == "uni-teste"
        )
        assert fonte_atualizada.etag == '"v1"'

        respx_mock.get("https://feed.teste.invalid/uni2").mock(return_value=httpx.Response(304))
        segunda = ingest_fonte(migrated_conn, fonte_atualizada, fetcher)

    assert segunda.status == "not_modified"
    assert segunda.novos == 0


def test_dedup_por_url_mesmo_sem_get_condicional(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """Critério de aceite do M2: rodar duas vezes seguidas gera ~0 documentos novos —
    mesmo se o servidor não honrar o ETag e devolver 200 de novo com os mesmos itens."""
    fonte = _seed_fonte(migrated_conn, slug="itf-teste2", url="https://feed.teste.invalid/itf2")
    corpo = (FIXTURES_DIR / "itf_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/itf2").mock(
        return_value=httpx.Response(200, content=corpo)
    )

    with Fetcher(user_agent="teste") as fetcher:
        primeira = ingest_fonte(migrated_conn, fonte, fetcher)
        segunda = ingest_fonte(migrated_conn, fonte, fetcher)

    assert primeira.novos == 2
    assert segunda.novos == 0
    assert segunda.duplicados == 2


def test_feed_vazio_nao_quebra(respx_mock: object, migrated_conn: sqlite3.Connection) -> None:
    """Replica o achado real do labourstart-pt: feed existe (200) mas 0 bytes agora."""
    fonte = _seed_fonte(
        migrated_conn, slug="labourstart-pt-teste", url="https://feed.teste.invalid/pt"
    )
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/pt").mock(
        return_value=httpx.Response(200, content=b"")
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 0
    assert resultado.novos == 0
