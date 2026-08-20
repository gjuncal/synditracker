"""Tela 2 — Evento: documentos lado a lado, spans destacados, Camada A/B.
IMPLEMENTATION_PLAN.md §7 M7.
"""

from __future__ import annotations

import html
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from markupsafe import Markup

from synditracker.db import repo
from synditracker.review.deps import agora, get_conn, get_templates

router = APIRouter()


def _render_spans(texto: str, spans: list[repo.SpanDB]) -> Markup:
    """Insere <mark> nos offsets de evidência (codificacao_span) dentro do texto do
    documento — a exigência de "spans destacados no texto" da tela 2 (IMPLEMENTATION_PLAN.md
    §7 M7). Spans sobrepostos são cortados no cursor corrente para nunca quebrar o HTML."""
    if not texto:
        return Markup("")
    ordenados = sorted(spans, key=lambda s: s.span_inicio)
    partes: list[str] = []
    cursor = 0
    for s in ordenados:
        inicio = max(s.span_inicio, cursor)
        fim = min(max(s.span_fim, inicio), len(texto))
        if inicio >= len(texto) or fim <= inicio:
            continue
        if inicio > cursor:
            partes.append(html.escape(texto[cursor:inicio]))
        titulo = html.escape(s.citacao or "")
        partes.append(f'<mark title="evidência: {titulo}">{html.escape(texto[inicio:fim])}</mark>')
        cursor = fim
    partes.append(html.escape(texto[cursor:]))
    return Markup("".join(partes))


def _evento_contexto(conn: sqlite3.Connection, evento_id: int) -> dict[str, Any] | None:
    evento = repo.obter_evento(conn, evento_id)
    if evento is None:
        return None
    codificacoes = repo.codificacoes_de_evento(conn, evento_id)
    camada_a = [c for c in codificacoes if c.camada == "A"]
    camada_b = [c for c in codificacoes if c.camada == "B"]

    spans_por_doc: dict[int, list[repo.SpanDB]] = {}
    for c in camada_a:
        for s in c.spans:
            spans_por_doc.setdefault(s.documento_id, []).append(s)

    documentos = repo.documentos_de_evento(conn, evento_id)
    texto_renderizado = {
        doc.id: _render_spans(doc.texto or "", spans_por_doc.get(doc.id, [])) for doc in documentos
    }

    # sugestão inicial do formulário de ratificação: a proposta mais recente do pipeline,
    # senão o valor já gravado em evento.tipo_repertorio
    propostas_pipeline = [c for c in camada_a if c.codificador_tipo == "llm"]
    sugestao_tipo = propostas_pipeline[-1].valor if propostas_pipeline else evento.tipo_repertorio

    return {
        "evento": evento,
        "documentos": documentos,
        "atores": repo.atores_de_evento(conn, evento_id),
        "alvos": repo.alvos_de_evento(conn, evento_id),
        "paises": repo.paises_de_evento(conn, evento_id),
        "camada_a": camada_a,
        "camada_b": camada_b,
        "spans_por_doc": spans_por_doc,
        "texto_renderizado": texto_renderizado,
        "sugestao_tipo": sugestao_tipo,
    }


@router.get("/eventos/{evento_id}", response_class=HTMLResponse)
def evento_detalhe(
    request: Request, evento_id: int, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    ctx = _evento_contexto(conn, evento_id)
    if ctx is None:
        raise HTTPException(status_code=404, detail="Evento não encontrado")
    return get_templates(request).TemplateResponse(request, "evento.html", ctx)


@router.post("/eventos/{evento_id}/ratificar")
def evento_ratificar(
    request: Request,
    evento_id: int,
    acao: str = Form(...),
    tipo_repertorio: str = Form(...),
    conn: sqlite3.Connection = Depends(get_conn),
) -> RedirectResponse:
    if repo.obter_evento(conn, evento_id) is None:
        raise HTTPException(status_code=404, detail="Evento não encontrado")
    status_novo = "ratificado" if acao == "ratificar" else "rejeitado"
    repo.ratificar_evento(conn, evento_id, status=status_novo, tipo_repertorio=tipo_repertorio)

    codebook = request.app.state.codebook
    codificador_id = request.app.state.codificador_id
    repo.inserir_codificacao(
        conn,
        evento_id=evento_id,
        camada="A",
        valor=tipo_repertorio,
        codificador_id=codificador_id,
        codebook_versao=codebook.versao,
        criado_em=agora(),
    )
    return RedirectResponse(url="/fila", status_code=303)


@router.post("/eventos/{evento_id}/camada-b", response_class=HTMLResponse)
def evento_camada_b_adicionar(
    request: Request,
    evento_id: int,
    valor_b: str = Form(...),
    modo: str = Form(...),
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    """`valor_b` chega como `"<recurso>"` ou `"<recurso>.<subdimensao>"` — o <select>
    do formulário empareia as opções, então qualquer combinação recebida aqui já veio
    de uma opção válida da tela; ainda assim validamos contra o codebook (defesa em
    profundidade — este endpoint também é alcançável por POST direto)."""
    if repo.obter_evento(conn, evento_id) is None:
        raise HTTPException(status_code=404, detail="Evento não encontrado")
    codebook = request.app.state.codebook
    recurso, _, subdimensao_bruta = valor_b.partition(".")
    subdimensao: str | None = subdimensao_bruta or None
    if recurso not in codebook.valores_camada_b():
        raise HTTPException(status_code=400, detail=f"recurso desconhecido: {recurso!r}")
    if subdimensao is not None and not codebook.subdimensao_valida(recurso, subdimensao):
        raise HTTPException(
            status_code=400, detail=f"subdimensão {subdimensao!r} não pertence a {recurso!r}"
        )

    codificador_id = request.app.state.codificador_id
    repo.inserir_codificacao(
        conn,
        evento_id=evento_id,
        camada="B",
        valor=recurso,
        modo=modo,
        subdimensao=subdimensao,
        codificador_id=codificador_id,
        codebook_versao=codebook.versao,
        criado_em=agora(),
    )
    camada_b = [c for c in repo.codificacoes_de_evento(conn, evento_id) if c.camada == "B"]
    return get_templates(request).TemplateResponse(
        request, "partials/_camada_b_lista.html", {"evento_id": evento_id, "camada_b": camada_b}
    )


@router.post("/eventos/{evento_id}/camada-b/{codificacao_id}/remover", response_class=HTMLResponse)
def evento_camada_b_remover(
    request: Request,
    evento_id: int,
    codificacao_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    repo.remover_codificacao(conn, codificacao_id)
    camada_b = [c for c in repo.codificacoes_de_evento(conn, evento_id) if c.camada == "B"]
    return get_templates(request).TemplateResponse(
        request, "partials/_camada_b_lista.html", {"evento_id": evento_id, "camada_b": camada_b}
    )
