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


MIN_ARTIGOS_LISTAGEM = 3


def parece_listagem(doc: HtmlElement, *, filtro_url: str | None = None) -> bool:
    """Detector barato usado pela sondagem de fonte, pela escada de extração e pela
    varredura. `<article>` + sinal de item independente.

    A versão original exigia `<time datetime>` em ~70% dos `<article>` — medido em
    ver.di (10/10) e ITF (4/4), os dois sites que usam a tag semântica. **A exigência
    estava errada e a primeira varredura real provou** (2026-08-27): a página de busca do
    IndustriALL tem **10 `<article>` e ZERO `<time datetime>`** (a data é texto puro,
    "27 August, 2026"), então o detector disse "não é listagem", a varredura tratou a
    página inteira como UM artigo, e o trafilatura concatenou 10 notícias diferentes num
    texto só. O Sorter transformou isso em **um** evento com países `AM,DE,TR` — três
    ações sindicais sem relação nenhuma fundidas numa. É a decisão travada nº 2
    (`Evento ≠ Documento`) sendo violada de dentro para fora.

    Os dois erros possíveis não custam a mesma coisa, e é isso que decide o desenho:

    - **falso NEGATIVO** (listagem lida como artigo) → N eventos alheios viram um só.
      Corrompe o dado e nada no pipeline detecta;
    - **falso POSITIVO** (artigo lido como listagem) → a varredura segue os links da
      página em vez de ingeri-la. Perde um documento, ganha os de saída. Barato.

    Por isso o segundo sinal virou disjunção: `<time datetime>` **ou** cada artigo
    carregando o próprio link para uma URL distinta — que é, afinal, o que uma listagem
    literalmente é. O caso do ITF (1 artigo principal + 3 relacionados) continua dando
    True, limitação conhecida e aceita desde a versão anterior.
    """
    artigos = doc.xpath("//article")
    if len(artigos) < MIN_ARTIGOS_LISTAGEM:
        return False
    tempos = doc.xpath("//time[@datetime]")
    if len(tempos) >= len(artigos) * 0.7:
        return True
    return sum(1 for artigo in artigos if _e_item_independente(artigo)) >= MIN_ARTIGOS_LISTAGEM


def _e_item_independente(artigo: HtmlElement) -> bool:
    """Um `<article>` que tem título PRÓPRIO ou link PRÓPRIO é um item de uma lista, não
    uma seção do texto corrente.

    O link pode estar dentro **ou por fora**: o IndustriALL envolve cada `<article>` num
    `<a>` (`<a href=...><article>…</article></a>`), então procurar só descendente devolve
    lista vazia — foi o que fez a primeira tentativa de correção continuar dizendo "não é
    listagem". Só a hierarquia imediata é consultada: um `<a>` a dez níveis acima é o
    menu do site, não o link do item."""
    if artigo.xpath(".//h1|.//h2|.//h3"):
        return True
    for ancestral in list(artigo.iterancestors())[:2]:
        if ancestral.tag == "a" and str(ancestral.get("href") or "").strip():
            return True
    return any(
        str(href).strip() and not str(href).strip().startswith(("#", "javascript:", "mailto:"))
        for href in artigo.xpath(".//a/@href")
    )
