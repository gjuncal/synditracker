"""Modalidade Vertical — fundo em domínios que já rendem. PRECOLETA.md §4A.

Não inventa URL do nada: infere um PADRÃO de caminho a partir de uma URL que já rendeu
documento relevante (ex.: `/noticias/2025/11/artigo` -> `/noticias/{yyyy}/{mm}/`), para
`discover/sweep.py` registrar como alvo próprio na fronteira via
`frontier.registrar_alvo`. É o "reaproveitando caminhos" pedido explicitamente — uma
única porta de escrita na fronteira, então este módulo só calcula, nunca grava.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

_PADRAO_DATA = re.compile(r"/(\d{4})/(\d{2})/")


def inferir_padrao_caminho(url_que_rendeu: str) -> str | None:
    partes = urlsplit(url_que_rendeu)
    match = _PADRAO_DATA.search(partes.path)
    if match is None:
        return None
    prefixo = partes.path[: match.start() + 1]
    return f"{prefixo}{{yyyy}}/{{mm}}/"


def montar_url_arquivo(dominio: str, padrao: str, *, ano: int, mes: int) -> str:
    caminho = padrao.replace("{yyyy}", f"{ano:04d}").replace("{mm}", f"{mes:02d}")
    return f"https://{dominio}{caminho}"
