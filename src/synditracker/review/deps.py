"""Dependências compartilhadas das rotas de revisão."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime

from fastapi import Request
from fastapi.templating import Jinja2Templates

from synditracker.db.connection import connect


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    """Uma conexão por requisição — app de usuário único, sem pool."""
    settings = request.app.state.settings
    conn = connect(settings.resolved_db_path)
    try:
        yield conn
    finally:
        conn.close()


def get_templates(request: Request) -> Jinja2Templates:
    """`request.app.state` é um `State` sem tipagem — este acessor devolve o tipo
    concreto para que `TemplateResponse(...)` não vire `Any` no mypy."""
    templates: Jinja2Templates = request.app.state.templates
    return templates


def agora() -> str:
    return datetime.now(UTC).isoformat()
