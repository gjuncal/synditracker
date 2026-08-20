"""Tela 5 — Saúde das fontes: taxa de extração vazia, último fetch, funil por tier.
IMPLEMENTATION_PLAN.md §7 M7.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from synditracker.db import repo
from synditracker.review.deps import get_conn, get_templates

router = APIRouter()


@router.get("/fontes", response_class=HTMLResponse)
def fontes(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    return get_templates(request).TemplateResponse(
        request,
        "fontes.html",
        {"saude": repo.saude_fontes(conn), "funil": repo.funil_geral(conn)},
    )
