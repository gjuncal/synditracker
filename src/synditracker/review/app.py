"""Monta o app FastAPI da UI de revisão. IMPLEMENTATION_PLAN.md §7 M7.

Servida só em localhost (`synditracker review`, ver settings.review_host/review_port).
Cada rota abre sua própria conexão sqlite3 via `deps.get_conn` — sem pool, sem estado
compartilhado entre requisições além do codebook (imutável durante a sessão de revisão).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.base import RequestResponseEndpoint

from synditracker.coding.codebook import load_codebook
from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.jobs import stages
from synditracker.jobs.agendador import Agendador
from synditracker.jobs.runner import JobManager
from synditracker.review import uiconfig
from synditracker.settings import Settings

TEMPLATES_DIR = Path(__file__).parent / "templates"
STATIC_DIR = Path(__file__).parent / "static"


def create_app(settings: Settings, *, codificador_id: str, codificador_rotulo: str) -> FastAPI:
    codebook = load_codebook(settings.codebook_path)

    conn = connect(settings.resolved_db_path)
    try:
        agora = datetime.now(UTC).isoformat()
        repo.recuperar_varreduras_orfas(
            conn, agora=agora, ttl_segundos=settings.execucao_ttl_segundos
        )
        repo.recuperar_runs_orfaos(conn, agora=agora, ttl_segundos=settings.execucao_ttl_segundos)
        # Uma queda entre a persistência e o fechamento deixa todos os fatos prontos,
        # mas a telemetria parcial. Repetir só o finalizador é seguro e a nova `run`
        # fica ligada à tentativa interrompida por `retry_de_run_id`.
        for varredura_id in repo.varreduras_prontas_para_finalizar(conn):
            stages.rodar_finalizador_varredura(conn, varredura_id)
        repo.upsert_codificador(conn, id=codificador_id, tipo="humano", rotulo=codificador_rotulo)
    finally:
        conn.close()

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["codebook"] = codebook
    templates.env.globals["codificador_id"] = codificador_id
    templates.env.globals["codificador_rotulo"] = codificador_rotulo

    def _contagem_revisao() -> int:
        c = connect(settings.resolved_db_path)
        try:
            return repo.contagem_fila(c)
        finally:
            c.close()

    def _modo_avancado() -> bool:
        return uiconfig.carregar(settings.ui_config_path).modo_avancado

    # Funções, não valores — a barra lateral aparece em toda página, então cada uma
    # precisa ler o estado atual (banco / ui_config.json) a cada render, não o que
    # valia quando o app subiu.
    templates.env.globals["contagem_revisao"] = _contagem_revisao
    templates.env.globals["modo_avancado"] = _modo_avancado

    rotulo_a = {item.id: item.rotulo_pt for item in codebook.camada_a}
    rotulo_b = {r.id: r.rotulo_pt for r in codebook.camada_b.recursos}
    rotulo_c = {c.id: c.rotulo_pt for c in codebook.camada_c.capacidades}
    rotulo_modo = {"mobiliza": "Mobiliza", "constroi": "Constrói", "converte": "Converte"}
    rotulo_subdim = {
        (r.id, s.id): s.rotulo_pt for r in codebook.camada_b.recursos for s in r.subdimensoes
    }
    templates.env.filters["rotulo_a"] = lambda v: rotulo_a.get(v, v)
    templates.env.filters["rotulo_b"] = lambda v: rotulo_b.get(v, v)
    templates.env.filters["rotulo_c"] = lambda v: rotulo_c.get(v, v)
    templates.env.filters["rotulo_modo"] = lambda v: rotulo_modo.get(v, v)
    templates.env.globals["rotulo_subdim"] = lambda recurso, sub: rotulo_subdim.get(
        (recurso, sub), sub
    )

    app = FastAPI(title="SyndiTracker")
    app.state.settings = settings
    app.state.codebook = codebook
    app.state.codificador_id = codificador_id
    app.state.templates = templates
    app.state.jobs = JobManager()

    # O agendador é sempre construído (a tela de Configuração precisa perguntar o
    # estado dele), mas a thread só sobe quando a preferência está ligada. Assim
    # `create_app` continua sem efeito colateral de rede — o que importa porque a
    # suíte de testes monta o app dezenas de vezes.
    app.state.agendador = Agendador(settings, app.state.jobs)
    if uiconfig.carregar(settings.ui_config_path).coleta_automatica:
        app.state.agendador.iniciar()

    @app.middleware("http")
    async def cabecalhos_seguros(request: Request, call_next: RequestResponseEndpoint) -> Response:
        """A UI é local; CSP impede que um template volte a depender de CDN."""
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            esperado = f"{request.url.scheme}://{request.headers.get('host', '')}"
            if origin is not None and origin != esperado:
                return PlainTextResponse("origem da requisição inválida", status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'self'; form-action 'self'; "
            "frame-ancestors 'none'; object-src 'none'; script-src 'self'; "
            "style-src 'self'; img-src 'self' data:"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    from synditracker.review.routes import (
        ajuda,
        campanhas,
        comecar,
        concordancia,
        eventos,
        explorar,
        fila,
        fontes,
        inicio,
        painel,
        trabalho,
    )
    from synditracker.review.routes import (
        config as config_route,
    )

    app.include_router(inicio.router)
    app.include_router(fila.router)
    app.include_router(eventos.router)
    app.include_router(explorar.router)
    app.include_router(campanhas.router)
    app.include_router(concordancia.router)
    app.include_router(fontes.router)
    app.include_router(painel.router)
    app.include_router(trabalho.router)
    app.include_router(comecar.router)
    app.include_router(config_route.router)
    app.include_router(ajuda.router)

    return app
