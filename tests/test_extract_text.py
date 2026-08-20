from __future__ import annotations

from pathlib import Path

import feedparser

from synditracker.extract.text import ExtracaoResult, extrair, parece_stub

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_extrai_conteudo_real_do_uni_sem_rodape_wordpress() -> None:
    data = (FIXTURES_DIR / "uni_sample.xml").read_bytes()
    entry = feedparser.parse(data).entries[0]
    html = entry.content[0]["value"]

    resultado = extrair(html, entry.link)

    assert resultado.texto is not None
    assert "appeared first on" not in resultado.texto
    assert "Magna Carta" in resultado.texto


def test_remove_rodape_wordpress_generico() -> None:
    html = (
        "<p>Conteudo real da noticia com bastante texto substantivo para nao ser cortado "
        "pelo extrator padrao de boilerplate, garantindo uma frase completa e informativa "
        "sobre a acao sindical relatada aqui.</p>"
        "<p>The post <a href='https://x.org'>Titulo</a> appeared first on "
        "<a href='https://x.org'>Site</a>.</p>"
    )
    resultado = extrair(html, "https://exemplo.org/x")
    assert resultado.texto is not None
    assert "appeared first on" not in resultado.texto
    assert "Conteudo real da noticia" in resultado.texto


def test_extrai_metadados_de_pagina_completa() -> None:
    html = (
        "<html><head><title>Titulo da pagina</title>"
        '<meta property="article:published_time" content="2026-06-19">'
        "</head><body><article><p>Corpo do artigo com texto suficiente para nao ser "
        "descartado pelo detector de boilerplate padrao do extrator.</p></article>"
        "</body></html>"
    )
    resultado = extrair(html, "https://exemplo.org/pagina")
    assert resultado.titulo == "Titulo da pagina"
    assert resultado.data_pub == "2026-06-19"


def test_parece_stub_para_texto_ausente_ou_curto() -> None:
    assert parece_stub(ExtracaoResult(texto=None, titulo=None, data_pub=None))
    assert parece_stub(ExtracaoResult(texto="muito curto", titulo=None, data_pub=None))


def test_parece_stub_falso_para_texto_longo() -> None:
    longo = "Texto de artigo real. " * 30
    assert not parece_stub(ExtracaoResult(texto=longo, titulo=None, data_pub=None))
