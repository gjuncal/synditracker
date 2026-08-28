"""Controle do trabalho em segundo plano — o botão "Buscar novidades" da tela Início.
Plano de UI web, fase 3 (motor de trabalhos) + fase 9 (fragmentos HTMX).

Três rotas, todas devolvendo o mesmo fragmento (`partials/_trabalho_card.html`): iniciar
e cancelar mudam o estado e devolvem o cartão já atualizado; status é o que o HTMX chama
a cada segundo enquanto o cartão tiver `hx-trigger="every 1s"` — o próprio fragmento para
de se auto-disparar assim que o trabalho sai de 'rodando' (a versão renderizada nesse
momento não carrega mais o atributo, então o HTMX não tem o que reagendar).
"""

from __future__ import annotations

import threading

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from synditracker.jobs import pipeline
from synditracker.jobs.runner import JobState
from synditracker.review import status as status_mod
from synditracker.review.deps import get_templates
from synditracker.settings import Settings

router = APIRouter(prefix="/trabalho")


def _card(request: Request) -> HTMLResponse:
    return get_templates(request).TemplateResponse(
        request, "partials/_trabalho_card.html", status_mod.contexto_trabalho(request)
    )


@router.post("/iniciar", response_class=HTMLResponse)
def iniciar(request: Request) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    jobs = request.app.state.jobs

    def _corpo(estado: JobState, cancelar: threading.Event) -> None:
        pipeline.rodar_cadeia_rotina(estado, cancelar, settings)

    jobs.iniciar(titulo="Buscando novidades", etapas=pipeline.etapas_iniciais(), corpo=_corpo)
    return _card(request)


@router.post("/descobrir", response_class=HTMLResponse)
def descobrir(request: Request) -> HTMLResponse:
    """Botão "Descobrir fontes novas" — cadeia `sweep` → `sort`.

    Rota separada de `/iniciar`, e não um parâmetro dela, porque as duas cadeias têm
    etapas diferentes e riscos diferentes: a rotina fala com fontes que o usuário
    cadastrou, a varredura fala com quem ela achar. O `JobManager` só deixa uma rodar
    por vez, então as duas não se atropelam."""
    settings: Settings = request.app.state.settings
    jobs = request.app.state.jobs

    def _corpo(estado: JobState, cancelar: threading.Event) -> None:
        pipeline.rodar_cadeia_descoberta(estado, cancelar, settings)

    jobs.iniciar(
        titulo="Descobrindo fontes novas", etapas=pipeline.etapas_descoberta(), corpo=_corpo
    )
    return _card(request)


@router.post("/cancelar", response_class=HTMLResponse)
def cancelar(request: Request) -> HTMLResponse:
    request.app.state.jobs.cancelar_atual()
    return _card(request)


@router.get("/status", response_class=HTMLResponse)
def status(request: Request) -> HTMLResponse:
    return _card(request)
