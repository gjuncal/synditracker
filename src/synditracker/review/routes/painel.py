"""Painel de análise (M9.1) — Pulso e Qualidade. DASHBOARD.md.

Diferente da fila de revisão (`fila.py`, `eventos.py`, `campanhas.py`): estas telas são
para ANALISAR o que já foi coletado/ratificado, não para ratificar. Todo agregado exibe
proveniência via `painel/metrics.py::rodape_de_eventos` — é uma trava, não estilo.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, StreamingResponse

from synditracker.coding import agreement
from synditracker.db import repo
from synditracker.review.deps import get_conn, get_templates
from synditracker.review.painel import metrics
from synditracker.review.painel.charts import ItemBarra, barra_horizontal, serie_temporal
from synditracker.sample.qa import RelatorioQA, VereditoQA, taxa_erro_ponderada

router = APIRouter(prefix="/painel")


def _relatorio_qa(conn: sqlite3.Connection) -> RelatorioQA:
    vereditos = [
        VereditoQA(evento_id=v.evento_id, estrato=v.estrato, peso=v.peso, correto=v.correto)
        for v in repo.amostra_qa_vereditos(conn)
    ]
    return taxa_erro_ponderada(vereditos)


@router.get("", response_class=HTMLResponse)
def pulso(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)
    semanas = metrics.eventos_por_semana(conn)
    dominios = metrics.top_dominios(conn)
    ultima = metrics.ultima_varredura(conn)
    saldo_idioma = metrics.saldo_cobertura_idioma(conn)

    grafico_serie = serie_temporal([(p.semana, p.n) for p in semanas])
    grafico_dominios = barra_horizontal(
        [ItemBarra(rotulo=d.dominio, valor=d.documentos) for d in dominios]
    )
    grafico_idiomas = barra_horizontal(
        [ItemBarra(rotulo=s.idioma, valor=s.docs) for s in saldo_idioma[:10]]
    )

    return get_templates(request).TemplateResponse(
        request,
        "painel/pulso.html",
        {
            "rodape": rodape,
            "ultima_varredura": ultima,
            "grafico_serie": grafico_serie,
            "grafico_dominios": grafico_dominios,
            "grafico_idiomas": grafico_idiomas,
            "funil": repo.funil_geral(conn),
        },
    )


@router.get("/qualidade", response_class=HTMLResponse)
def qualidade(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    codebook = request.app.state.codebook
    variante = codebook.confiabilidade.metrica_alpha.get("variante", "soft_match")

    # Mesmas chamadas de coding/agreement.py que concordancia.html usa — reproduzir o
    # mesmo número em duas telas é o teste de aceite do M9.1 que prova que a view/
    # agregação não introduziu uma segunda definição da métrica.
    resultado_a = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="A", unidade="evento"), camada="A"
    )
    resultado_b = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="B", unidade="evento"), camada="B", variante=variante
    )
    resultado_c = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="C", unidade="campanha"),
        camada="C",
        variante=variante,
    )

    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)

    grafico_estratos = barra_horizontal(
        [
            ItemBarra(
                rotulo=e.estrato,
                valor=round(e.taxa_erro * 100, 1),
                destaque=e.taxa_erro > 0.1,
            )
            for e in relatorio_qa.por_estrato
        ]
    )

    return get_templates(request).TemplateResponse(
        request,
        "painel/qualidade.html",
        {
            "resultado_a": resultado_a,
            "resultado_b": resultado_b,
            "resultado_c": resultado_c,
            "variante": variante,
            "rodape": rodape,
            "relatorio_qa": relatorio_qa,
            "grafico_estratos": grafico_estratos,
        },
    )


@router.get("/export/eventos.csv")
def exportar_eventos_csv(conn: sqlite3.Connection = Depends(get_conn)) -> StreamingResponse:
    """CSV com o desenho amostral no cabeçalho — mesmo requisito do export do M8
    (DASHBOARD.md §5): quem consome o dado sabe que fração é ratificada vs. proposta."""
    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)

    buffer = io.StringIO()
    buffer.write(
        f"# proveniencia: {rodape.ratificados_humano} ratificados, "
        f"{rodape.propostos_maquina} propostos, {rodape.novidade} novidade, "
        f"{rodape.incerto} incerto — total {rodape.total}\n"
    )
    buffer.write(
        f"# taxa_erro_medida: "
        f"{rodape.taxa_erro_medida if rodape.taxa_erro_medida is not None else 'sem amostra'}\n"
    )
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "repertorio", "status", "rota", "alvo_tipo", "paises", "n_documentos"]
    )
    for row in conn.execute("SELECT * FROM v_evento_analitico ORDER BY id"):
        writer.writerow(
            [
                row["id"], row["repertorio_efetivo"], row["status_verificacao"], row["rota"],
                row["alvo_tipo"], row["paises"], row["n_documentos"],
            ]
        )
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=eventos.csv"},
    )


@router.get("/export/eventos.json")
def exportar_eventos_json(conn: sqlite3.Connection = Depends(get_conn)) -> StreamingResponse:
    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)

    eventos = [dict(row) for row in conn.execute("SELECT * FROM v_evento_analitico ORDER BY id")]
    payload = {
        "metadados": {
            "proveniencia": {
                "total": rodape.total,
                "ratificados_humano": rodape.ratificados_humano,
                "propostos_maquina": rodape.propostos_maquina,
                "novidade": rodape.novidade,
                "incerto": rodape.incerto,
            },
            "taxa_erro_medida": rodape.taxa_erro_medida,
            "n_amostra_qa": rodape.n_amostra_qa,
        },
        "eventos": eventos,
    }
    return StreamingResponse(
        iter([json.dumps(payload, ensure_ascii=False, indent=2, default=str)]),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=eventos.json"},
    )
