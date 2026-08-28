"""Semáforo de estado e estimativa de custo — compartilhados entre a tela Início
(routes/inicio.py), o fragmento do botão/progresso (routes/trabalho.py) e Configuração
(routes/config.py). Extraído para módulo próprio assim que o segundo chamador precisou
dos dois: senão vira o mesmo cálculo reimplementado duas vezes, que é exatamente o tipo
de duplicação que diverge silenciosamente depois.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Request

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.filter.gazetteer import GazetteerError, load_gazetteer
from synditracker.ingest.registry import RegistryError, load_sources
from synditracker.jobs.runner import JobState
from synditracker.llm.audit import calcular_custo_usd
from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.review import uiconfig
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


# Valores ASSUMIDOS enquanto não há varredura com fetch no histórico — únicos números
# chutados desta estimativa, e marcados como tal na tela ("estimativa inicial"). Ordem de
# grandeza vinda das primeiras execuções reais de 2026-08-27/28: 24 alvos renderam 72
# fetches e 6 documentos.
FETCHES_POR_ALVO_ASSUMIDO = 3.0
DOCUMENTOS_POR_ALVO_ASSUMIDO = 0.25

# Folga do teto de requisições sobre o consumo esperado — governa a SUGESTÃO e o AVISO,
# de propósito o mesmo número: a tela avisa exatamente quando o teto está abaixo do que
# ela recomenda, e não teria como dizer "precisaria de ~48" sem avisar em 40.
#
# 2× e não 1× porque a média esconde variância grande: alvo de consulta gasta 1 fetch,
# alvo de listagem expande e gasta várias. Medido em 2026-08-28 — a média das execuções
# deu 3,0 fetches por alvo, e a execução daquele dia gastou 5,0 e bateu o teto EXATO
# (40/40), parando antes de visitar o que foi pedido. Avisar só quando a MÉDIA estoura
# chegaria tarde para exatamente esse caso.
FOLGA_TETO = 2.0


@dataclass(frozen=True)
class EstimativaVarredura:
    """O que a tela mostra ao lado do botão de descoberta."""

    k_alvos: int
    orcamento_fetches: int
    documentos_esperados: int
    custo_usd: float
    fetches_esperados: int
    teto_aperta: bool
    medido: bool
    execucoes_medidas: int

    @property
    def teto_sugerido(self) -> int:
        return max(10, int(self.fetches_esperados * FOLGA_TETO))


def estimar_varredura(
    conn: sqlite3.Connection, settings: Settings, *, k_alvos: int, orcamento_fetches: int
) -> EstimativaVarredura:
    """Custo e adequação do orçamento, a partir do que as varreduras anteriores
    renderam de fato (`repo.rendimento_varreduras`).

    A busca em si é grátis — GDELT, Bing e Media Cloud não cobram por consulta. O custo
    é do **Sorter**, uma chamada de LLM por documento encontrado. Por isso a estimativa
    depende de quantos documentos os alvos rendem, e não de quantos alvos são visitados.
    """
    rendimento = repo.rendimento_varreduras(conn)
    if rendimento is not None and rendimento.documentos_por_alvo is not None:
        por_alvo_docs = rendimento.documentos_por_alvo
        por_alvo_fetch = rendimento.fetches_por_alvo or FETCHES_POR_ALVO_ASSUMIDO
        medido, execucoes = True, rendimento.execucoes
    else:
        por_alvo_docs = DOCUMENTOS_POR_ALVO_ASSUMIDO
        por_alvo_fetch = FETCHES_POR_ALVO_ASSUMIDO
        medido, execucoes = False, 0

    documentos = round(k_alvos * por_alvo_docs)
    fetches = round(k_alvos * por_alvo_fetch)

    media = repo.custo_medio_por_chamada(conn, tier=4)
    if media is None:
        try:
            alvo = resolver_tier(load_tiers(settings.tiers_path), 4)
            tin, tout = TOKENS_ASSUMIDOS[2]  # Sorter lê o texto inteiro, como o Tier 2
            media = (
                calcular_custo_usd(
                    tokens_in=tin, tokens_cache_read=0, tokens_out=tout,
                    precos=alvo.preco_usd_por_milhao,
                )
                or 0.0
            )
        except (RouterError, KeyError):
            media = 0.0

    return EstimativaVarredura(
        k_alvos=k_alvos, orcamento_fetches=orcamento_fetches,
        documentos_esperados=documentos, custo_usd=media * documentos,
        fetches_esperados=fetches,
        # "Aperta" = o teto provavelmente corta antes de visitar todos os alvos. Não é
        # erro (o orçamento existe para isso), mas o usuário precisa saber que pediu 50
        # lugares e vai visitar 20.
        teto_aperta=orcamento_fetches < max(10, int(fetches * FOLGA_TETO)),
        medido=medido, execucoes_medidas=execucoes,
    )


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

    # A varredura é o único trabalho cujo orçamento fica na TELA e não no código: ela
    # bate em sites de terceiros, e quem clica precisa ver quanto vai bater.
    config_ui = uiconfig.carregar(settings.ui_config_path)
    conn = connect(settings.resolved_db_path)
    try:
        estimativa = estimar_varredura(
            conn, settings,
            k_alvos=config_ui.k_alvos_varredura,
            orcamento_fetches=config_ui.orcamento_fetches_varredura,
        )
    finally:
        conn.close()
    return {
        "job": job,
        "estimativa_varredura": estimativa,
        "custo_estimado": custo_estimado,
        "decorrido": decorrido,
        "percentual": percentual,
        "orcamento_fetches_varredura": config_ui.orcamento_fetches_varredura,
        "k_alvos_varredura": config_ui.k_alvos_varredura,
    }
