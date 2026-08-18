"""Assistente de primeira execução — três passos, plano de UI web fase 2. A única
tela do produto que exige uma ação fora dele (obter a chave do serviço de leitura).

Fluxo do passo 2 (chave): "Testar conexão" é uma prévia HTMX dentro do formulário, sem
navegar; só o "Continuar" de fato grava em `.env` — a chave nunca precisa sobreviver
entre páginas por conta própria, só dentro de um único POST.
"""

from __future__ import annotations

import threading

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from synditracker.envfile import definir_variavel
from synditracker.jobs import setup
from synditracker.jobs.runner import JobState
from synditracker.llm.client import LLMError, extract
from synditracker.llm.prompts import PromptError
from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.llm.schemas import ConexaoTeste
from synditracker.review.deps import get_templates
from synditracker.settings import Settings

router = APIRouter(prefix="/comecar")


@router.get("", include_in_schema=False)
def raiz() -> RedirectResponse:
    return RedirectResponse(url="/comecar/1")


@router.get("/{passo}", response_class=HTMLResponse)
def passo(request: Request, passo: int) -> HTMLResponse:
    if passo not in (1, 2, 3):
        raise HTTPException(status_code=404)
    settings: Settings = request.app.state.settings
    job = request.app.state.jobs.estado()
    return get_templates(request).TemplateResponse(
        request,
        "comecar.html",
        {
            "passo": passo,
            "tem_chave": bool(settings.openrouter_api_key),
            "data_dir": str(settings.data_dir),
            "job": job if job is not None and job.titulo == setup.TITULO else None,
        },
    )


@router.post("/testar-chave", response_class=HTMLResponse)
def testar_chave(request: Request, chave: str = Form(...)) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    templates = get_templates(request)
    chave = chave.strip()
    if not chave:
        return templates.TemplateResponse(
            request, "partials/_conexao_resultado.html",
            {"ok": False, "mensagem": "Cole a chave antes de testar."},
        )
    try:
        tier6 = resolver_tier(load_tiers(settings.tiers_path), 6)
    except RouterError as exc:
        return templates.TemplateResponse(
            request, "partials/_conexao_resultado.html",
            {"ok": False, "mensagem": f"Configuração do serviço de leitura com problema: {exc}"},
        )
    try:
        resultado = extract(
            ConexaoTeste, {}, tier6, prompt_nome=tier6.prompt, prompts_dir=settings.prompts_dir,
            api_key=chave, max_retries=tier6.max_retries,
        )
    except (LLMError, PromptError) as exc:
        return templates.TemplateResponse(
            request, "partials/_conexao_resultado.html",
            {
                "ok": False,
                "mensagem": "O serviço de leitura não aceitou a chave. Ela pode ter sido "
                "revogada ou copiada pela metade.",
                "detalhe": str(exc),
            },
        )
    return templates.TemplateResponse(
        request, "partials/_conexao_resultado.html",
        {"ok": True, "latencia_ms": resultado.latencia_ms},
    )


_DESTINOS_PERMITIDOS = frozenset({"/comecar/3", "/config"})


@router.post("/salvar-chave")
def salvar_chave(
    request: Request, chave: str = Form(""), proximo: str = Form("/comecar/3")
) -> RedirectResponse:
    """`proximo` é reaproveitado por routes/config.py (mesma chave, mesmo teste, só
    destino diferente) — restrito a um allowlist porque é valor vindo de formulário, e
    um redirect fora dele seria um open-redirect saindo de uma origem localhost em que
    o usuário confia."""
    settings: Settings = request.app.state.settings
    chave = chave.strip()
    if chave:
        definir_variavel(settings.env_path, "SYNDITRACKER_OPENROUTER_API_KEY", chave)
        settings.openrouter_api_key = chave  # efetivo já nesta mesma execução do processo
    destino = proximo if proximo in _DESTINOS_PERMITIDOS else "/comecar/3"
    return RedirectResponse(url=destino, status_code=303)


@router.post("/preparar", response_class=HTMLResponse)
def preparar(request: Request) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    jobs = request.app.state.jobs

    def _corpo(estado: JobState, cancelar: threading.Event) -> None:
        setup.rodar_preparacao(estado, cancelar, settings)

    jobs.iniciar(titulo=setup.TITULO, etapas=setup.etapas_iniciais(), corpo=_corpo)
    return _preparo_card(request)


@router.get("/preparar/status", response_class=HTMLResponse)
def preparar_status(request: Request) -> HTMLResponse:
    return _preparo_card(request)


def _preparo_card(request: Request) -> HTMLResponse:
    job = request.app.state.jobs.estado()
    job_relevante = job if job is not None and job.titulo == setup.TITULO else None
    return get_templates(request).TemplateResponse(
        request, "partials/_preparo_card.html", {"job": job_relevante}
    )
