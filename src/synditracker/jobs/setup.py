"""Preparação inicial rodada pelo assistente de primeira execução
(review/routes/comecar.py, passo 3) — o equivalente web de `synditracker init`, mais o
pré-carregamento do modelo de embeddings.

Por que isso é um trabalho rastreado (jobs/runner.py) e não só uma chamada síncrona no
handler da rota: o download do modelo de embeddings leva dezenas de segundos na
primeira vez (cluster/embeddings.py) — sem barra de progresso isso é indistinguível de
travamento numa página web, ao contrário de um terminal onde esperar é normal.
"""

from __future__ import annotations

import threading

from synditracker.cluster.embeddings import GeradorEmbeddings
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.filter.gazetteer import GazetteerError, load_gazetteer
from synditracker.ingest.registry import RegistryError, load_sources, sync_to_db
from synditracker.jobs.runner import EtapaState, JobState
from synditracker.resolve.entities import seed_from_gazetteer
from synditracker.settings import Settings

TITULO = "Preparando o SyndiTracker"

_ETAPAS: tuple[tuple[str, str], ...] = (
    ("banco", "Preparando o banco de dados"),
    ("fontes", "Carregando fontes e vocabulário"),
    ("leitor", "Preparando o leitor de textos"),
)


def etapas_iniciais() -> list[EtapaState]:
    return [EtapaState(chave=chave, rotulo=rotulo) for chave, rotulo in _ETAPAS]


def _etapa(estado: JobState, chave: str) -> EtapaState:
    return next(e for e in estado.etapas if e.chave == chave)


def rodar_preparacao(estado: JobState, cancelar: threading.Event, settings: Settings) -> None:
    etapa = _etapa(estado, "banco")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        aplicadas = apply_migrations(conn)
        etapa.detalhe = (
            f"{len(aplicadas)} migração(ões) aplicada(s)" if aplicadas else "já atualizado"
        )
        etapa.status = "concluida"

        etapa = _etapa(estado, "fontes")
        etapa.status = "rodando"
        n_fontes = 0
        try:
            sources = load_sources(settings.sources_path)
            n_fontes = sync_to_db(conn, sources)
        except RegistryError as exc:
            estado.avisos.append(f"Registro de fontes não carregado: {exc}")
        try:
            gazetteer_config = load_gazetteer(settings.gazetteer_path)
            seed_from_gazetteer(conn, gazetteer_config)
        except GazetteerError as exc:
            estado.avisos.append(f"Vocabulário de filtro não carregado: {exc}")
        etapa.detalhe = f"{n_fontes} fonte(s)"
        etapa.status = "concluida"
    finally:
        conn.close()

    etapa = _etapa(estado, "leitor")
    etapa.status = "rodando"
    gerador = GeradorEmbeddings(cache_dir=settings.data_dir / "embeddings_cache")
    etapa.detalhe = gerador.nome_modelo
    etapa.status = "concluida"
    estado.status = "concluido"
