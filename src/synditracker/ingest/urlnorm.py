"""Canonicalização de URL. IMPLEMENTACAO_DESCOBERTA.md §5.1.

RSS não precisava disso — o Tier 1 usa a URL exatamente como o feed a publica, e cada
item aparece uma vez. Listagem HTML (Tier 2) precisa: o mesmo artigo reaparece em
variantes (`?utm_source=`, `/amp/`, barra final, id de sessão) que `content_hash` sozinho
não resolve, porque o HTML de duas variantes raramente é byte-idêntico.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from lxml import html as _lxml_html

PARAMS_RASTREIO = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "utm_id",
        "fbclid",
        "gclid",
        "gbraid",
        "wbraid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "ref",
        "referrer",
        "source",
        "src",
        "igshid",
        "spm",
        "_ga",
    }
)

_PORTAS_DEFAULT = {"http": "80", "https": "443"}


def dominio_de(url: str) -> str:
    """Host sem `www.`, em minúsculas — chave usada pela fronteira e pela reputação."""
    host = urlsplit(url).hostname or ""
    host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    return host


def _remover_amp(path: str) -> str:
    if path.endswith("/amp/"):
        return path[: -len("amp/")]
    if path.endswith("/amp"):
        return path[: -len("/amp")]
    return path


def _normalizar_barra(path: str) -> str:
    if len(path) > 1 and path.endswith("/"):
        return path.rstrip("/")
    return path or "/"


def _canonical_link_same_host(html: bytes, url_original: str) -> str | None:
    """`<link rel="canonical">` só é aceito quando aponta para o MESMO host. Canonical
    cross-host é comum em site espelhado/sindicado, e segui-lo funde documentos de
    fontes diferentes — quebra a decisão travada nº 2 (Evento ≠ Documento)."""
    try:
        doc = _lxml_html.fromstring(html)
    except Exception:  # noqa: BLE001 — HTML malformado não deve derrubar a normalização
        return None
    hrefs = doc.xpath('//link[@rel="canonical"]/@href')
    if not hrefs:
        return None
    href = str(hrefs[0]).strip()
    if not href:
        return None
    href_absoluto = urljoin(url_original, href)
    if dominio_de(href_absoluto) != dominio_de(url_original):
        return None
    return href_absoluto


def canonicalizar(url: str, *, html: bytes | None = None) -> str:
    if html:
        canonical = _canonical_link_same_host(html, url)
        if canonical:
            url = canonical

    partes = urlsplit(url)
    scheme = partes.scheme.lower() or "https"
    netloc = (partes.hostname or "").lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    if partes.port and str(partes.port) != _PORTAS_DEFAULT.get(scheme):
        netloc = f"{netloc}:{partes.port}"

    todos_pares = parse_qsl(partes.query, keep_blank_values=True)
    query_pairs = [(k, v) for k, v in todos_pares if k not in PARAMS_RASTREIO]
    query_pairs.sort()
    query = urlencode(query_pairs)

    path = _normalizar_barra(_remover_amp(partes.path))

    return urlunsplit((scheme, netloc, path, query, ""))
