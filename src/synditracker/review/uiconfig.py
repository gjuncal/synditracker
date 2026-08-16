"""Preferências da UI web — não são segredo (isso é `.env`), por isso vivem em JSON
solto em `data/`, não em variável de ambiente nem em tabela do banco.

Arquivo ausente = defaults (modo simples, sem teto de gasto) — não é erro, é o estado
de quem nunca abriu Configuração.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class UIConfig:
    modo_avancado: bool = False
    orcamento_mensal_usd: float | None = None


def carregar(path: Path) -> UIConfig:
    if not path.exists():
        return UIConfig()
    try:
        bruto = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return UIConfig()
    return UIConfig(
        modo_avancado=bool(bruto.get("modo_avancado", False)),
        orcamento_mensal_usd=bruto.get("orcamento_mensal_usd"),
    )


def salvar(path: Path, config: UIConfig) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(config), ensure_ascii=False, indent=2), encoding="utf-8")
