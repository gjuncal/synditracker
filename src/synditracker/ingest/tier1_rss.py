"""Ingestão Tier 1 (RSS/Atom). IMPLEMENTATION_PLAN.md §7 M2.

Camadas de custo crescente por item: usa o conteúdo que o próprio feed já trouxe
(`content:encoded` ou `description`/`summary`) quando é suficiente; só faz uma segunda
requisição HTTP (buscar a página de origem) quando o feed só deu um resumo/stub —
caso do LabourStart, verificado em ago/2026 (ver notas em sources.yaml).
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import feedparser

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.extract.hashing import content_hash
from synditracker.extract.text import ExtracaoResult, extrair, parece_stub
from synditracker.ingest.fetch import Fetcher

_SEM_TEXTO = ExtracaoResult(texto=None, titulo=None, data_pub=None)


@dataclass
class IngestFonteResult:
    fonte_slug: str
    status: str  # "ok" | "not_modified" | "erro" | "robots_bloqueado"
    itens_no_feed: int = 0
    novos: int = 0
    duplicados: int = 0
    erros_item: int = 0
    vazios: int = 0  # inserido, mas sem texto extraível — métrica de qualidade do M2
    erro: str | None = None


def ingest_fonte(conn: sqlite3.Connection, fonte: FonteDB, fetcher: Fetcher) -> IngestFonteResult:
    resultado = fetcher.fetch(fonte.url, etag=fonte.etag, last_modified=fonte.last_modified)

    if resultado.status in ("not_modified", "erro", "robots_bloqueado"):
        return IngestFonteResult(
            fonte_slug=fonte.slug, status=resultado.status, erro=resultado.erro
        )

    assert resultado.body is not None
    agora = datetime.now(UTC).isoformat()
    repo.atualizar_cache_fonte(
        conn,
        fonte.id,
        etag=resultado.etag,
        last_modified=resultado.last_modified,
        ultimo_fetch=agora,
    )

    parsed = feedparser.parse(resultado.body)
    r = IngestFonteResult(fonte_slug=fonte.slug, status="ok", itens_no_feed=len(parsed.entries))

    for entry in parsed.entries:
        _processar_entry(conn, fonte, fetcher, entry, agora, r)

    return r


def _processar_entry(
    conn: sqlite3.Connection,
    fonte: FonteDB,
    fetcher: Fetcher,
    entry: Any,
    agora: str,
    r: IngestFonteResult,
) -> None:
    url_canonica = entry.get("link")
    if not url_canonica:
        r.erros_item += 1
        return
    if repo.documento_existe(conn, fonte_id=fonte.id, url_canonica=url_canonica):
        r.duplicados += 1
        return

    raw_html = _conteudo_do_entry(entry)
    extraido = extrair(raw_html, url_canonica) if raw_html else _SEM_TEXTO

    if parece_stub(extraido):
        pagina = fetcher.fetch(url_canonica)
        if pagina.status == "ok" and pagina.body:
            raw_html = pagina.body.decode("utf-8", errors="replace")
            extraido = extrair(raw_html, url_canonica)

    conteudo_para_hash = raw_html if raw_html else url_canonica
    hash_ = content_hash(conteudo_para_hash.encode("utf-8"))
    if repo.documento_existe(conn, fonte_id=fonte.id, content_hash=hash_):
        r.duplicados += 1
        return

    if not extraido.texto:
        r.vazios += 1

    repo.inserir_documento(
        conn,
        fonte_id=fonte.id,
        url_canonica=url_canonica,
        content_hash=hash_,
        titulo=extraido.titulo or entry.get("title"),
        texto=extraido.texto,
        data_pub=_data_pub(entry, extraido),
        idioma=fonte.idioma,
        coletado_em=agora,
    )
    r.novos += 1


def _conteudo_do_entry(entry: Any) -> str | None:
    content = entry.get("content")
    if content:
        valor = content[0].get("value")
        if valor:
            return str(valor)
    summary = entry.get("summary")
    return str(summary) if summary else None


def _data_pub(entry: Any, extraido: ExtracaoResult) -> str | None:
    parsed_time = entry.get("published_parsed")
    if parsed_time:
        return datetime(
            parsed_time.tm_year,
            parsed_time.tm_mon,
            parsed_time.tm_mday,
            parsed_time.tm_hour,
            parsed_time.tm_min,
            parsed_time.tm_sec,
            tzinfo=UTC,
        ).isoformat()
    return extraido.data_pub
