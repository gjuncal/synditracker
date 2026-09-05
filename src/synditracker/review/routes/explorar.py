"""Explorador de dados M2: consultas GET e nenhuma escrita no banco."""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from html import escape

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from synditracker.review import catalog
from synditracker.review.deps import get_conn, get_templates

router = APIRouter(prefix="/explorar")


def _filtros(request: Request) -> catalog.FiltrosCatalogo:
    try:
        return catalog.filtros_de_query(dict(request.query_params))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.get("", response_class=HTMLResponse)
def explorar(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    filtros = _filtros(request)
    total = catalog.total_eventos(conn, filtros)
    return get_templates(request).TemplateResponse(
        request,
        "explorar.html",
        {"filtros": filtros, "eventos": catalog.listar_eventos(conn, filtros), "total": total,
         "facetas": catalog.facetas(conn, filtros), "contadores": catalog.contadores(conn, filtros),
         "paginas": max(1, (total + filtros.por_pagina - 1) // filtros.por_pagina)},
    )


@router.get("/campanhas", response_class=HTMLResponse)
def listar_campanhas(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    campanhas = conn.execute(
        "SELECT * FROM v_campanha_catalogo ORDER BY ultima_atividade DESC, id DESC"
    ).fetchall()
    return get_templates(request).TemplateResponse(
        request, "explorar_entidades.html", {"entidade": "campanhas", "linhas": campanhas}
    )


@router.get("/documentos", response_class=HTMLResponse)
def listar_documentos(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    documentos = conn.execute(
        "SELECT * FROM v_documento_catalogo ORDER BY coletado_em DESC, id DESC LIMIT 250"
    ).fetchall()
    return get_templates(request).TemplateResponse(
        request, "explorar_entidades.html", {"entidade": "documentos", "linhas": documentos}
    )


@router.get("/fontes", response_class=HTMLResponse)
def listar_fontes(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    fontes = conn.execute(
        "SELECT * FROM v_fonte_rendimento ORDER BY documentos DESC, slug LIMIT 250"
    ).fetchall()
    return get_templates(request).TemplateResponse(
        request, "explorar_entidades.html", {"entidade": "fontes", "linhas": fontes}
    )


@router.get("/eventos/{evento_id}", response_class=HTMLResponse)
def detalhe_evento(
    request: Request, evento_id: int, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    evento = conn.execute("SELECT * FROM v_evento_catalogo WHERE id = ?", (evento_id,)).fetchone()
    if evento is None:
        raise HTTPException(404, "Ação não encontrada")
    documentos = conn.execute(
        "SELECT d.*, f.slug AS fonte, f.publisher FROM documento d JOIN fonte f ON f.id = d.fonte_id "
        "WHERE d.evento_id = ? ORDER BY d.data_pub DESC, d.id DESC", (evento_id,)
    ).fetchall()
    evidencias = conn.execute(
        "SELECT cs.citacao, cs.span_inicio, cs.span_fim, d.titulo, c.valor, c.criado_em "
        "FROM codificacao_span cs JOIN codificacao c ON c.id = cs.codificacao_id "
        "JOIN documento d ON d.id = cs.documento_id WHERE c.evento_id = ? ORDER BY c.criado_em DESC",
        (evento_id,),
    ).fetchall()
    campanhas = conn.execute(
        "SELECT c.id, c.nome, c.status_verificacao FROM campanha_evento ce JOIN campanha c "
        "ON c.id = ce.campanha_id WHERE ce.evento_id = ? ORDER BY c.nome", (evento_id,)
    ).fetchall()
    historico = conn.execute(
        "SELECT c.camada, c.valor, c.confianca, c.codebook_versao, c.criado_em, cd.rotulo, cd.tipo "
        "FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id "
        "WHERE c.evento_id = ? ORDER BY c.criado_em DESC, c.id DESC", (evento_id,)
    ).fetchall()
    return get_templates(request).TemplateResponse(
        request, "explorar_detalhe.html",
        {"entidade": "evento", "registro": evento, "documentos": documentos, "evidencias": evidencias,
         "campanhas": campanhas, "historico": historico},
    )


@router.get("/campanhas/{campanha_id}", response_class=HTMLResponse)
def detalhe_campanha(
    request: Request, campanha_id: int, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    campanha = conn.execute("SELECT * FROM v_campanha_catalogo WHERE id = ?", (campanha_id,)).fetchone()
    if campanha is None:
        raise HTTPException(404, "Campanha não encontrada")
    eventos = conn.execute(
        "SELECT e.* FROM v_evento_catalogo e JOIN campanha_evento ce ON ce.evento_id = e.id "
        "WHERE ce.campanha_id = ? ORDER BY e.data_inicio DESC, e.id DESC", (campanha_id,)
    ).fetchall()
    return get_templates(request).TemplateResponse(
        request, "explorar_detalhe.html", {"entidade": "campanha", "registro": campanha, "eventos": eventos},
    )


@router.get("/documentos/{documento_id}", response_class=HTMLResponse)
def detalhe_documento(
    request: Request, documento_id: int, conn: sqlite3.Connection = Depends(get_conn)
) -> HTMLResponse:
    documento = conn.execute("SELECT * FROM v_documento_catalogo WHERE id = ?", (documento_id,)).fetchone()
    if documento is None:
        raise HTTPException(404, "Documento não encontrado")
    return get_templates(request).TemplateResponse(
        request, "explorar_detalhe.html", {"entidade": "documento", "registro": documento},
    )


@router.get("/export.csv")
def exportar_csv(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    filtros = _filtros(request)
    total = catalog.total_eventos(conn, filtros)
    # Export não pagina: o total retornado é o MESMO total filtrado apresentado na tela.
    todos = catalog.listar_eventos(conn, catalog.FiltrosCatalogo(**{**filtros.__dict__, "pagina": 1, "por_pagina": 100}))
    if total > 100:
        # O limite da URL protege o servidor interativo; export percorre blocos fechados.
        todos = []
        for pagina in range(1, (total + 99) // 100 + 1):
            todos.extend(catalog.listar_eventos(conn, catalog.FiltrosCatalogo(**{**filtros.__dict__, "pagina": pagina, "por_pagina": 100})))
    buffer = io.StringIO()
    meta = catalog.metadados_exportacao(filtros, total)
    buffer.write("# " + json.dumps(meta, ensure_ascii=False, sort_keys=True) + "\n")
    campos = ["id", "titulo", "data_inicio", "data_fim", "status_verificacao", "proveniencia",
              "categoria_efetiva", "confianca_bruta", "confianca_calibrada", "paises", "atores", "alvo",
              "idiomas", "fontes", "dominios", "n_documentos", "n_evidencias", "n_campanhas"]
    writer = csv.DictWriter(buffer, fieldnames=campos)
    writer.writeheader()
    writer.writerows({campo: linha[campo] for campo in campos} for linha in todos)
    return Response(buffer.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=synditracker-eventos.csv"})


@router.get("/export.json")
def exportar_json(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    filtros = _filtros(request)
    total = catalog.total_eventos(conn, filtros)
    linhas: list[dict[str, object]] = []
    for pagina in range(1, (total + 99) // 100 + 1):
        bloco = catalog.listar_eventos(conn, catalog.FiltrosCatalogo(**{**filtros.__dict__, "pagina": pagina, "por_pagina": 100}))
        linhas.extend(dict(linha) for linha in bloco)
    return Response(json.dumps({"metadados": catalog.metadados_exportacao(filtros, total), "eventos": linhas},
                               ensure_ascii=False, default=str), media_type="application/json")


@router.get("/export.svg")
def exportar_svg(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    filtros = _filtros(request)
    contadores = catalog.contadores(conn, filtros)
    barras = [("Ações", contadores["acoes"]), ("Documentos", contadores["documentos"]),
              ("Fontes", contadores["fontes"]), ("Campanhas", contadores["campanhas"])]
    maior = max((valor for _, valor in barras), default=1) or 1
    elementos = []
    for indice, (rotulo, valor) in enumerate(barras):
        y = 45 + indice * 45
        largura = round(300 * valor / maior)
        elementos.append(f'<text x="10" y="{y}">{escape(rotulo)}: {valor}</text><rect x="150" y="{y - 15}" width="{largura}" height="20" fill="#c64934"/>')
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="500" height="240" role="img" aria-label="Resumo do catálogo"><style>text{font:14px sans-serif;fill:#202020}</style><text x="10" y="20">SyndiTracker — catálogo filtrado</text>' + "".join(elementos) + "</svg>"
    return Response(svg, media_type="image/svg+xml", headers={"Content-Disposition": "attachment; filename=synditracker-resumo.svg"})
