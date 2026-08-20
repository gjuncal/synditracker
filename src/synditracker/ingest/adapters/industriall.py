"""Adaptador IndustriALL. IMPLEMENTACAO_DESCOBERTA.md §5, §7.3.

Laudo de endpoints testados nesta sessão (2026-08-05), antes de aceitar qualquer coisa
que exigisse JS — regra dura "JSON antes de JS, sempre":

    /api/news                          -> 200, text/html (não é API real)
    /jsonapi/node/article               -> 200, text/html (não é API real)
    /search.json?sort=latest            -> 200, text/html (não é API real)
    /wp-json/wp/v2/posts                -> 200, application/json, MAS lista vazia
                                            (custom post type "post" não é usado)
    /wp-json/                           -> 200, application/json — enumeração completa
                                            de rotas revelou /wp/v2/article

    /wp-json/wp/v2/article?per_page=3   -> 200, application/json, 3 itens REAIS, com
                                            title/date/content/link/slug E as taxonomias
                                            estruturadas companies/sectors/regions/issues/
                                            article_tags — o mesmo tipo de metadado que o
                                            DESIGN.md §3 registrou como "de graça" no ITF.

O campo `link` da API aponta para `admin.industriall-union.org` (domínio de
staging/preview) — a URL pública é reconstruída a partir do `slug`, verificada
retornando 200 nesta sessão.

`requer_js = False`: o endpoint JSON resolve o caso inteiro. Playwright nunca chega a
ser necessário aqui, que é exatamente o comportamento que a regra "JSON antes de JS"
existe para produzir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from synditracker.ingest.adapters import ItemDescoberto
from synditracker.ingest.fetch import Fetcher
from synditracker.models import PlanoDeColeta

_ENDPOINT = "https://www.industriall-union.org/wp-json/wp/v2/article"
_URL_PUBLICA_BASE = "https://www.industriall-union.org"
_TAG_HTML = re.compile(r"<[^>]+>")


def _strip_tags(html: str) -> str:
    return _TAG_HTML.sub("", html).strip()


@dataclass(frozen=True)
class _AdaptadorIndustriALL:
    slug: str = "industriall"
    requer_js: bool = False

    def listar(self, fetcher: Fetcher, plano: PlanoDeColeta) -> list[ItemDescoberto]:
        itens: list[ItemDescoberto] = []
        pagina = 1
        while pagina <= plano.limite_paginas:
            url = f"{_ENDPOINT}?per_page=20&page={pagina}&orderby=date&order=desc"
            resultado = fetcher.fetch(url)
            if resultado.status != "ok" or resultado.body is None:
                break
            dados = _parse_json(resultado.body)
            if not dados:
                break
            for item in dados:
                url_publica = _url_publica(item)
                if url_publica is None:
                    continue
                titulo_obj = item.get("title")
                titulo_dict = titulo_obj if isinstance(titulo_obj, dict) else {}
                titulo = _strip_tags(str(titulo_dict.get("rendered", "")))
                data_pub_obj = item.get("date")
                data_pub = str(data_pub_obj) if data_pub_obj is not None else None
                itens.append(
                    ItemDescoberto(url=url_publica, titulo=titulo or None, data_pub=data_pub)
                )
            pagina += 1
        return itens


def _parse_json(body: bytes) -> list[dict[str, object]]:
    import json

    try:
        dados = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return []
    return dados if isinstance(dados, list) else []


def _url_publica(item: dict[str, object]) -> str | None:
    slug = item.get("slug")
    if not slug or not isinstance(slug, str):
        return None
    return f"{_URL_PUBLICA_BASE}/{slug}/"


ADAPTADOR = _AdaptadorIndustriALL()
