"""Escada de extração com custo crescente. IMPLEMENTACAO_DESCOBERTA.md §6.1.

Medido contra 5 domínios sindicais reais nesta sessão (2026-08-05, tests/fixtures/discovery/):
JSON-LD cobre 1/5 (UNI Global) — é atalho, não caso geral. `itemprop` = 0/5 em todos —
microdata está morto na prática, não há camada para isso aqui.

`por_seletor()` (indução de wrapper) é da M2.8, GATEADA (PRECOLETA.md, decisão travada
#9) até existir ~4 execuções semanais reais de varredura — sem elas não há página
suficiente para induzir nem validar seletor. Fica como no-op aqui de propósito: o
contrato de `extrair()` já reserva o degrau, então M2.8 entra depois sem mudar quem
chama esta função.

Escopo desta implementação: a "camada 5 — LLM" do documento de especificação é decisão
de quem CHAMA extrair() (o mesmo padrão de fetch.py vs. tier1_rss.py — extração bruta
não sabe de tiers/chaves de API/auditoria). `via="nenhum"` é o sinal para o chamador
tratar como hoje trata `parece_stub()`/documento vazio.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from typing import Literal

from lxml import html as lxml_html
from lxml.html import HtmlElement

from synditracker.extract.structured import ExtracaoEstruturada, de_jsonld, de_meta
from synditracker.extract.text import TEXTO_MINIMO_PARA_CONSIDERAR_ARTIGO
from synditracker.extract.text import extrair as extrair_trafilatura
from synditracker.ingest.urlnorm import dominio_de

Via = Literal["jsonld", "meta", "seletor", "trafilatura", "nenhum"]

# Estimativa conservadora do custo médio (~2k tokens in + ~500 out) de uma chamada de
# triagem/extração evitada — usada só para acumular `varredura.tokens_economizados`
# (IMPLEMENTACAO_DESCOBERTA.md §6.1: "é a métrica que prova que a memória funciona").
CUSTO_LLM_MEDIO_TOKENS = 2_600


@dataclass(frozen=True)
class ResultadoEscada:
    titulo: str | None
    data_pub: str | None
    texto: str | None
    via: Via
    tokens_economizados: int


def por_seletor(
    doc: HtmlElement, dominio: str, conn: sqlite3.Connection | None
) -> ResultadoEscada | None:
    """Placeholder até M2.8 existir — ver docstring do módulo."""
    return None


def extrair(
    html: bytes, url: str, *, conn: sqlite3.Connection | None = None, e_listagem: bool = False
) -> ResultadoEscada:
    doc: HtmlElement | None
    try:
        doc = lxml_html.fromstring(html)
    except Exception:  # noqa: BLE001 — HTML malformado cai para trafilatura, não derruba
        doc = None

    parcial: ExtracaoEstruturada | None = None
    if doc is not None:
        estruturado = de_jsonld(doc)
        if estruturado is not None and estruturado.titulo and estruturado.texto:
            return ResultadoEscada(
                titulo=estruturado.titulo,
                data_pub=estruturado.data_pub,
                texto=estruturado.texto,
                via="jsonld",
                tokens_economizados=CUSTO_LLM_MEDIO_TOKENS,
            )

        parcial = de_meta(doc, e_listagem=e_listagem)

        seletor = por_seletor(doc, dominio_de(url), conn)
        if seletor is not None:
            return seletor

    # Bytes CRUS, não `decode("utf-8", errors="replace")`. O trafilatura lê a declaração
    # de charset do próprio documento; decodificar antes com encoding fixo destrói essa
    # informação e, com ela, o texto inteiro de qualquer página em encoding legado —
    # windows-1256 (árabe), GB2312/Big5 (chinês), windows-1251 (cirílico), Shift-JIS.
    # Medido em 2026-08-26: numa página real em windows-1256, 81 caracteres árabes
    # sobreviviam de 4.493. O `lxml.fromstring` no topo desta função sempre recebeu
    # bytes e sempre leu o charset certo — só este degrau estava quebrado.
    trafilatura_result = extrair_trafilatura(html, url)

    titulo_meta = parcial.titulo if parcial else None
    data_pub_meta = parcial.data_pub if parcial else None

    if (
        trafilatura_result.texto
        and len(trafilatura_result.texto) >= TEXTO_MINIMO_PARA_CONSIDERAR_ARTIGO
    ):
        return ResultadoEscada(
            titulo=trafilatura_result.titulo or titulo_meta,
            data_pub=trafilatura_result.data_pub or data_pub_meta,
            texto=trafilatura_result.texto,
            via="trafilatura",
            tokens_economizados=CUSTO_LLM_MEDIO_TOKENS,
        )

    return ResultadoEscada(
        titulo=trafilatura_result.titulo or titulo_meta,
        data_pub=trafilatura_result.data_pub or data_pub_meta,
        texto=trafilatura_result.texto,
        via="nenhum",
        tokens_economizados=0,
    )
