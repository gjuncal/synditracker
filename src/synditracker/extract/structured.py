"""Extração via structured data (JSON-LD, OpenGraph/meta). IMPLEMENTACAO_DESCOBERTA.md §5.3/§6.1.

Medido contra 5 domínios sindicais reais nesta sessão (2026-08-05): JSON-LD cobre 1 de 5
(UNI Global). É um atalho valioso, não a camada principal — extract/ladder.py trata assim,
caindo para indução de wrapper (M2.8)/trafilatura no caso comum.

Achado que mudou o desenho: `article:published_time` na home do IndustriALL trazia 2019
(data do SITE, não do artigo — a página é uma listagem). `de_meta()` por isso nunca aceita
data quando `e_listagem=True`.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from lxml.html import HtmlElement

_TIPOS_ARTIGO = ("Article", "NewsArticle", "BlogPosting", "Report")


@dataclass(frozen=True)
class ExtracaoEstruturada:
    titulo: str | None
    data_pub: str | None
    texto: str | None
    autor: str | None
    via: Literal["jsonld", "meta"]


def _nos_relevantes(dado: object) -> Iterator[dict[str, object]]:
    """schema.org aceita objeto único, lista de objetos, ou `{"@graph": [...]}`."""
    itens = dado if isinstance(dado, list) else [dado]
    for item in itens:
        if not isinstance(item, dict):
            continue
        grafo = item.get("@graph")
        candidatos = grafo if isinstance(grafo, list) else [item]
        for no in candidatos:
            if isinstance(no, dict) and no.get("@type") in _TIPOS_ARTIGO:
                yield no


def _autor_de(autor: object) -> str | None:
    if isinstance(autor, dict):
        nome = autor.get("name")
        return str(nome) if nome else None
    if isinstance(autor, list) and autor and isinstance(autor[0], dict):
        nome = autor[0].get("name")
        return str(nome) if nome else None
    if isinstance(autor, str):
        return autor
    return None


def de_jsonld(doc: HtmlElement) -> ExtracaoEstruturada | None:
    for script in doc.xpath('//script[@type="application/ld+json"]'):
        conteudo = script.text_content()
        if not conteudo or not conteudo.strip():
            continue
        try:
            dado = json.loads(conteudo)
        except (json.JSONDecodeError, TypeError):
            continue
        for no in _nos_relevantes(dado):
            titulo = no.get("headline") or no.get("name")
            if not titulo:
                continue
            data_pub = no.get("datePublished")
            corpo = no.get("articleBody")
            return ExtracaoEstruturada(
                titulo=str(titulo),
                data_pub=str(data_pub) if data_pub else None,
                texto=str(corpo) if corpo else None,
                autor=_autor_de(no.get("author")),
                via="jsonld",
            )
    return None


def _primeiro(doc: HtmlElement, xpath: str) -> str | None:
    valores = doc.xpath(xpath)
    if not valores:
        return None
    texto = str(valores[0]).strip()
    return texto or None


def de_meta(doc: HtmlElement, *, e_listagem: bool) -> ExtracaoEstruturada | None:
    """Completa título/autor a partir de OpenGraph. NUNCA aceita data quando
    `e_listagem=True` — medido: meta de data em página de listagem é a data do site."""
    titulo = _primeiro(doc, '//meta[@property="og:title"]/@content')
    data_pub = None
    if not e_listagem:
        data_pub = _primeiro(
            doc, '//meta[@property="article:published_time"]/@content'
        ) or _primeiro(doc, '//meta[@name="date"]/@content')
    if titulo is None and data_pub is None:
        return None
    return ExtracaoEstruturada(titulo=titulo, data_pub=data_pub, texto=None, autor=None, via="meta")


def parece_listagem(doc: HtmlElement, *, filtro_url: str | None = None) -> bool:
    """Detector barato usado tanto pela sondagem de fonte quanto pela escada de
    extração. Medido nesta sessão: `<article>` + `<time datetime>` em proporção ~1:1
    (ver.di 10/10, ITF 4/4) é sinal confiável de listagem — bem mais barato que heurística
    de contagem de link."""
    artigos = doc.xpath("//article")
    tempos = doc.xpath("//time[@datetime]")
    return len(artigos) >= 3 and len(tempos) >= len(artigos) * 0.7
