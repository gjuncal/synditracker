"""Tela Início — painel de controle. Plano de UI web sem terminal, fase 4: semáforo de
estado (equivalente a `synditracker doctor`, traduzido), funil proporcional, botão único
que dispara jobs/pipeline.py, e o histórico de execuções com custo.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from synditracker.db import repo
from synditracker.review import status as status_mod
from synditracker.review.deps import get_conn, get_templates
from synditracker.settings import Settings

router = APIRouter()


def _funil_proporcional(funil: dict[str, int], pendentes_revisao: int) -> list[dict[str, object]]:
    """Larguras proporcionais ao maior valor — de propósito diferente de `.funnel`
    (cartões de tamanho igual usados em /fila, /fontes, /painel): aqui a largura É o
    dado, é o que deixa a queda de milhares para dezenas visível antes de lida."""
    linhas = [
        ("notícia(s) lida(s)", funil["documentos_coletados"], False),
        ("falam de trabalho organizado", funil["relevantes_tier1"], False),
        ("viraram evento", funil["viraram_evento"], False),
        ("esperam sua revisão", pendentes_revisao, True),
    ]
    maior = max((v for _, v, _ in linhas), default=0) or 1
    return [
        {"rotulo": rotulo, "valor": valor, "pct": round(100 * valor / maior), "atencao": atencao}
        for rotulo, valor, atencao in linhas
    ]


@router.get("/", response_class=HTMLResponse)
def inicio(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    nivel_saude, itens_saude = status_mod.saude_sistema(settings)
    funil = repo.funil_geral(conn)
    pendentes_revisao = repo.contagem_fila(conn)

    contexto = {
        "nivel_saude": nivel_saude,
        "itens_saude": itens_saude,
        "funil_prop": _funil_proporcional(funil, pendentes_revisao),
        "pendentes": repo.contagens_pendentes(conn),
        "runs": repo.ultimos_runs(conn, limit=8),
        **status_mod.contexto_trabalho(request),
    }
    return get_templates(request).TemplateResponse(request, "inicio.html", contexto)
