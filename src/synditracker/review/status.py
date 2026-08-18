"""Semáforo de estado e estimativa de custo — compartilhados entre a tela Início
(routes/inicio.py), o fragmento do botão/progresso (routes/trabalho.py) e Configuração
(routes/config.py). Extraído para módulo próprio assim que o segundo chamador precisou
dos dois: senão vira o mesmo cálculo reimplementado duas vezes, que é exatamente o tipo
de duplicação que diverge silenciosamente depois.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

from fastapi import Request

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.filter.gazetteer import GazetteerError, load_gazetteer
from synditracker.ingest.registry import RegistryError, load_sources
from synditracker.jobs.runner import JobState
from synditracker.llm.audit import calcular_custo_usd
from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.settings import Settings

# (tokens de entrada, tokens de saída) assumidos por chamada quando ainda não há
# nenhuma chamada real desse tier no histórico — únicos números "chutados" desta tela,
# e documentados como tal. Ordem de grandeza: tier1 é um título+resumo curto; tier2/
# pra_b/pra_c leem o texto inteiro do documento/evidência.
TOKENS_ASSUMIDOS: dict[int, tuple[int, int]] = {
    1: (300, 50),
    2: (900, 300),
    3: (900, 300),
    5: (700, 250),
}


def saude_sistema(settings: Settings) -> tuple[str, list[str]]:
    """Mesma checagem de `synditracker doctor`, condensada num semáforo de 3 estados.
    'erro' só quando um arquivo de config está com sintaxe/schema inválido — algo que
    quebraria o próprio botão se a pessoa clicasse sem avisar antes."""
    itens: list[str] = []
    nivel = "ok"

    if not settings.openrouter_api_key:
        itens.append("Nenhuma chave de acesso configurada para o serviço de leitura.")
        nivel = "atencao"

    try:
        sources = load_sources(settings.sources_path)
        if not any(f.ativa for f in sources.fontes):
            itens.append("Nenhuma fonte ativa cadastrada.")
            nivel = "atencao" if nivel == "ok" else nivel
    except RegistryError as exc:
        itens.append(f"Registro de fontes com problema: {exc}")
        nivel = "erro"

    try:
        load_gazetteer(settings.gazetteer_path)
    except GazetteerError as exc:
        itens.append(f"Configuração do filtro com problema: {exc}")
        nivel = "erro"

    try:
        load_tiers(settings.tiers_path)
    except RouterError as exc:
        itens.append(f"Configuração do serviço de leitura com problema: {exc}")
        nivel = "erro"

    return nivel, itens


def estimar_custo_busca(
    conn: sqlite3.Connection, settings: Settings, pendentes: repo.PendentesDB
) -> float:
    por_tier = {1: pendentes.tier1, 2: pendentes.tier2, 3: pendentes.pra_b, 5: pendentes.pra_c}
    if not any(por_tier.values()):
        return 0.0
    try:
        tiers_config = load_tiers(settings.tiers_path)
    except RouterError:
        return 0.0

    total = 0.0
    for tier, n in por_tier.items():
        if n == 0:
            continue
        media = repo.custo_medio_por_chamada(conn, tier=tier)
        if media is None:
            try:
                alvo = resolver_tier(tiers_config, tier)
            except RouterError:
                continue
            tin, tout = TOKENS_ASSUMIDOS[tier]
            media = (
                calcular_custo_usd(
                    tokens_in=tin, tokens_cache_read=0, tokens_out=tout,
                    precos=alvo.preco_usd_por_milhao,
                )
                or 0.0
            )
        total += media * n
    return total


def _decorrido_fmt(iniciado_em: str) -> str:
    inicio = datetime.fromisoformat(iniciado_em)
    segundos = max(0, int((datetime.now(UTC) - inicio).total_seconds()))
    minutos, resto = divmod(segundos, 60)
    return f"{minutos} min {resto:02d} s" if minutos else f"{resto} s"


def _percentual(job: JobState) -> int:
    """Concluídas contam 1 inteiro; a etapa rodando conta sua fração atual/total (ou
    0.5 se ainda não tem progresso granular, ex.: campanha) — só para a barra de cima,
    a lista de etapas individual é que carrega o detalhe de verdade."""
    if not job.etapas:
        return 0
    pontos = 0.0
    for e in job.etapas:
        if e.status == "concluida":
            pontos += 1
        elif e.status == "rodando":
            pontos += (e.atual / e.total) if e.total else 0.5
    return round(100 * pontos / len(job.etapas))


def contexto_trabalho(request: Request) -> dict[str, object]:
    """Contexto do cartão de trabalho (`partials/_trabalho_card.html`) — chamado tanto
    pela tela Início (embutido na primeira carga) quanto pelas rotas de
    routes/trabalho.py (iniciar/cancelar/status), para as duas nunca desenharem o
    cartão de dois jeitos ligeiramente diferentes."""
    settings: Settings = request.app.state.settings
    job = request.app.state.jobs.estado()

    custo_estimado = 0.0
    decorrido = None
    percentual = 0
    if job is not None and job.status == "rodando":
        decorrido = _decorrido_fmt(job.iniciado_em)
        percentual = _percentual(job)
    else:
        conn = connect(settings.resolved_db_path)
        try:
            pendentes = repo.contagens_pendentes(conn)
            custo_estimado = estimar_custo_busca(conn, settings, pendentes)
        finally:
            conn.close()

    return {
        "job": job,
        "custo_estimado": custo_estimado,
        "decorrido": decorrido,
        "percentual": percentual,
    }
