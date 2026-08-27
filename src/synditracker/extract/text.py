"""Extração de texto limpo via trafilatura.

Idioma NÃO é detectado aqui. Decisão do M2: cada fonte Tier 1 registrada é
monolíngue por construção (LabourStart, por exemplo, publica um feed por idioma —
ver config/sindical/sources.yaml), então `documento.idioma` vem de `fonte.idioma`,
não de detecção automática. Detecção real só passa a valer a pena quando entrar uma
fonte de fato multilíngue (ex.: agregador único misturando idiomas).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import trafilatura

# Rodapé padrão do WordPress em feeds com content:encoded truncado por plugin de resumo
# (ex.: UNI Global). Não é boilerplate de página — é texto solto dentro do próprio
# fragmento, então o removedor de boilerplate do trafilatura não pega; removido à mão.
_WORDPRESS_BOILERPLATE = re.compile(
    r"\s*The post .+? appeared first on .+?\.\s*$", re.IGNORECASE | re.DOTALL
)

TEXTO_MINIMO_PARA_CONSIDERAR_ARTIGO = 300  # chars; abaixo disso, tratar como stub


@dataclass(frozen=True)
class ExtracaoResult:
    texto: str | None
    titulo: str | None
    data_pub: str | None


def extrair(html: str | bytes, url: str) -> ExtracaoResult:
    """Aceita `bytes` além de `str`, e PREFERE bytes quando quem chama os tem.

    O trafilatura faz detecção de encoding quando recebe bytes — lê a declaração de
    charset do próprio documento. Decodificar antes, com um encoding fixo, joga essa
    informação fora: medido em 2026-08-26 numa página real declarando `windows-1256`,
    `decode("utf-8", errors="replace")` deixava 81 dos 4.493 caracteres árabes e
    59,9% do texto virava U+FFFD. Com os bytes, 0%.

    Fragmento de feed (Tier 1) continua entrando como `str` — ali não há documento
    nem declaração de charset, o feedparser já resolveu isso.
    """
    texto = trafilatura.extract(html, url=url, favor_recall=True)
    if texto:
        texto = _WORDPRESS_BOILERPLATE.sub("", texto).strip() or None

    metadata = trafilatura.extract_metadata(html, default_url=url)
    titulo = metadata.title if metadata else None
    data_pub = metadata.date if metadata else None

    return ExtracaoResult(texto=texto, titulo=titulo, data_pub=data_pub)


def parece_stub(resultado: ExtracaoResult) -> bool:
    """True quando o texto extraído é curto demais para ser o corpo de um artigo —
    sinal de que o feed só deu um resumo/stub e a página de origem precisa ser buscada."""
    return not resultado.texto or len(resultado.texto) < TEXTO_MINIMO_PARA_CONSIDERAR_ARTIGO
