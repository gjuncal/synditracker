"""Modalidade Lateral — 1 salto no grafo de links de documentos que já pontuaram
positivo. PRECOLETA.md §4B. Nunca 2 saltos — mesma disciplina de profundidade que
`ingest/tier2_listing.py` aplica à listagem: é onde a precisão desaba se relaxada.
"""

from __future__ import annotations

from urllib.parse import urljoin

from lxml import html as lxml_html

from synditracker.ingest.urlnorm import dominio_de


def extrair_links_saida(html: bytes, url_base: str) -> list[str]:
    """Links que saem do domínio de origem — a modalidade lateral existe para
    descobrir domínio NOVO; permanecer no mesmo domínio é trabalho da modalidade
    vertical (vertical.py), não desta."""
    try:
        doc = lxml_html.fromstring(html)
    except Exception:  # noqa: BLE001 — HTML malformado não deve derrubar a varredura
        return []

    dominio_origem = dominio_de(url_base)
    vistos: set[str] = set()
    resultado: list[str] = []
    for href in doc.xpath("//a/@href"):
        href_str = str(href).strip()
        if not href_str or href_str.startswith(("#", "javascript:", "mailto:")):
            continue
        absoluto = urljoin(url_base, href_str)
        if dominio_de(absoluto) == dominio_origem or not dominio_de(absoluto):
            continue
        if absoluto not in vistos:
            vistos.add(absoluto)
            resultado.append(absoluto)
    return resultado
