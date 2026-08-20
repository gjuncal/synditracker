"""IMPLEMENTACAO_DESCOBERTA.md §5.4/§9 — invariantes testáveis: nunca segue link dentro
de item (profundidade 1), nunca lê mais que limite_paginas, filtro_url obrigatório
(garantido em models.py), robots bloqueado para sem tocar itens, 2ª rodada ~0 novos."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import httpx
import pytest

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier2_listing import ingest_listagem
from synditracker.models import PlanoDeColeta

_LISTAGEM_HTML = b"""
<html><body>
<ul>
<li><a href="/noticias/greve-1">Greve 1</a></li>
<li><a href="/noticias/greve-2">Greve 2</a></li>
<li><a href="/sobre">Sobre nos (fora do filtro)</a></li>
</ul>
</body></html>
"""

def _item_html(numero: int) -> bytes:
    return f"""
<html><head>
<meta property="og:title" content="Greve geral na fabrica {numero}">
</head><body>
<article>
<h1>Greve geral na fabrica {numero}</h1>
<time datetime="2026-08-01T00:00:00+00:00">01/08/2026</time>
<p>Trabalhadores da fabrica numero {numero} entraram em greve geral nesta segunda-feira,
exigindo reajuste salarial e melhores condicoes de trabalho para toda a categoria
profissional envolvida na producao industrial da regiao metropolitana.</p>
<p>Esta e a segunda greve do ano na unidade {numero}, apos meses de negociacao frustrada
entre o sindicato e a direcao da empresa sobre a proposta de reajuste anual.</p>
<p><a href="/noticias/greve-relacionada-nao-deve-ser-seguida">Leia tambem: outra materia</a></p>
</article>
</body></html>
""".encode()


_ITEM_HTML = _item_html(0)


def _seed_fonte(conn: sqlite3.Connection, *, slug: str = "teste-t2") -> FonteDB:
    repo.upsert_fonte(
        conn,
        slug=slug,
        url="https://exemplo.org/noticias/",
        publisher="Teste",
        idioma="pt",
        tier=2,
        nivel="nacional",
        pais="BR",
        cadencia_h=24,
    )
    return next(f for f in repo.fontes_ativas_por_tier(conn, tier=2) if f.slug == slug)


def _plano(**overrides: object) -> PlanoDeColeta:
    base = dict(
        tier=2,
        descoberta="listagem",
        url="https://exemplo.org/noticias/",
        filtro_url=r"^https://exemplo\.org/noticias/",
        limite_paginas=3,
        janela_dias=3650,
    )
    base.update(overrides)
    return PlanoDeColeta.model_validate(base)


def test_respeita_profundidade_1_nao_segue_link_dentro_de_item(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    fonte = _seed_fonte(migrated_conn)
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/noticias/").mock(
        return_value=httpx.Response(200, content=_LISTAGEM_HTML)
    )
    respx_mock.get("https://exemplo.org/noticias/greve-1").mock(
        return_value=httpx.Response(200, content=_ITEM_HTML)
    )
    respx_mock.get("https://exemplo.org/noticias/greve-2").mock(
        return_value=httpx.Response(200, content=_item_html(2))
    )
    rota_relacionada = respx_mock.get(
        "https://exemplo.org/noticias/greve-relacionada-nao-deve-ser-seguida"
    ).mock(return_value=httpx.Response(200, content=_item_html(99)))

    with Fetcher(user_agent="teste", respeitar_robots=True, rate_limit_rps=1000.0) as fetcher:
        resultado = ingest_listagem(
            migrated_conn, fonte, _plano(), fetcher, raw_base=tmp_path / "raw"
        )

    assert resultado.novos == 2
    assert not rota_relacionada.called  # o link DENTRO do item nunca é buscado


def test_filtro_url_descarta_link_fora_do_padrao(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    fonte = _seed_fonte(migrated_conn)
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/noticias/").mock(
        return_value=httpx.Response(200, content=_LISTAGEM_HTML)
    )
    respx_mock.get("https://exemplo.org/noticias/greve-1").mock(
        return_value=httpx.Response(200, content=_ITEM_HTML)
    )
    respx_mock.get("https://exemplo.org/noticias/greve-2").mock(
        return_value=httpx.Response(200, content=_item_html(2))
    )
    rota_sobre = respx_mock.get("https://exemplo.org/sobre").mock(
        return_value=httpx.Response(200, content=b"<html><body>Sobre</body></html>")
    )

    with Fetcher(user_agent="teste", respeitar_robots=True, rate_limit_rps=1000.0) as fetcher:
        resultado = ingest_listagem(
            migrated_conn, fonte, _plano(), fetcher, raw_base=tmp_path / "raw"
        )

    assert resultado.fora_do_filtro == 1
    assert not rota_sobre.called


def test_robots_bloqueado_nao_busca_nenhum_item(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    fonte = _seed_fonte(migrated_conn)
    respx_mock.get("https://exemplo.org/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    rota_item = respx_mock.get("https://exemplo.org/noticias/greve-1").mock(
        return_value=httpx.Response(200, content=_ITEM_HTML)
    )

    with Fetcher(user_agent="teste", respeitar_robots=True, rate_limit_rps=1000.0) as fetcher:
        resultado = ingest_listagem(
            migrated_conn, fonte, _plano(), fetcher, raw_base=tmp_path / "raw"
        )

    assert resultado.status == "robots_bloqueado"
    assert not rota_item.called


def test_segunda_rodada_nao_traz_documentos_novos(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """GET condicional + dedup por url_normalizada — a 2ª execução não deve inserir
    nada, mesmo sem suporte a ETag no fixture (dedup por URL já resolve)."""
    fonte = _seed_fonte(migrated_conn)
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/noticias/").mock(
        return_value=httpx.Response(200, content=_LISTAGEM_HTML)
    )
    respx_mock.get("https://exemplo.org/noticias/greve-1").mock(
        return_value=httpx.Response(200, content=_ITEM_HTML)
    )
    respx_mock.get("https://exemplo.org/noticias/greve-2").mock(
        return_value=httpx.Response(200, content=_item_html(2))
    )

    with Fetcher(user_agent="teste", respeitar_robots=True, rate_limit_rps=1000.0) as fetcher:
        primeira = ingest_listagem(
            migrated_conn, fonte, _plano(), fetcher, raw_base=tmp_path / "raw"
        )
        fonte_atualizada = next(
            f for f in repo.fontes_ativas_por_tier(migrated_conn, tier=2) if f.slug == fonte.slug
        )
        segunda = ingest_listagem(
            migrated_conn, fonte_atualizada, _plano(), fetcher, raw_base=tmp_path / "raw"
        )

    assert primeira.novos == 2
    assert segunda.novos == 0
    assert segunda.duplicados == 2


def test_limite_paginas_e_respeitado(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    fonte = _seed_fonte(migrated_conn)
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))

    pagina_html = (
        b'<html><body><a rel="next" href="/noticias/pagina/{n}">proxima</a></body></html>'
    )
    for i in range(1, 11):
        respx_mock.get(f"https://exemplo.org/noticias/pagina/{i}").mock(
            return_value=httpx.Response(
                200, content=pagina_html.replace(b"{n}", str(i + 1).encode())
            )
        )
    respx_mock.get("https://exemplo.org/noticias/").mock(
        return_value=httpx.Response(
            200, content=pagina_html.replace(b"{n}", b"1")
        )
    )

    plano = _plano(paginacao="link_rel_next", limite_paginas=3)
    with Fetcher(user_agent="teste", respeitar_robots=True, rate_limit_rps=1000.0) as fetcher:
        resultado = ingest_listagem(migrated_conn, fonte, plano, fetcher, raw_base=tmp_path / "raw")

    assert resultado.paginas_lidas == 3


def test_plano_tier2_sem_filtro_url_e_invalido() -> None:
    with pytest.raises(ValueError, match="filtro_url"):
        PlanoDeColeta.model_validate({"tier": 2, "url": "https://exemplo.org/noticias/"})
