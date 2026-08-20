"""Guarda estrutural contra a entidade `Pessoa` — LGPD art. 5º II / GDPR art. 9º.

Filiação sindical é dado pessoal sensível por definição legal explícita. A mitigação
arquitetural é não ter, em lugar nenhum do schema ou dos modelos de domínio, uma tabela
ou campo que represente um indivíduo. Este módulo é um scanner literal — sem NLP, sem
heurística — porque a garantia que importa aqui é "não existe", não "é raro".

Ver CLAUDE.md (Restrições duras) e IMPLEMENTATION_PLAN.md §3.2.
"""

from __future__ import annotations

import importlib
import pkgutil
import re
import sqlite3
from dataclasses import dataclass
from types import ModuleType

from pydantic import BaseModel

TERMOS_BANIDOS: tuple[str, ...] = (
    "pessoa",
    "cpf",
    "passaporte",
    "trabalhador_nome",
    "perfil_individual",
    "nome_completo",
    "individuo",
    "person",
    "worker_name",
)

_PATTERN = re.compile("|".join(re.escape(t) for t in TERMOS_BANIDOS), re.IGNORECASE)


@dataclass(frozen=True)
class Violacao:
    origem: str
    identificador: str

    def __str__(self) -> str:  # pragma: no cover - só para mensagens de erro legíveis
        return f"{self.origem}: {self.identificador!r}"


def escanear_nomes(nomes: list[str], *, origem: str) -> list[Violacao]:
    return [Violacao(origem, nome) for nome in nomes if _PATTERN.search(nome)]


def escanear_schema_sqlite(conn: sqlite3.Connection) -> list[Violacao]:
    violacoes: list[Violacao] = []
    tabelas = conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
        "AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    for row in tabelas:
        tabela = row["name"]
        violacoes.extend(escanear_nomes([tabela], origem="tabela"))
        for col in conn.execute(f"PRAGMA table_info({tabela})").fetchall():  # noqa: S608
            violacoes.extend(escanear_nomes([col["name"]], origem=f"coluna:{tabela}"))
    return violacoes


def _import_all_submodules(package: ModuleType) -> None:
    if not hasattr(package, "__path__"):
        return
    for module_info in pkgutil.walk_packages(package.__path__, prefix=f"{package.__name__}."):
        importlib.import_module(module_info.name)


def _all_pydantic_subclasses() -> set[type[BaseModel]]:
    subclasses: set[type[BaseModel]] = set()
    frontier: list[type[BaseModel]] = [BaseModel]
    while frontier:
        cls = frontier.pop()
        for sub in cls.__subclasses__():
            if sub not in subclasses:
                subclasses.add(sub)
                frontier.append(sub)
    return subclasses


def escanear_pacote_pydantic(package: ModuleType) -> list[Violacao]:
    """Importa todos os submódulos do pacote e varre os campos de todo BaseModel definido
    dentro dele. Restrito a classes cujo `__module__` pertence ao pacote — um BaseModel de
    dependência de terceiros (fastapi, pydantic-settings, instructor) não deve poder
    reprovar este guard."""
    _import_all_submodules(package)
    violacoes: list[Violacao] = []
    for cls in _all_pydantic_subclasses():
        if not cls.__module__.startswith(package.__name__):
            continue
        campos = list(cls.model_fields.keys())
        violacoes.extend(escanear_nomes(campos, origem=f"pydantic:{cls.__module__}.{cls.__name__}"))
    return violacoes
