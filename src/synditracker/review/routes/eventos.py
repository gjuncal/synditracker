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


def _span_da_ratificacao(
    conn: sqlite3.Connection,
    evento_id: int,
    *,
    documento_id: int | None,
    inicio: int | None,
    fim: int | None,
) -> tuple[int, int, int, str] | None:
    """Valida a evidência selecionada na tela e devolve `(doc_id, inicio, fim, citação)`.

    Três checagens, e nenhuma é cerimônia — este endpoint é alcançável por POST direto,
    e um span inválido corrompe silenciosamente a evidência de uma codificação:

    1. o documento tem que pertencer a ESTE evento (senão dá para ancorar a
       justificativa de um evento no texto de outro);
    2. os offsets têm que cair dentro do texto — o navegador conta sobre o
       `textContent`, que é igual ao texto cru porque `_render_spans` só insere
       `<mark>`, mas o texto pode ter mudado entre o carregamento da página e o POST;
    3. a citação é recortada AQUI, do texto do banco, nunca aceita do formulário — é o
       que garante que a citação gravada é mesmo o que está nos offsets gravados.
    """
    if documento_id is None or inicio is None or fim is None:
        return None
    documentos = repo.documentos_de_evento(conn, evento_id)
    doc = next((d for d in documentos if d.id == documento_id), None)
    if doc is None:
        return None
    texto = doc.texto or ""
    if not (0 <= inicio < fim <= len(texto)):
        return None
    return documento_id, inicio, fim, texto[inicio:fim]


@router.post("/eventos/{evento_id}/ratificar")
def evento_ratificar(
    request: Request,
    evento_id: int,
    acao: str = Form(...),
    tipo_repertorio: str = Form(...),
    nota: str = Form(""),
    span_documento_id: int | None = Form(None),
    span_inicio: int | None = Form(None),
    span_fim: int | None = Form(None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> RedirectResponse:
    """`nota` e o span são o passo 1 do laço de aprendizado: sem eles a ratificação
    grava só `(texto → rótulo)`, e o que ensina — a um segundo codificador ou, mais
    adiante, a um bloco de exemplos — é a REGRA aplicada ("corrigi para
    campanha_denuncia porque nenhum sindicato é nomeado, só ONGs"). Os dois são
    opcionais de propósito: exigir justificativa em toda ratificação encareceria o
    recurso escasso do projeto (decisão travada nº 8) para ganhar campo preenchido no
    grito."""
    if repo.obter_evento(conn, evento_id) is None:
        raise HTTPException(status_code=404, detail="Evento não encontrado")
    status_novo = "ratificado" if acao == "ratificar" else "rejeitado"
    repo.ratificar_evento(conn, evento_id, status=status_novo, tipo_repertorio=tipo_repertorio)

    codebook = request.app.state.codebook
    codificador_id = request.app.state.codificador_id
    # `.strip() or None`: NULL distingue "não justificou" de "abriu o campo e não
    # escreveu nada" — sem isso a métrica de quantas correções têm justificativa conta
    # string vazia como justificativa.
    codificacao_id = repo.inserir_codificacao(
        conn,
        evento_id=evento_id,
        camada="A",
        valor=tipo_repertorio,
        codificador_id=codificador_id,
        codebook_versao=codebook.versao,
        criado_em=agora(),
        nota=nota.strip() or None,
    )
    span = _span_da_ratificacao(
        conn, evento_id, documento_id=span_documento_id, inicio=span_inicio, fim=span_fim
    )
    if span is not None:
        doc_id, inicio, fim, citacao = span
        repo.inserir_codificacao_span(
            conn, codificacao_id, documento_id=doc_id, span_inicio=inicio,
            span_fim=fim, citacao=citacao,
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
