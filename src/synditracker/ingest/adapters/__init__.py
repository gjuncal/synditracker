"""Tier 3 — adaptador por site. IMPLEMENTACAO_DESCOBERTA.md §5 e §7.3.

Escape hatch para sites que não cabem em `PlanoDeColeta` (SPA sem sitemap/listagem
estática). Regra dura: **JSON antes de JS, sempre** — `requer_js=True` só é aceito com
laudo mostrando os endpoints JSON testados e falhos. Playwright fica no extra `js`
(pyproject.toml), nunca em `dependencies` — nenhum adaptador aqui importa `playwright`
no topo do módulo; quem precisar faz o import dentro da função, condicionado a
`requer_js`, para que o pacote base não exija a dependência pesada.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from synditracker.ingest.fetch import Fetcher
from synditracker.models import PlanoDeColeta


@dataclass(frozen=True)
class ItemDescoberto:
    url: str
    titulo: str | None = None
    data_pub: str | None = None


class Adaptador(Protocol):
    @property
    def slug(self) -> str: ...

    @property
    def requer_js(self) -> bool: ...

    def listar(self, fetcher: Fetcher, plano: PlanoDeColeta) -> list[ItemDescoberto]: ...


_REGISTRO: dict[str, Adaptador] = {}


def registrar(adaptador: Adaptador) -> None:
    _REGISTRO[adaptador.slug] = adaptador


def obter(slug: str) -> Adaptador | None:
    return _REGISTRO.get(slug)


def _carregar_registrados() -> None:
    from synditracker.ingest.adapters import industriall

    registrar(industriall.ADAPTADOR)


_carregar_registrados()
