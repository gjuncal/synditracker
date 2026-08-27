"""Chave de blocagem para clusterização de eventos (IMPLEMENTATION_PLAN.md §7 M5).

Blocagem por (empresa, país, janela temporal) — DESIGN.md §4. País entra na chave
porque `Evento` é granularidade por país; transnacionalidade é atributo de `Campanha`
(M6), derivado por *junção* entre Eventos de países diferentes — nunca fundido dentro
do próprio Evento (CLAUDE.md, decisão travada #3). Blocagem existe só para reduzir o
universo de pares antes de gastar cosseno de embedding — não é a decisão final.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

JANELA_PADRAO_DIAS = 5


@dataclass(frozen=True)
class ChaveBloco:
    empresa_id: int
    pais: str
    bucket_inicio: str  # ISO-8601, início do bucket de N dias — não é a data do evento

    def deslocar(self, n_buckets: int, janela_dias: int) -> ChaveBloco:
        inicio = date.fromisoformat(self.bucket_inicio) + timedelta(days=n_buckets * janela_dias)
        return ChaveBloco(
            empresa_id=self.empresa_id, pais=self.pais, bucket_inicio=inicio.isoformat()
        )


class DataDeEventoInvalida(ValueError):
    """Data que não é ISO-8601 completa. Existe para quem chama poder PULAR o evento em
    vez de derrubar o estágio: antes de 2026-08-25 um único `data_evento` com precisão
    parcial vindo do LLM ("2025-07") abortava a cadeia inteira da UI."""


def _bucket_inicio(data_evento: str, janela_dias: int) -> str:
    try:
        d = date.fromisoformat(data_evento[:10])  # aceita ISO-8601 com ou sem horário
    except ValueError as exc:
        raise DataDeEventoInvalida(f"data de evento não é ISO-8601: {data_evento!r}") from exc
    epoca = date(1970, 1, 1)
    indice_bucket = (d - epoca).days // janela_dias
    return (epoca + timedelta(days=indice_bucket * janela_dias)).isoformat()


def chave_bloco(
    *, empresa_id: int, pais: str, data_evento: str, janela_dias: int = JANELA_PADRAO_DIAS
) -> ChaveBloco:
    return ChaveBloco(
        empresa_id=empresa_id, pais=pais, bucket_inicio=_bucket_inicio(data_evento, janela_dias)
    )


def blocos_candidatos(
    chave: ChaveBloco, *, janela_dias: int = JANELA_PADRAO_DIAS
) -> list[ChaveBloco]:
    """Bucket fixo tem um problema de borda conhecido: duas datas a 2 dias uma da outra
    podem cair em buckets diferentes se estiverem nos lados opostos de um limite de
    bucket. Em vez de complicar a bucketização, olhamos o bucket vizinho de cada lado —
    barato e resolve a borda sem introduzir janela deslizante de verdade."""
    return [chave.deslocar(-1, janela_dias), chave, chave.deslocar(1, janela_dias)]
