"""Tela 5 — Saúde das fontes + adicionar fonte. IMPLEMENTATION_PLAN.md §7 M7 (saúde);
plano de UI web fase 6 (formulário de adição).

Adicionar fonte cobre só Tier 1 (RSS/Atom) — é o caso comum (4 das 5 fontes
cadastradas hoje são RSS) e o único onde "testar antes de salvar" é barato: um fetch,
um `feedparser.parse`, sem precisar de adaptador por site. Fontes Tier 2/3 continuam
exigindo edição de `sources.yaml` — documentado no template, não escondido.

Fontes adicionadas por aqui vivem só no banco (mesmo padrão de
`upsert_fonte_descoberta`, já usado pela varredura) — nunca em `sources.yaml`, que
continua sendo o registro curado versionado. Isso é dito na tela, não por baixo do pano.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

import feedparser
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from synditracker.db import repo
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.registry import RegistryError, load_sources
from synditracker.review.deps import get_conn, get_templates
from synditracker.settings import Settings

router = APIRouter()


@router.get("/fontes", response_class=HTMLResponse)
def fontes(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    return get_templates(request).TemplateResponse(
        request,
        "fontes.html",
        {"saude": repo.saude_fontes(conn), "funil": repo.funil_geral(conn)},
    )


@dataclass(frozen=True)
class TesteFonteResultado:
    ok: bool
    mensagem: str
    titulos: list[str] = field(default_factory=list)


def _user_agent(settings: Settings) -> str:
    try:
        return load_sources(settings.sources_path).defaults.user_agent
    except RegistryError:
        return "SyndiTracker/0.1 (+ver .env.example)"


def _testar_rss(url: str, user_agent: str) -> TesteFonteResultado:
    if not url:
        return TesteFonteResultado(ok=False, mensagem="Cole a URL do feed antes de testar.")
    with Fetcher(user_agent=user_agent) as fetcher:
        r = fetcher.fetch(url)
    if r.status == "robots_bloqueado":
        return TesteFonteResultado(
            ok=False, mensagem="Este site não autoriza leitura automática (robots.txt)."
        )
    if r.status != "ok" or not r.body:
        return TesteFonteResultado(
            ok=False, mensagem=f"Não consegui buscar essa URL ({r.erro or r.status})."
        )
    parsed = feedparser.parse(r.body)
    if not parsed.entries:
        return TesteFonteResultado(
            ok=False,
            mensagem="A URL respondeu, mas não parece ser um feed RSS/Atom "
            "(nenhum item encontrado).",
        )
    titulos = [str(e.get("title") or "(sem título)") for e in parsed.entries[:3]]
    n = len(parsed.entries)
    palavra_item = "item" if n == 1 else "itens"
    sufixo_verbo = "" if n == 1 else "s"
    return TesteFonteResultado(
        ok=True, mensagem=f"{n} {palavra_item} encontrado{sufixo_verbo}.",
        titulos=titulos,
    )


@router.post("/fontes/testar", response_class=HTMLResponse)
def testar_fonte(request: Request, url: str = Form("")) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    resultado = _testar_rss(url.strip(), _user_agent(settings))
    return get_templates(request).TemplateResponse(
        request, "partials/_teste_fonte_resultado.html", {"r": resultado}
    )


@router.post("/fontes/adicionar")
def adicionar_fonte(
    request: Request,
    slug: str = Form(...),
    url: str = Form(...),
    publisher: str = Form(...),
    idioma: str = Form("en"),
    cadencia_h: int = Form(6),
    conn: sqlite3.Connection = Depends(get_conn),
) -> RedirectResponse:
    slug_normalizado = slug.strip().lower().replace(" ", "-")
    if slug_normalizado and url.strip() and publisher.strip():
        repo.upsert_fonte(
            conn, slug=slug_normalizado, url=url.strip(), publisher=publisher.strip(),
            idioma=idioma, tier=1, nivel=None, pais=None,
            cadencia_h=max(1, cadencia_h), ativa=True,
        )
    return RedirectResponse(url="/fontes", status_code=303)
