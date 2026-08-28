"""Configuração — chave (mascarada, com reteste), orçamento mensal, coleta automática,
modo avançado. Plano de UI web, fase 2 (reaproveita o teste de conexão do assistente) e
fase 7 (orçamento). DECISÃO 5 do plano: o modo avançado existe, mas começa desligado.
"""

from __future__ import annotations

import dataclasses
import sqlite3

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from synditracker.db import repo
from synditracker.envfile import definir_variavel, valor_mascarado
from synditracker.jobs import agendador as agendador_mod
from synditracker.review import uiconfig
from synditracker.review.deps import get_conn, get_templates
from synditracker.settings import Settings

router = APIRouter(prefix="/config")


def _atualizar(request: Request, **campos: object) -> None:
    """Toda gravação passa por aqui, com `dataclasses.replace` sobre o que está no
    disco. Antes cada rota reconstruía o `UIConfig` inteiro à mão listando os campos
    que conhecia — o que significa que acrescentar uma preferência nova (foi o caso da
    coleta automática) fazia salvar o orçamento apagar em silêncio a preferência que a
    outra rota tinha acabado de gravar."""
    settings: Settings = request.app.state.settings
    atual = uiconfig.carregar(settings.ui_config_path)
    uiconfig.salvar(settings.ui_config_path, dataclasses.replace(atual, **campos))  # type: ignore[arg-type]


@router.get("", response_class=HTMLResponse)
def config_home(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    settings: Settings = request.app.state.settings
    config_ui = uiconfig.carregar(settings.ui_config_path)
    agendador = getattr(request.app.state, "agendador", None)
    return get_templates(request).TemplateResponse(
        request,
        "config.html",
        {
            "chave_mascarada": valor_mascarado(settings.openrouter_api_key),
            "chave_busca_mascarada": valor_mascarado(settings.mediacloud_api_key),
            "cascata_busca": _cascata_de_busca(settings),
            "orcamento_mensal_usd": config_ui.orcamento_mensal_usd,
            "gasto_mes_atual": repo.gasto_mes_atual(conn),
            "modo_avancado_ligado": config_ui.modo_avancado,
            "coleta_automatica": config_ui.coleta_automatica,
            "intervalo_automatico_h": config_ui.intervalo_automatico_h,
            "agendador": agendador.estado() if agendador is not None else None,
            "db_path": str(settings.resolved_db_path),
            "config_dir": str(settings.config_dir),
            "review_host": settings.review_host,
            "review_port": settings.review_port,
        },
    )


def _cascata_de_busca(settings: Settings) -> list[str]:
    """Nomes dos provedores na ordem em que a varredura os tentaria.

    Chama `provedores_padrao` de verdade em vez de reproduzir a regra aqui: a decisão
    de quem entra é `MediaCloud.disponivel()`, e duas cópias dessa regra divergiriam em
    silêncio — a tela diria "mediacloud" e a varredura não o usaria. Instancia e fecha,
    porque cada provedor abre um cliente HTTP."""
    from synditracker.discover.sweep import provedores_padrao

    provedores = provedores_padrao(settings.mediacloud_api_key)
    try:
        return [p.nome for p in provedores]
    finally:
        for p in provedores:
            fechar = getattr(p, "close", None)
            if callable(fechar):
                fechar()


@router.post("/testar-busca", response_class=HTMLResponse)
def testar_busca(request: Request, chave_busca: str = Form("")) -> HTMLResponse:
    """Consulta REAL ao Media Cloud, com a chave que o usuário acabou de colar (ou a já
    salva, se o campo veio vazio).

    Testar antes de salvar não é luxo: a validação ao vivo de 2026-08-27 achou quatro
    defeitos de nome de parâmetro que nenhum teste mockado pegaria, e a mensagem de erro
    da API (`note`) é o que apontou cada um. Por isso o detalhe do erro aparece na tela
    em vez de virar um "não funcionou" genérico."""
    from synditracker.discover.mediacloud import MediaCloud

    settings: Settings = request.app.state.settings
    templates = get_templates(request)
    chave = chave_busca.strip() or (settings.mediacloud_api_key or "")
    if not chave:
        return templates.TemplateResponse(
            request,
            "partials/_busca_resultado.html",
            {"ok": False, "mensagem": "Cole a chave antes de testar."},
        )

    provedor = MediaCloud(chave)
    try:
        resultado = provedor.buscar(
            'repeat2:"sindicato" (greve OR paralisação)',
            idioma="pt",
            maxrecords=10,
            timespan="30d",
        )
    finally:
        provedor.close()

    if resultado.status == "ok":
        return templates.TemplateResponse(
            request,
            "partials/_busca_resultado.html",
            {
                "ok": True,
                "artigos": len(resultado.artigos),
                "exemplo": resultado.artigos[0].titulo if resultado.artigos else None,
            },
        )
    if resultado.status == "429":
        # O Media Cloud limita a ~2 requisições por minuto. Dizer "erro" aqui mandaria o
        # usuário procurar problema na chave que provavelmente está certa.
        return templates.TemplateResponse(
            request,
            "partials/_busca_resultado.html",
            {
                "ok": False,
                "mensagem": "O Media Cloud limita as consultas a cerca de duas por "
                "minuto. Espere um minuto e teste de novo — não é problema da chave.",
            },
        )
    return templates.TemplateResponse(
        request,
        "partials/_busca_resultado.html",
        {
            "ok": False,
            "mensagem": "O Media Cloud não aceitou a consulta.",
            "detalhe": resultado.erro,
        },
    )


@router.post("/chave-busca")
def salvar_chave_busca(request: Request, chave_busca: str = Form("")) -> RedirectResponse:
    """Grava no `.env`, mesmo caminho da chave do serviço de leitura
    (`comecar.salvar_chave`). Campo vazio APAGA — é como se tira o Media Cloud da
    cascata sem editar arquivo à mão."""
    settings: Settings = request.app.state.settings
    chave = chave_busca.strip()
    definir_variavel(settings.env_path, "SYNDITRACKER_MEDIACLOUD_API_KEY", chave)
    settings.mediacloud_api_key = chave or None
    return RedirectResponse(url="/config", status_code=303)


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
    _atualizar(request, orcamento_mensal_usd=novo_teto)
    return RedirectResponse(url="/config", status_code=303)


@router.post("/varredura")
def salvar_varredura(
    request: Request, k_alvos: str = Form(""), orcamento_fetches: str = Form("")
) -> RedirectResponse:
    """Orçamento da varredura de descoberta. Fica na tela Início, ao lado do botão, e
    não escondido em Configuração: varredura bate em sites de terceiros, e o número que
    diz o quanto ela bate tem que estar onde a pessoa clica.

    Valor inválido mantém o anterior em vez de virar zero — zero desligaria a varredura
    em silêncio, e o usuário acharia que o botão quebrou."""
    atual = uiconfig.carregar(request.app.state.settings.ui_config_path)
    _atualizar(
        request,
        k_alvos_varredura=_inteiro_na_faixa(k_alvos, atual.k_alvos_varredura, 1, 500),
        orcamento_fetches_varredura=_inteiro_na_faixa(
            orcamento_fetches, atual.orcamento_fetches_varredura, 1, 20_000
        ),
    )
    return RedirectResponse(url="/", status_code=303)


def _inteiro_na_faixa(bruto: str, atual: int, minimo: int, maximo: int) -> int:
    try:
        return max(minimo, min(maximo, int(bruto.strip())))
    except ValueError:
        return atual


@router.post("/coleta-automatica")
def salvar_coleta_automatica(
    request: Request, ligado: str = Form(""), intervalo_h: str = Form("")
) -> RedirectResponse:
    atual = uiconfig.carregar(request.app.state.settings.ui_config_path)
    try:
        horas = agendador_mod.normalizar_intervalo(int(intervalo_h.strip()))
    except ValueError:
        horas = atual.intervalo_automatico_h
    ligar = ligado == "on"
    _atualizar(request, coleta_automatica=ligar, intervalo_automatico_h=horas)

    # A thread só precisa existir quando a coleta está ligada. `tick` relê a config a
    # cada minuto, então desligar podia simplesmente deixar a thread girando à toa —
    # mas parar de verdade é o que faz o estado da tela ("desligado", sem próxima
    # execução) corresponder ao que a máquina está mesmo fazendo.
    agendador = getattr(request.app.state, "agendador", None)
    if agendador is not None:
        if ligar:
            agendador.iniciar()
        else:
            agendador.parar()
    return RedirectResponse(url="/config", status_code=303)


@router.post("/modo-avancado")
def alternar_modo_avancado(request: Request, ligado: str = Form("")) -> RedirectResponse:
    _atualizar(request, modo_avancado=(ligado == "on"))
    return RedirectResponse(url="/config", status_code=303)
