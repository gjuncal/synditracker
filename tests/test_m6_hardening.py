"""Regressões do hardening local do M6."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from synditracker.ingest.fetch import Fetcher, validar_url_publica
from synditracker.llm.privacy import (
    opcoes_privacidade,
    redigir_contexto,
    redigir_texto,
    validar_provedor,
)
from synditracker.llm.router import TierAlvo


def test_redacao_remove_contatos_sem_mudar_estrutura() -> None:
    contexto = redigir_contexto(
        {"texto": "Ana: ana@example.org, +55 (11) 99999-9999, CPF 123.456.789-00"}
    )
    assert contexto == {"texto": "Ana: [e-mail removido], [telefone removido], CPF [CPF removido]"}
    assert "example.org" not in redigir_texto("ana@example.org")


def test_politica_do_openrouter_pede_zdr_e_bloqueia_provider_desconhecido() -> None:
    alvo = TierAlvo(provider="openrouter", model="x", mode="TOOLS")
    assert opcoes_privacidade(alvo) == {"extra_body": {"provider": {"data_collection": "deny"}}}
    with pytest.raises(ValueError, match="allowlist"):
        validar_provedor(TierAlvo(provider="desconhecido", model="x", mode="TOOLS"))


@pytest.mark.parametrize("url", ["http://127.0.0.1/a", "http://[::1]/a", "file:///etc/passwd"])
def test_url_interna_ou_sem_http_e_rejeitada(url: str) -> None:
    with pytest.raises(ValueError):
        validar_url_publica(url)


def test_url_publica_e_aceita_com_resolucao_controlada() -> None:
    assert validar_url_publica("https://fonte.example/noticia", resolver=lambda _host: ("8.8.8.8",))


def test_redirect_para_destino_interno_nao_e_seguido() -> None:
    def responder(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(404, request=request)
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"}, request=request)

    client = httpx.Client(transport=httpx.MockTransport(responder))
    fetcher = Fetcher(user_agent="teste", client=client, resolver=lambda _host: ("8.8.8.8",))
    try:
        resultado = fetcher.fetch("https://fonte.example/noticia")
    finally:
        fetcher.close()
    assert resultado.status == "erro"
    assert resultado.erro == "URL resolve para endereço interno ou não público"


def test_frontend_e_vendorizado_sem_cdn() -> None:
    raiz = Path(__file__).parents[1]
    base = (raiz / "src/synditracker/review/templates/base.html").read_text(encoding="utf-8")
    htmx = raiz / "src/synditracker/review/static/htmx-2.0.4.min.js"
    assert "unpkg.com" not in base
    assert "/static/htmx-2.0.4.min.js" in base
    assert htmx.stat().st_size > 10_000
