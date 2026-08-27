"""Ingestão Tier 1 (RSS/Atom). IMPLEMENTATION_PLAN.md §7 M2.

Camadas de custo crescente por item: usa o conteúdo que o próprio feed já trouxe
(`content:encoded` ou `description`/`summary`) quando é suficiente; só faz uma segunda
requisição HTTP (buscar a página de origem) quando o feed só deu um resumo/stub —
caso do LabourStart, verificado em ago/2026 (ver notas em sources.yaml).

Quando essa segunda requisição acontece, a extração passa pela ESCADA
(`extract/ladder.py`: JSON-LD → meta → trafilatura), não direto pelo trafilatura.
Esse era o buraco de recall mais concreto da coleta: as notas de `labourstart` em
sources.yaml registram ~25-30% de itens sem texto, e parte deles é página de terceiro
que publica `NewsArticle` em JSON-LD — dado limpo, de graça, que o Tier 1 jogava fora
por não usar a mesma escada que Tier 2/3 e a varredura já usavam. Com isso o Tier 1
também passa a gravar `url_normalizada`, `dominio`, `via_extracao` e `html_bruto_path`,
que antes só existiam para documento vindo de listagem — sem `html_bruto_path` o
`reextract` não tinha o que reprocessar num documento de feed.

O conteúdo que vem dentro do próprio feed continua indo pelo trafilatura direto: é
fragmento de HTML, não página — não tem `<head>`, logo não tem JSON-LD nem meta para
a escada ler, e mandá-lo pela escada seria custo sem ganho possível.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import feedparser

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.extract.hashing import content_hash
from synditracker.extract.ladder import extrair as extrair_escada
from synditracker.extract.text import ExtracaoResult, extrair, parece_stub
from synditracker.ingest.fetch import STATUS_SEM_CORPO, Fetcher
from synditracker.ingest.store_raw import arquivar
from synditracker.ingest.urlnorm import canonicalizar, dominio_de

_SEM_TEXTO = ExtracaoResult(texto=None, titulo=None, data_pub=None)

# `charset=` do Content-Type e `encoding=` da declaração XML. A declaração é
# autoritativa para XML (RFC 7303); o cabeçalho ganha dela quando existe.
_CHARSET_HTTP = re.compile(r"charset\s*=\s*[\"']?([\w.:-]+)", re.IGNORECASE)
_ENCODING_XML = re.compile(rb"""<\?xml[^>]*?encoding\s*=\s*["']([\w.:-]+)["']""", re.IGNORECASE)


def _encoding_declarado(corpo: bytes, content_type: str | None) -> str | None:
    if content_type:
        achado = _CHARSET_HTTP.search(content_type)
        if achado:
            return achado.group(1)
    achado_xml = _ENCODING_XML.search(corpo[:512])
    return achado_xml.group(1).decode("ascii", errors="replace") if achado_xml else None


def _para_feedparser(corpo: bytes, content_type: str | None) -> bytes | str:
    """Decodifica o feed HONRANDO a declaração dele, em vez de deixar o `feedparser`
    adivinhar.

    Medido ao vivo em 2026-08-27, no feed árabe do LabourStart (30 itens):

        declaração XML .... encoding="utf-8"
        Content-Type ...... application/xml
        bytes ............. UTF-8 válido, EXCETO por títulos truncados no meio de um
                            caractere multibyte (o próprio LabourStart corta por byte)
        feedparser.parse(bytes) -> encoding='iso-8859-2', título vira 'Ř§Ů„ŘšŘ§Ů...'

    A cadeia é: o `feedparser` tenta UTF-8 estrito, tropeça nos poucos bytes quebrados
    e cai para o `charset_normalizer`, que escolhe um codec de byte único. Codec de byte
    único NUNCA falha — mapeia qualquer byte — então o resultado é texto plausível e
    completamente errado, sem `UnicodeDecodeError`, sem `�`, sem nada que
    `extract/lang.fracao_corrompida` possa medir. Passa a ser um documento em árabe que
    o gazetteer árabe não reconhece, e ninguém fica sabendo.

    É a mesma lição da onda 1 (§1.2, encoding fixo em `extract/ladder.py`), com o sinal
    invertido: lá o defeito era IMPOR um encoding, aqui é ADIVINHAR um. Nos dois casos a
    correção é a mesma — usar o que o documento declara.

    Decodificar com `errors="replace"` é deliberado: os bytes ruins viram `�`, que
    é exatamente o que `fracao_corrompida` conta. Erro visível é melhor que erro
    plausível.

    Sem declaração nenhuma, devolve os bytes crus e o `feedparser` adivinha como antes —
    aí não há o que honrar, e adivinhar é melhor que impor.
    """
    declarado = _encoding_declarado(corpo, content_type)
    if not declarado:
        return corpo
    try:
        return corpo.decode(declarado, errors="replace")
    except LookupError:
        # Codec que o Python não conhece: adivinhar é melhor que estourar.
        return corpo


@dataclass
class IngestFonteResult:
    fonte_slug: str
    status: str  # "ok" | "not_modified" | "erro" | "robots_bloqueado" | "limite_taxa"
    itens_no_feed: int = 0
    novos: int = 0
    duplicados: int = 0
    erros_item: int = 0
    vazios: int = 0  # inserido, mas sem texto extraível — métrica de qualidade do M2
    erro: str | None = None


@dataclass
class _Extraido:
    """O que sabemos do item depois de tentar extrair, seja do fragmento do feed, seja
    da página de origem. `via`/`bruto` só existem no segundo caso — é o que habilita
    arquivar o HTML e registrar por qual degrau da escada o texto veio."""

    texto: str | None
    titulo: str | None
    data_pub: str | None
    via: str | None = None
    bruto: bytes | None = None


def ingest_fonte(
    conn: sqlite3.Connection,
    fonte: FonteDB,
    fetcher: Fetcher,
    *,
    raw_base: Path | None = None,
) -> IngestFonteResult:
    resultado = fetcher.fetch(fonte.url, etag=fonte.etag, last_modified=fonte.last_modified)

    if resultado.status in STATUS_SEM_CORPO:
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

    parsed = feedparser.parse(_para_feedparser(resultado.body, resultado.content_type))
    r = IngestFonteResult(fonte_slug=fonte.slug, status="ok", itens_no_feed=len(parsed.entries))

    for entry in parsed.entries:
        _processar_entry(conn, fonte, fetcher, entry, agora, r, raw_base=raw_base)

    return r


def _processar_entry(
    conn: sqlite3.Connection,
    fonte: FonteDB,
    fetcher: Fetcher,
    entry: Any,
    agora: str,
    r: IngestFonteResult,
    *,
    raw_base: Path | None,
) -> None:
    url_canonica = entry.get("link")
    if not url_canonica:
        r.erros_item += 1
        return

    # Duas chaves de URL, de propósito. `url_canonica` é a que o feed publicou e a que
    # o histórico do banco já tem; `url_normalizada` tira utm_*/AMP/barra final, e é o
    # que impede o MESMO artigo de entrar duas vezes quando o feed o republica com
    # rastreamento diferente — dedup que antes só existia no Tier 2/3.
    url_norm = canonicalizar(url_canonica)
    if repo.documento_existe(conn, fonte_id=fonte.id, url_canonica=url_canonica):
        r.duplicados += 1
        return
    if repo.documento_existe(conn, fonte_id=fonte.id, url_normalizada=url_norm):
        r.duplicados += 1
        return

    raw_html = _conteudo_do_entry(entry)
    do_feed = extrair(raw_html, url_canonica) if raw_html else _SEM_TEXTO
    extraido = _Extraido(texto=do_feed.texto, titulo=do_feed.titulo, data_pub=do_feed.data_pub)

    if parece_stub(do_feed):
        extraido = _buscar_pagina_de_origem(fetcher, url_canonica, extraido)

    conteudo_para_hash = extraido.bruto or (
        raw_html.encode("utf-8") if raw_html else url_canonica.encode("utf-8")
    )
    hash_ = content_hash(conteudo_para_hash)
    if repo.documento_existe(conn, fonte_id=fonte.id, content_hash=hash_):
        r.duplicados += 1
        return

    if not extraido.texto:
        r.vazios += 1

    dominio = dominio_de(url_canonica)
    caminho_bruto: Path | None = None
    if raw_base is not None and extraido.bruto is not None:
        caminho_bruto = arquivar(
            raw_base, dominio, hash_, datetime.fromisoformat(agora), extraido.bruto
        )

    repo.inserir_documento(
        conn,
        fonte_id=fonte.id,
        url_canonica=url_canonica,
        content_hash=hash_,
        titulo=_titulo_do_entry(entry) or extraido.titulo,
        texto=extraido.texto,
        data_pub=_data_pub(entry, extraido),
        idioma=fonte.idioma,
        coletado_em=agora,
        url_normalizada=url_norm,
        dominio=dominio or None,
        via_extracao=extraido.via,
        html_bruto_path=str(caminho_bruto) if caminho_bruto else None,
    )
    r.novos += 1


def _buscar_pagina_de_origem(fetcher: Fetcher, url: str, atual: _Extraido) -> _Extraido:
    """Segunda requisição, só quando o feed deu stub.

    O texto da página só substitui o do feed quando é pelo menos tão longo quanto ele.
    Antes a troca era incondicional, e o caso ruim é real: `trafilatura` roda com
    `favor_recall=True`, então uma página que é quase só navegação devolve algo como
    "menu" — quatro caracteres que apagavam um resumo de verdade que o feed já tinha
    entregue. Texto errado aqui não é cosmético: é o que vai no prompt dos Tiers 1 e 2.

    O caso normal não muda: quando a página REALMENTE é o artigo, o corpo dela é muito
    maior que o stub do feed e ganha, que é o ponto de ter feito a segunda requisição.
    """
    pagina = fetcher.fetch(url)
    if pagina.status != "ok" or not pagina.body:
        return atual

    escada = extrair_escada(pagina.body, url, e_listagem=False)
    if not escada.texto or len(escada.texto) < len(atual.texto or ""):
        return _Extraido(
            texto=atual.texto,
            titulo=atual.titulo or escada.titulo,
            data_pub=atual.data_pub or escada.data_pub,
            bruto=pagina.body,
        )
    return _Extraido(
        texto=escada.texto,
        titulo=escada.titulo or atual.titulo,
        data_pub=escada.data_pub or atual.data_pub,
        via=escada.via if escada.via != "nenhum" else None,
        bruto=pagina.body,
    )


def _titulo_do_entry(entry: Any) -> str | None:
    """O `<title>` do item do feed ganha do título extraído da página.

    O feed é a fonte que sabe qual item é este; a página de origem, não. Num agregador
    como o LabourStart os links vão para sites de terceiros, e o `extract_metadata` do
    trafilatura devolve o nome do VEÍCULO quando a página não marca a manchete de
    forma reconhecível — em ago/2026 um item entrou no banco com título "The Boar"
    (jornal estudantil) no lugar de "Amazon workers in Coventry: A case study for
    resisting digital surveillance", que era exatamente o que o feed já trazia. Título
    errado não é só cosmético: ele vai no prompt dos Tiers 1 e 2.
    """
    titulo = entry.get("title")
    if not titulo:
        return None
    limpo = " ".join(str(titulo).split())
    return limpo or None


def _conteudo_do_entry(entry: Any) -> str | None:
    content = entry.get("content")
    if content:
        valor = content[0].get("value")
        if valor:
            return str(valor)
    summary = entry.get("summary")
    return str(summary) if summary else None


def _data_pub(entry: Any, extraido: _Extraido) -> str | None:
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
