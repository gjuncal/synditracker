"""Ajuda — glossário do método (permanece) e o que fazer quando algo trava.
Conteúdo estático, sem consulta ao banco. Plano de UI web, fase 5.
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from synditracker.review.deps import get_templates

router = APIRouter()


@router.get("/ajuda", response_class=HTMLResponse)
def ajuda(request: Request) -> HTMLResponse:
    return get_templates(request).TemplateResponse(request, "ajuda.html", {})
