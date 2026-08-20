"""Ingestão Tier 3 (adaptador por site). IMPLEMENTACAO_DESCOBERTA.md §5, §7.3.

O adaptador resolve a DESCOBERTA de itens (`Adaptador.listar`); a busca/dedup/extração/
arquivamento de cada item reusa `tier2_listing.processar_item_descoberto` — mesma lógica,
independente de a lista de URLs ter vindo de uma listagem HTML ou de uma API JSON.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from synditracker.db.repo import FonteDB
from synditracker.ingest.adapters import obter
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier2_listing import processar_item_descoberto
from synditracker.models import PlanoDeColeta


@dataclass
class ResultadoTier3:
    fonte_slug: str
    status: str
    itens_descobertos: int = 0
    novos: int = 0
    duplicados: int = 0
    fora_do_filtro: int = 0
    fora_da_janela: int = 0
    erros_item: int = 0
    vazios: int = 0
    erro: str | None = None


def ingest_adapter(
    conn: sqlite3.Connection,
    fonte: FonteDB,
    plano: PlanoDeColeta,
    fetcher: Fetcher,
    *,
    raw_base: Path,
    varredura_id: int | None = None,
    desde: date | None = None,
) -> ResultadoTier3:
    if not plano.adapter:
        return ResultadoTier3(fonte_slug=fonte.slug, status="erro", erro="plano sem adapter")
    adaptador = obter(plano.adapter)
    if adaptador is None:
        return ResultadoTier3(
            fonte_slug=fonte.slug, status="erro", erro=f"adapter '{plano.adapter}' não registrado"
        )

    try:
        itens = adaptador.listar(fetcher, plano)
    except Exception as exc:  # noqa: BLE001 — adaptador de terceiro não deve derrubar o run
        return ResultadoTier3(fonte_slug=fonte.slug, status="erro", erro=str(exc))

    r = ResultadoTier3(fonte_slug=fonte.slug, status="ok", itens_descobertos=len(itens))
    for item in itens:
        processar_item_descoberto(
            conn,
            fonte,
            fetcher,
            item.url,
            None,  # adaptador já devolve URLs de item reais — sem filtro adicional
            raw_base=raw_base,
            varredura_id=varredura_id,
            janela_dias=plano.janela_dias,
            desde=desde,
            r=r,
        )
    return r
