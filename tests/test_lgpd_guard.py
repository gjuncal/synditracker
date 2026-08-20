"""Sem entidade `Pessoa` — restrição jurídica dura (CLAUDE.md). Este teste falha o build
se um campo ou tabela de dado pessoal individual for introduzido em qualquer camada."""

from __future__ import annotations

import sqlite3

import synditracker
from synditracker.lgpd_guard import escanear_nomes, escanear_pacote_pydantic, escanear_schema_sqlite


def test_schema_real_nao_tem_termos_banidos(migrated_conn: sqlite3.Connection) -> None:
    violacoes = escanear_schema_sqlite(migrated_conn)
    assert violacoes == [], f"schema com dado pessoal potencial: {violacoes}"


def test_modelos_pydantic_reais_nao_tem_termos_banidos() -> None:
    violacoes = escanear_pacote_pydantic(synditracker)
    assert violacoes == [], f"modelo Pydantic com dado pessoal potencial: {violacoes}"


def test_guard_detecta_violacao_deliberada() -> None:
    """Prova negativa: o scanner realmente pega o termo, não é um no-op que sempre passa."""
    violacoes = escanear_nomes(
        ["organizacao_id", "trabalhador_nome", "confianca"], origem="teste"
    )
    assert [v.identificador for v in violacoes] == ["trabalhador_nome"]


def test_guard_nao_falso_positiva_em_termos_legitimos() -> None:
    violacoes = escanear_nomes(
        ["organizacao_id", "campanha_id", "codificador_id", "evidencia_coordenacao"],
        origem="teste",
    )
    assert violacoes == []
