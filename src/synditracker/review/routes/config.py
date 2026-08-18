"""Configuração — chave (mascarada, com reteste), orçamento mensal, modo avançado.
Plano de UI web, fase 2 (reaproveita o teste de conexão do assistente) e fase 7
(orçamento). DECISÃO 5 do plano: o modo avançado existe, mas começa desligado.
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from synditracker.db import repo
from synditracker.envfile import valor_mascarado
from synditracker.review import uiconfig
from synditracker.review.deps import get_conn, get_templates
from synditracker.settings import Settings

router = APIRouter(prefix="/config")


@router.get("", response_class=HTMLResponse)
def config_home(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    config_ui = uiconfig.carregar(settings.ui_config_path)
    return get_templates(request).TemplateResponse(
        request,
        "config.html",
        {
            "chave_mascarada": valor_mascarado(settings.openrouter_api_key),
            "orcamento_mensal_usd": config_ui.orcamento_mensal_usd,
            "gasto_mes_atual": repo.gasto_mes_atual(conn),
            "modo_avancado_ligado": config_ui.modo_avancado,
            "db_path": str(settings.resolved_db_path),
            "config_dir": str(settings.config_dir),
            "review_host": settings.review_host,
            "review_port": settings.review_port,
        },
    )


@router.post("/orcamento")
def salvar_orcamento(request: Request, orcamento_mensal_usd: str = Form("")) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    atual = uiconfig.carregar(settings.ui_config_path)
    bruto = orcamento_mensal_usd.strip().replace(",", ".")
    novo_teto: float | None
    if not bruto:
        novo_teto = None
    else:
        try:
            novo_teto = max(0.0, float(bruto))
        except ValueError:
            novo_teto = atual.orcamento_mensal_usd
    uiconfig.salvar(
        settings.ui_config_path,
        uiconfig.UIConfig(modo_avancado=atual.modo_avancado, orcamento_mensal_usd=novo_teto),
    )
    return RedirectResponse(url="/config", status_code=303)


@router.post("/modo-avancado")
def alternar_modo_avancado(request: Request, ligado: str = Form("")) -> RedirectResponse:
    settings: Settings = request.app.state.settings
    atual = uiconfig.carregar(settings.ui_config_path)
    uiconfig.salvar(
        settings.ui_config_path,
        uiconfig.UIConfig(
            modo_avancado=(ligado == "on"), orcamento_mensal_usd=atual.orcamento_mensal_usd
        ),
    )
    return RedirectResponse(url="/config", status_code=303)
