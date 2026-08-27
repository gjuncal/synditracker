"""Modalidade Lateral — 1 salto no grafo de links de documentos que já pontuaram
positivo. PRECOLETA.md §4B. Nunca 2 saltos — mesma disciplina de profundidade que
`ingest/tier2_listing.py` aplica à listagem: é onde a precisão desaba se relaxada.
"""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

from lxml import html as lxml_html

from synditracker.ingest.urlnorm import dominio_de

# Domínios que NUNCA valem um alvo da fronteira. Não é lista de "sites ruins" — é lista
# de coisas que não são veículo de notícia e que aparecem em quase todo rodapé: rede
# social, plataforma de vídeo, encurtador, CDN, loja de app, infraestrutura.
#
# Sem isto, a modalidade lateral encheria a fronteira de facebook.com e youtube.com na
# primeira varredura, e cada um desses alvos gastaria fetch para sempre. Vale lembrar
# que rede social também esbarra na restrição dura de LGPD do projeto: não raspar perfil
# individual de trabalhador.
DOMINIOS_IGNORADOS: frozenset[str] = frozenset(
    {
        "facebook.com", "instagram.com", "twitter.com", "x.com", "threads.net",
        "linkedin.com", "tiktok.com", "pinterest.com", "reddit.com", "tumblr.com",
        "youtube.com", "youtu.be", "vimeo.com", "dailymotion.com", "twitch.tv",
        "whatsapp.com", "t.me", "telegram.me", "bsky.app", "mastodon.social",
        "bit.ly", "tinyurl.com", "ow.ly", "buff.ly", "goo.gl", "t.co",
        "google.com", "gstatic.com", "googleapis.com", "doubleclick.net",
        "apple.com", "apps.apple.com", "play.google.com", "microsoft.com",
        "cloudflare.com", "amazonaws.com", "akamaized.net", "wp.com", "gravatar.com",
        "paypal.com", "eventbrite.com", "mailchimp.com", "surveymonkey.com",
        "creativecommons.org", "w3.org", "adobe.com",
    }
)


# Extensões que a varredura não sabe processar: a escada de extração espera HTML, e um
# alvo apontando para binário gasta fetch e nunca rende documento.
#
# Filtro por EXTENSÃO, não por domínio, e a diferença importa: a primeira execução ao
# vivo (2026-08-26) registrou `storage.courtlistener.com/.../gov.uscourts...pdf` como
# alvo lateral. Banir `courtlistener.com` seria errado — é fonte legítima para as queixas
# institucionais que o projeto rastreia (PCN da OCDE, OIT); o que não serve é o PDF cru.
EXTENSOES_IGNORADAS: frozenset[str] = frozenset(
    {
        ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".ods",
        ".zip", ".rar", ".gz", ".tar", ".7z",
        ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".bmp", ".tif",
        ".mp3", ".mp4", ".avi", ".mov", ".wav", ".ogg", ".webm", ".m4a",
        ".css", ".js", ".json", ".xml", ".rss", ".atom", ".ics", ".exe", ".dmg",
    }
)


def vale_como_alvo(dominio: str) -> bool:
    """False para domínio de infraestrutura ou rede social — inclusive subdomínio
    (`m.facebook.com`; `www.` já vem removido por `dominio_de`)."""
    if not dominio:
        return False
    return not any(
        dominio == ignorado or dominio.endswith("." + ignorado)
        for ignorado in DOMINIOS_IGNORADOS
    )


def vale_como_link(url: str) -> bool:
    """False para link que aponta para binário. Complementa `vale_como_alvo`: um decide
    pelo domínio, o outro pelo que a URL promete entregar."""
    caminho = urlsplit(url).path.lower()
    return not any(caminho.endswith(ext) for ext in EXTENSOES_IGNORADAS)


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
