"""Ingestão Tier 2 (sitemap/listagem HTML). IMPLEMENTACAO_DESCOBERTA.md §5.4.

Um intérprete de `PlanoDeColeta`, não código por site. Cinco restrições impedem o
crawler acidental (PRECOLETA.md §3.2): profundidade 1 (lê a listagem, busca itens, NUNCA
segue link dentro de item), `filtro_url` obrigatório (garantido em models.py,
`PlanoDeColeta._exigencias_por_tier`), `limite_paginas` com teto, `janela_dias` para
coleta corrente vs. `--desde` explícito para backfill, e robots/rate-limit herdados do
`Fetcher` — nada disso é reimplementado aqui.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Protocol
from urllib.parse import urljoin, urlparse, urlunparse

from lxml import html as lxml_html

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.extract.hashing import content_hash
from synditracker.extract.ladder import extrair
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.store_raw import arquivar
from synditracker.ingest.urlnorm import canonicalizar, dominio_de
from synditracker.models import PlanoDeColeta


class AcumuladorDescoberta(Protocol):
    """Contrato mínimo que `processar_item_descoberto` precisa do acumulador de
    resultado — permite reuso entre Tier 2 (`ResultadoTier2`) e Tier 3
    (`ingest/tier3_adapter.py`) sem os dois compartilharem uma dataclass só por
    conveniência de tipo."""

    fora_do_filtro: int
    duplicados: int
    erros_item: int
    fora_da_janela: int
    vazios: int
    novos: int


@dataclass
class ResultadoTier2:
    fonte_slug: str
    status: str  # "ok" | "not_modified" | "erro" | "robots_bloqueado"
    itens_na_listagem: int = 0
    novos: int = 0
    duplicados: int = 0
    fora_do_filtro: int = 0
    fora_da_janela: int = 0
    erros_item: int = 0
    vazios: int = 0
    paginas_lidas: int = 0
    erro: str | None = None


def ingest_listagem(
    conn: sqlite3.Connection,
    fonte: FonteDB,
    plano: PlanoDeColeta,
    fetcher: Fetcher,
    *,
    raw_base: Path,
    varredura_id: int | None = None,
    desde: date | None = None,
) -> ResultadoTier2:
    if plano.url is None:
        return ResultadoTier2(
            fonte_slug=fonte.slug, status="erro", erro="plano sem url de listagem"
        )
    padrao_filtro = re.compile(plano.filtro_url) if plano.filtro_url else None

    r = ResultadoTier2(fonte_slug=fonte.slug, status="ok")
    url_pagina: str | None = str(plano.url)
    pagina_atual = 0

    while url_pagina and pagina_atual < plano.limite_paginas:
        resultado_fetch = fetcher.fetch(
            url_pagina,
            etag=fonte.etag if pagina_atual == 0 else None,
            last_modified=fonte.last_modified if pagina_atual == 0 else None,
        )
        if pagina_atual == 0 and resultado_fetch.status in (
            "not_modified",
            "erro",
            "robots_bloqueado",
        ):
            return ResultadoTier2(
                fonte_slug=fonte.slug, status=resultado_fetch.status, erro=resultado_fetch.erro
            )
        if resultado_fetch.status != "ok" or resultado_fetch.body is None:
            # páginas de paginação além da 1ª: parar silenciosamente é a política certa —
            # é fim de paginação, não uma falha da fonte.
            break

        r.paginas_lidas += 1
        if pagina_atual == 0:
            agora = datetime.now(UTC).isoformat()
            repo.atualizar_cache_fonte(
                conn,
                fonte.id,
                etag=resultado_fetch.etag,
                last_modified=resultado_fetch.last_modified,
                ultimo_fetch=agora,
            )

        doc_listagem = None
        with contextlib.suppress(Exception):  # listagem malformada não deve derrubar o run
            doc_listagem = lxml_html.fromstring(resultado_fetch.body)

        if doc_listagem is not None:
            links = _extrair_links(doc_listagem, url_pagina)
            r.itens_na_listagem += len(links)
            for link in links:
                processar_item_descoberto(
                    conn,
                    fonte,
                    fetcher,
                    link,
                    padrao_filtro,
                    raw_base=raw_base,
                    varredura_id=varredura_id,
                    janela_dias=plano.janela_dias,
                    desde=desde,
                    r=r,
                )
            url_pagina = _proxima_pagina(doc_listagem, url_pagina, plano, pagina_atual)
        else:
            url_pagina = None
        pagina_atual += 1

    return r


def _extrair_links(doc: lxml_html.HtmlElement, url_base: str) -> list[str]:
    """Só links de item — profundidade 1: esta função só olha a listagem, nunca abre um
    item para achar mais links (isso seria profundidade 2, proibido)."""
    vistos: set[str] = set()
    resultado: list[str] = []
    for href in doc.xpath("//a/@href"):
        href_str = str(href).strip()
        if not href_str or href_str.startswith(("#", "javascript:", "mailto:")):
            continue
        absoluto = urljoin(url_base, href_str)
        if absoluto not in vistos:
            vistos.add(absoluto)
            resultado.append(absoluto)
    return resultado


def processar_item_descoberto(
    conn: sqlite3.Connection,
    fonte: FonteDB,
    fetcher: Fetcher,
    url_item: str,
    padrao_filtro: re.Pattern[str] | None,
    *,
    raw_base: Path,
    varredura_id: int | None,
    janela_dias: int,
    desde: date | None,
    r: AcumuladorDescoberta,
) -> None:
    if padrao_filtro is not None and not padrao_filtro.search(url_item):
        r.fora_do_filtro += 1
        return

    url_norm = canonicalizar(url_item)
    if repo.documento_existe(conn, fonte_id=fonte.id, url_normalizada=url_norm):
        r.duplicados += 1
        return

    resultado_item = fetcher.fetch(url_item)
    if resultado_item.status != "ok" or resultado_item.body is None:
        r.erros_item += 1
        return

    corpo = resultado_item.body
    hash_ = content_hash(corpo)
    if repo.documento_existe(conn, fonte_id=fonte.id, content_hash=hash_):
        r.duplicados += 1
        return

    dominio = dominio_de(url_item)
    agora = datetime.now(UTC)
    caminho_bruto = arquivar(raw_base, dominio, hash_, agora, corpo)

    extraido = extrair(corpo, url_item, e_listagem=False)

    if extraido.data_pub:
        data_evento = _parse_data(extraido.data_pub)
        janela_inicio = desde or (date.today() - timedelta(days=janela_dias))
        if data_evento is not None and data_evento < janela_inicio:
            r.fora_da_janela += 1
            return

    if not extraido.texto:
        r.vazios += 1

    repo.inserir_documento(
        conn,
        fonte_id=fonte.id,
        url_canonica=url_item,
        content_hash=hash_,
        titulo=extraido.titulo,
        texto=extraido.texto,
        data_pub=extraido.data_pub,
        idioma=fonte.idioma,
        coletado_em=agora.isoformat(),
        url_normalizada=url_norm,
        dominio=dominio,
        varredura_id=varredura_id,
        via_extracao=extraido.via if extraido.via != "nenhum" else None,
        html_bruto_path=str(caminho_bruto),
    )
    r.novos += 1


def _parse_data(valor: str) -> date | None:
    try:
        return date.fromisoformat(valor[:10])
    except ValueError:
        return None


def _proxima_pagina(
    doc: lxml_html.HtmlElement, url_atual: str, plano: PlanoDeColeta, pagina_atual: int
) -> str | None:
    if plano.paginacao == "nenhuma":
        return None
    if plano.paginacao == "link_rel_next":
        candidatos = doc.xpath('//link[@rel="next"]/@href') or doc.xpath('//a[@rel="next"]/@href')
        if not candidatos:
            return None
        return urljoin(url_atual, str(candidatos[0]))
    if plano.paginacao == "query_param":
        partes = urlparse(url_atual)
        query = dict(par.split("=", 1) for par in partes.query.split("&") if "=" in par)
        query["page"] = str(pagina_atual + 2)
        nova_query = "&".join(f"{k}={v}" for k, v in query.items())
        return urlunparse(partes._replace(query=nova_query))
    if plano.paginacao == "path":
        partes = urlparse(url_atual)
        base_path = re.sub(r"/page/\d+/?$", "", partes.path).rstrip("/")
        novo_path = f"{base_path}/page/{pagina_atual + 2}/"
        return urlunparse(partes._replace(path=novo_path))
    return None
