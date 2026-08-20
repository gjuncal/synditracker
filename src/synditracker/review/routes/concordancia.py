"""Tela 4 — Concordância: α de Krippendorff quando houver ≥2 codificadores, com a
variante e a fórmula visíveis na tela. IMPLEMENTATION_PLAN.md §7 M7.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from synditracker.coding import agreement
from synditracker.db import repo
from synditracker.review.deps import get_conn, get_templates

router = APIRouter()


@router.get("/concordancia", response_class=HTMLResponse)
def concordancia(
    request: Request, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    codebook = request.app.state.codebook
    variante = codebook.confiabilidade.metrica_alpha.get("variante", "soft_match")

    resultado_a = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="A", unidade="evento"), camada="A"
    )
    resultado_b = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="B", unidade="evento"),
        camada="B",
        variante=variante,
    )
    resultado_c = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="C", unidade="campanha"),
        camada="C",
        variante=variante,
    )

    return get_templates(request).TemplateResponse(
        request,
        "concordancia.html",
        {
            "resultado_a": resultado_a,
            "resultado_b": resultado_b,
            "resultado_c": resultado_c,
            "variante": variante,
            "codificadores": repo.listar_codificadores(conn),
        },
    )
