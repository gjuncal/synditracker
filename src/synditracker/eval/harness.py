"""Roda o pipeline contra o gold standard e reporta métricas por tier.
IMPLEMENTATION_PLAN.md §7 M4 / M0.

`gold/eventos/*.json` é o artefato central da Fase 0 (M0) — ver `gold/README.md` para o
protocolo de verificação (modelo: Cornell/Illinois Labor Action Tracker). Este módulo tem
que funcionar e reportar com clareza quando o diretório está vazio, não fingir que há dado.

Formato de cada `gold/eventos/*.json`:
{
  "id": "identificador único legível, ex.: 'map-2023-de-warehouse-strike'",
  "documento_texto": "resumo do coder a partir da fonte primária (ver gold/README.md —
                       não é raspagem bruta nesta rodada)",
  "documento_titulo": "título, opcional",
  "documento_idioma": "en",
  "fonte_url": "https://... — obrigatório, todo evento do gold tem que ser checável",
  "fonte_publisher": "quem publicou a fonte primária",
  "data_publicacao": "2023-11-24, opcional",
  "tier1_esperado": true,
  "tier2_esperado": { ... campos de ExtracaoEvento, opcional },
  "notas_verificacao": "corroboração, ambiguidade de categoria, o que motivou a decisão"
}

O gold do M0 é só de eventos REAIS (positivos) — "codifique 30 eventos à mão". Sem
exemplos negativos, a métrica de Tier 1 que dá para calcular é recall (dos eventos reais,
quantos o pipeline teria mantido vivos), não precisão.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from synditracker.llm.schemas import ExtracaoEvento


class GoldError(Exception):
    pass


class GoldEvento(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    documento_texto: str
    documento_titulo: str | None = None
    documento_idioma: str = "en"
    fonte_url: str = Field(description="Proveniência obrigatória — todo evento do gold é checável.")
    fonte_publisher: str
    data_publicacao: str | None = None
    tier1_esperado: bool = True
    tier2_esperado: ExtracaoEvento | None = None
    notas_verificacao: str | None = None


def carregar_gold(gold_dir: Path) -> list[GoldEvento]:
    """Nunca levanta por gold vazio/ausente — só por JSON malformado (isso é erro real)."""
    eventos_dir = gold_dir / "eventos"
    if not eventos_dir.exists():
        return []
    eventos: list[GoldEvento] = []
    for path in sorted(eventos_dir.glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        try:
            eventos.append(GoldEvento.model_validate(raw))
        except ValidationError as exc:
            raise GoldError(f"gold inválido ({path}):\n{exc}") from exc
    return eventos


@dataclass(frozen=True)
class RelatorioTier1:
    total: int
    corretos: int
    falhas: tuple[str, ...]  # ids dos eventos gold onde o modelo discordou

    @property
    def recall(self) -> float | None:
        return (self.corretos / self.total) if self.total else None


def avaliar_tier1(
    gold: list[GoldEvento],
    classificar: Callable[[GoldEvento], bool],
) -> RelatorioTier1:
    """`classificar` isola a chamada de LLM — em teste, injete um fake; em produção,
    injete algo que chama `llm.client.extract` de verdade. Sem essa injeção o harness
    dependeria de rede/chave para ser sequer importável."""
    falhas: list[str] = []
    corretos = 0
    for evento in gold:
        previsto = classificar(evento)
        if previsto == evento.tier1_esperado:
            corretos += 1
        else:
            falhas.append(evento.id)
    return RelatorioTier1(total=len(gold), corretos=corretos, falhas=tuple(falhas))
