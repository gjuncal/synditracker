"""Orquestra a criação auditável de rodadas de QA."""

from __future__ import annotations

import random
import sqlite3

from synditracker.db import repo
from synditracker.sample.qa import UnidadeAmostravel, selecionar_dirigido, sortear

POLITICA_QA_VERSAO = "m3-v1"


def criar_rodada(
    conn: sqlite3.Connection,
    *,
    tipo: str,
    semente: int,
    criada_em: str,
    criada_por: str,
    fracao_alvo: float = 0.05,
    n_min: int = 5,
    limite_dirigido: int = 50,
) -> tuple[int, int, int]:
    """Cria uma rodada e devolve ``(id, população elegível, selecionados)``."""
    populacao = repo.populacao_qa(conn)
    unidades = [
        UnidadeAmostravel(
            evento_id=item.evento_id,
            estrato=item.estrato,
            proposta_id=item.proposta_id,
            criterios_dirigidos=item.criterios_dirigidos,
        )
        for item in populacao
    ]
    if tipo == "probabilistica":
        itens = sortear(
            unidades, rng=random.Random(semente), fracao_alvo=fracao_alvo, n_min=n_min
        )
        semente_persistida: int | None = semente
    elif tipo == "dirigida":
        itens = selecionar_dirigido(unidades, limite=limite_dirigido)
        semente_persistida = None
    else:
        raise ValueError(f"tipo de rodada inválido: {tipo!r}")

    rodada_id = repo.criar_rodada_qa(
        conn,
        tipo=tipo,
        tarefa="categoria_repertorio",
        populacao=populacao,
        itens=list(itens),
        semente=semente_persistida,
        politica_versao=POLITICA_QA_VERSAO,
        criada_em=criada_em,
        criada_por=criada_por,
    )
    return rodada_id, len(populacao), len(itens)
