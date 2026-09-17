"""Resolução de entidade — limiar calibrado contra pares reais de alias do gazetteer
(ver docstring de resolve/entities.py). Os testes de similaridade documentam a limitação
estrutural encontrada (siglas não resolvem por trigram puro), não escondem."""

from __future__ import annotations

import sqlite3

from synditracker.resolve.entities import (
    resolver_empresa,
    resolver_organizacao,
    seed_from_gazetteer,
    similaridade_trigram,
)
from synditracker.settings import get_settings


def test_similaridade_alta_para_variacoes_pequenas() -> None:
    assert similaridade_trigram("UNI Global Union", "UNI Global") > 0.6
    assert similaridade_trigram("Whole Foods", "Whole Foods Market") > 0.5


def test_similaridade_baixa_para_entidades_diferentes() -> None:
    assert similaridade_trigram("UNI Global Union", "Teamsters") < 0.1
    assert similaridade_trigram("Amazon", "Whole Foods") < 0.1


def test_limitacao_conhecida_sigla_nao_resolve_por_trigram() -> None:
    """Documenta a limitação, não a esconde: sigla não compartilha trigrama com o nome
    por extenso. É por isso que seed_from_gazetteer() existe — resolve via alias
    curado, não via fuzzy match nesse caso."""
    assert similaridade_trigram("Amazon Web Services", "AWS") < 0.2


def test_resolver_empresa_cria_na_primeira_vez_e_casa_depois(
    migrated_conn: sqlite3.Connection,
) -> None:
    id1 = resolver_empresa(migrated_conn, "Amazon")
    id2 = resolver_empresa(migrated_conn, "Amazon")  # repetição exata
    id3 = resolver_empresa(migrated_conn, "amazon")  # case diferente, normaliza igual
    assert id1 == id2 == id3

    row = migrated_conn.execute("SELECT COUNT(*) AS n FROM empresa").fetchone()
    assert row["n"] == 1


def test_resolver_empresa_variacao_pequena_casa_com_existente(
    migrated_conn: sqlite3.Connection,
) -> None:
    id1 = resolver_empresa(migrated_conn, "Whole Foods")
    id2 = resolver_empresa(migrated_conn, "Whole Foods Market")
    assert id1 == id2


def test_resolver_empresa_entidade_diferente_cria_linha_nova(
    migrated_conn: sqlite3.Connection,
) -> None:
    id1 = resolver_empresa(migrated_conn, "Amazon")
    id2 = resolver_empresa(migrated_conn, "Whole Foods")
    assert id1 != id2
    row = migrated_conn.execute("SELECT COUNT(*) AS n FROM empresa").fetchone()
    assert row["n"] == 2


def test_resolver_organizacao_grava_nivel(migrated_conn: sqlite3.Connection) -> None:
    org_id = resolver_organizacao(migrated_conn, "UNI Global Union", nivel="internacional")
    row = migrated_conn.execute(
        "SELECT nivel, tipo FROM organizacao WHERE id = ?", (org_id,)
    ).fetchone()
    assert row["nivel"] == "internacional"
    assert row["tipo"] == "sindicato"


def test_resolver_organizacao_preserva_tipo_extraido(
    migrated_conn: sqlite3.Connection,
) -> None:
    org_id = resolver_organizacao(
        migrated_conn, "Aliança Global X", nivel="internacional", tipo="rede_alianca"
    )
    row = migrated_conn.execute(
        "SELECT tipo FROM organizacao WHERE id = ?", (org_id,)
    ).fetchone()
    assert row["tipo"] == "rede_alianca"


def test_seed_from_gazetteer_real_e_idempotente(migrated_conn: sqlite3.Connection) -> None:
    from synditracker.filter.gazetteer import load_gazetteer

    settings = get_settings()
    gazetteer = load_gazetteer(settings.gazetteer_path)

    seed_from_gazetteer(migrated_conn, gazetteer)
    n_empresas_1 = migrated_conn.execute("SELECT COUNT(*) AS n FROM empresa").fetchone()["n"]
    n_orgs_1 = migrated_conn.execute("SELECT COUNT(*) AS n FROM organizacao").fetchone()["n"]
    assert n_empresas_1 == len(gazetteer.empresas)
    assert n_orgs_1 == len(gazetteer.sindicatos_atores)
    uni = migrated_conn.execute(
        "SELECT tipo FROM organizacao WHERE nome = 'UNI Global Union'"
    ).fetchone()
    assert uni["tipo"] == "federacao_confederacao"

    seed_from_gazetteer(migrated_conn, gazetteer)  # rerun não deve duplicar
    n_empresas_2 = migrated_conn.execute("SELECT COUNT(*) AS n FROM empresa").fetchone()["n"]
    n_orgs_2 = migrated_conn.execute("SELECT COUNT(*) AS n FROM organizacao").fetchone()["n"]
    assert n_empresas_2 == n_empresas_1
    assert n_orgs_2 == n_orgs_1


def test_blocagem_por_nivel_impede_fusao_entre_niveis_diferentes(
    migrated_conn: sqlite3.Connection,
) -> None:
    """PRECOLETA.md §6.1: mundo aberto com milhares de organizações torna colisão de
    trigrama entre entidades DISTINTAS mais provável — blocagem por nível reduz isso.
    Um sindicato local com nome parecido a uma organização internacional não deve
    fundir com ela, mesmo que a similaridade textual passe do limiar."""
    id_internacional = resolver_organizacao(
        migrated_conn, "Federação Bancária Internacional", nivel="internacional"
    )
    id_local = resolver_organizacao(
        migrated_conn, "Federação Bancária Internacional", nivel="local"
    )
    assert id_internacional != id_local

    row = migrated_conn.execute("SELECT COUNT(*) AS n FROM organizacao").fetchone()
    assert row["n"] == 2


def test_blocagem_por_nivel_ainda_funde_dentro_do_mesmo_nivel(
    migrated_conn: sqlite3.Connection,
) -> None:
    id1 = resolver_organizacao(migrated_conn, "UNI Global Union", nivel="internacional")
    id2 = resolver_organizacao(migrated_conn, "UNI Global", nivel="internacional")
    assert id1 == id2


def test_seed_from_gazetteer_permite_resolver_sigla_via_alias(
    migrated_conn: sqlite3.Connection,
) -> None:
    """A limitação do trigram puro (test_limitacao_conhecida_sigla_nao_resolve_por_trigram)
    é resolvida pelo alias curado, uma vez semeado."""
    from synditracker.filter.gazetteer import load_gazetteer

    settings = get_settings()
    gazetteer = load_gazetteer(settings.gazetteer_path)
    seed_from_gazetteer(migrated_conn, gazetteer)

    id_por_nome_completo = resolver_empresa(migrated_conn, "Amazon Web Services")
    id_por_sigla = resolver_empresa(migrated_conn, "AWS")
    assert id_por_nome_completo == id_por_sigla
