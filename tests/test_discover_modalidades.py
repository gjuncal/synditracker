"""discover/vertical.py e discover/lateral.py — inferência de padrão de caminho e
extração de links de saída para domínio novo (1 salto)."""

from __future__ import annotations

from synditracker.discover.lateral import extrair_links_saida
from synditracker.discover.vertical import inferir_padrao_caminho, montar_url_arquivo


def test_infere_padrao_de_url_com_ano_mes() -> None:
    padrao = inferir_padrao_caminho("https://exemplo.org/noticias/2025/11/greve-armazem")
    assert padrao == "/noticias/{yyyy}/{mm}/"


def test_infere_padrao_none_sem_data_no_caminho() -> None:
    assert inferir_padrao_caminho("https://exemplo.org/sobre-nos") is None


def test_montar_url_arquivo() -> None:
    url = montar_url_arquivo("exemplo.org", "/noticias/{yyyy}/{mm}/", ano=2026, mes=3)
    assert url == "https://exemplo.org/noticias/2026/03/"


_HTML_COM_LINKS = b"""
<html><body>
<a href="https://exemplo.org/outra-noticia">mesmo dominio</a>
<a href="https://parceiro.org/artigo">outro dominio</a>
<a href="/relativo">relativo mesmo dominio</a>
<a href="#ancora">ancora</a>
<a href="javascript:void(0)">js</a>
</body></html>
"""


def test_lateral_so_pega_links_de_outro_dominio() -> None:
    links = extrair_links_saida(_HTML_COM_LINKS, "https://exemplo.org/noticia")
    assert links == ["https://parceiro.org/artigo"]


def test_lateral_html_malformado_nao_derruba() -> None:
    assert extrair_links_saida(b"<<<nao e html", "https://exemplo.org/x") == []


def test_lateral_sem_links_externos() -> None:
    html = b'<html><body><a href="/interno">interno</a></body></html>'
    assert extrair_links_saida(html, "https://exemplo.org/x") == []
