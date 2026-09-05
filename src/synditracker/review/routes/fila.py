"""Tela 1 — Fila de revisão, ordenada por (confiança × impacto). IMPLEMENTATION_PLAN.md
§7 M7."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from synditracker.db import repo
from synditracker.review.deps import get_conn, get_templates

router = APIRouter()


@router.get("/fila", response_class=HTMLResponse)
def fila(
    request: Request,
    estagio: str = "todos",
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    eventos = repo.fila_eventos(conn) if estagio in ("todos", "eventos") else []
    campanhas = repo.fila_campanhas(conn) if estagio in ("todos", "campanhas") else []
    qa = repo.fila_qa(conn) if estagio in ("todos", "qa") else []
    funil = repo.funil_geral(conn)
    return get_templates(request).TemplateResponse(
        request,
        "fila.html",
        {
            "eventos": eventos,
            "campanhas": campanhas,
            "qa": qa,
            "funil": funil,
            "estagio": estagio,
        },
    )
