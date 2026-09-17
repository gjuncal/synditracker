"""Tela 3 — Campanha: eventos candidatos, evidência de coordenação, toggle
`e_transnacional` (só aqui), Camada C. IMPLEMENTATION_PLAN.md §7 M7.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from synditracker.db import repo
from synditracker.review.deps import agora, get_conn, get_templates

router = APIRouter()


def _campanha_contexto(conn: sqlite3.Connection, campanha_id: int) -> dict[str, Any] | None:
    campanha = repo.obter_campanha(conn, campanha_id)
    if campanha is None:
        return None
    return {
        "campanha": campanha,
        "eventos": repo.eventos_de_campanha(conn, campanha_id),
        "camada_c": repo.codificacoes_de_campanha(conn, campanha_id, camada="C"),
        "avaliacoes_c": repo.avaliacoes_pra(conn, campanha_id=campanha_id, camada="C"),
    }


@router.get("/campanhas/{campanha_id}", response_class=HTMLResponse)
def campanha_detalhe(
    request: Request, campanha_id: int, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    ctx = _campanha_contexto(conn, campanha_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Campanha não encontrada")
    return get_templates(request).TemplateResponse(request, "campanha.html", ctx)


@router.post("/campanhas/{campanha_id}/ratificar")
def campanha_ratificar(
    request: Request,
    campanha_id: int,
    acao: str = Form(...),
    e_transnacional: str | None = Form(None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> RedirectResponse:
    if repo.obter_campanha(conn, campanha_id) is None:
        raise HTTPException(status_code=404, detail="Campanha não encontrada")
    status_novo = "ratificado" if acao == "ratificar" else "rejeitado"
    valor_transnacional = (e_transnacional == "on") if status_novo == "ratificado" else None
    repo.ratificar_campanha(
        conn, campanha_id, status=status_novo, e_transnacional=valor_transnacional
    )
    return RedirectResponse(url="/fila", status_code=303)


@router.post("/campanhas/{campanha_id}/eventos/{evento_id}/toggle", response_class=HTMLResponse)
def campanha_evento_toggle(
    request: Request,
    campanha_id: int,
    evento_id: int,
    ratificado: str | None = Form(None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    repo.ratificar_campanha_evento(conn, campanha_id, evento_id, ratificado=ratificado == "on")
    eventos = repo.eventos_de_campanha(conn, campanha_id)
    return get_templates(request).TemplateResponse(
        request,
        "partials/_eventos_campanha_lista.html",
        {"campanha_id": campanha_id, "eventos": eventos},
    )


@router.post("/campanhas/{campanha_id}/camada-c", response_class=HTMLResponse)
def campanha_camada_c_adicionar(
    request: Request,
    campanha_id: int,
    capacidade: str = Form(...),
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    if repo.obter_campanha(conn, campanha_id) is None:
        raise HTTPException(status_code=404, detail="Campanha não encontrada")
    codebook = request.app.state.codebook
    codificador_id = request.app.state.codificador_id
    repo.inserir_codificacao(
        conn,
        campanha_id=campanha_id,
        camada="C",
        valor=capacidade,
        codificador_id=codificador_id,
        codebook_versao=codebook.versao,
        criado_em=agora(),
    )
    camada_c = repo.codificacoes_de_campanha(conn, campanha_id, camada="C")
    return get_templates(request).TemplateResponse(
        request, "partials/_camada_c_lista.html", {"campanha_id": campanha_id, "camada_c": camada_c}
    )


@router.post(
    "/campanhas/{campanha_id}/camada-c/{codificacao_id}/remover", response_class=HTMLResponse
)
def campanha_camada_c_remover(
    request: Request,
    campanha_id: int,
    codificacao_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    repo.remover_codificacao(conn, codificacao_id)
    camada_c = repo.codificacoes_de_campanha(conn, campanha_id, camada="C")
    return get_templates(request).TemplateResponse(
        request, "partials/_camada_c_lista.html", {"campanha_id": campanha_id, "camada_c": camada_c}
    )
