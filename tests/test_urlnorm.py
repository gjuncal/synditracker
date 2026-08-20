"""IMPLEMENTACAO_DESCOBERTA.md §5.1 / §9 — tabela de pares e as duas armadilhas
específicas medidas: canonical cross-host deve ser ignorado; idempotência."""

from __future__ import annotations

import pytest

from synditracker.ingest.urlnorm import canonicalizar, dominio_de

PARES = [
    ("HTTPS://Exemplo.ORG/Noticia", "https://exemplo.org/Noticia"),
    ("https://www.exemplo.org/noticia", "https://exemplo.org/noticia"),
    ("https://exemplo.org/noticia/", "https://exemplo.org/noticia"),
    ("https://exemplo.org/", "https://exemplo.org/"),
    ("https://exemplo.org", "https://exemplo.org/"),
    (
        "https://exemplo.org/noticia?utm_source=twitter&utm_medium=social",
        "https://exemplo.org/noticia",
    ),
    ("https://exemplo.org/noticia?fbclid=abc123", "https://exemplo.org/noticia"),
    ("https://exemplo.org/noticia?ref=homepage", "https://exemplo.org/noticia"),
    ("https://exemplo.org/noticia#secao-2", "https://exemplo.org/noticia"),
    ("https://exemplo.org/noticia/amp/", "https://exemplo.org/noticia"),
    ("https://exemplo.org/noticia/amp", "https://exemplo.org/noticia"),
    (
        "https://exemplo.org/noticia?b=2&a=1",
        "https://exemplo.org/noticia?a=1&b=2",
    ),
    (
        "https://exemplo.org/noticia?id=42&utm_source=x",
        "https://exemplo.org/noticia?id=42",
    ),
    ("https://exemplo.org:443/noticia", "https://exemplo.org/noticia"),
    ("http://exemplo.org:80/noticia", "http://exemplo.org/noticia"),
]


@pytest.mark.parametrize("entrada,esperado", PARES)
def test_pares_de_canonicalizacao(entrada: str, esperado: str) -> None:
    assert canonicalizar(entrada) == esperado


@pytest.mark.parametrize("entrada,_esperado", PARES)
def test_idempotencia(entrada: str, _esperado: str) -> None:
    uma_vez = canonicalizar(entrada)
    duas_vezes = canonicalizar(uma_vez)
    assert uma_vez == duas_vezes


def test_canonical_same_host_e_seguido() -> None:
    html = b'<html><head><link rel="canonical" href="https://exemplo.org/noticia-real"></head></html>'
    resultado = canonicalizar("https://exemplo.org/noticia?utm_source=x", html=html)
    assert resultado == "https://exemplo.org/noticia-real"


def test_canonical_cross_host_e_ignorado() -> None:
    """Armadilha medida: canonical apontando para outro host é comum em site espelhado.
    Segui-lo funde documentos de fontes distintas — quebra Evento != Documento."""
    html = (
        b'<html><head><link rel="canonical" href="https://outrositelegal.com/copia"></head>'
        b"</html>"
    )
    resultado = canonicalizar("https://exemplo.org/noticia", html=html)
    assert resultado == "https://exemplo.org/noticia"


def test_canonical_relativo_e_resolvido_no_mesmo_host() -> None:
    html = b'<html><head><link rel="canonical" href="/noticia-canonica/"></head></html>'
    resultado = canonicalizar("https://exemplo.org/noticia?x=1", html=html)
    assert resultado == "https://exemplo.org/noticia-canonica"


def test_html_sem_canonical_usa_url_normal() -> None:
    html = b"<html><head></head><body>sem link canonical</body></html>"
    resultado = canonicalizar("https://exemplo.org/noticia?utm_source=x", html=html)
    assert resultado == "https://exemplo.org/noticia"


def test_dominio_de_remove_www_e_minusculiza() -> None:
    assert dominio_de("https://WWW.Exemplo.ORG/x") == "exemplo.org"
    assert dominio_de("https://exemplo.org/x") == "exemplo.org"
