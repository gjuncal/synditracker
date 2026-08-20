"""Provedor de busca GDELT DOC 2.0 — modalidade Consulta. IMPLEMENTACAO_DESCOBERTA.md §5.6.

Verificado ao vivo em 2026-08-05 (PRECOLETA.md §3.1): responde JSON sem chave, e
`sourcelang:` funciona de verdade (multilíngue). Dois achados viram requisito aqui:

1. **Janela rolante de 3 meses** no DOC API — serve varredura semanal, NÃO serve
   backfill histórico (`JANELA_MAX_DIAS` documenta o teto, não impõe — quem chama
   decide `timespan`).
2. **Rate limit real, não documentado** — HTTP 429 recebido ao vivo nesta sessão.
   `buscar()` NUNCA faz retry: devolve `status="429"` e quem chama (discover/sweep.py)
   decide o backoff. Bater mais forte é o comportamento errado.

GDELT já está no DESIGN.md §2 como "não reinventar" (CAMEO 143 = conduct strike or
boycott). `ProvedorBusca` existe para que um segundo provedor (busca paga) possa entrar
depois sem mudar quem chama.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

import httpx

BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
JANELA_MAX_DIAS = 90
MAXRECORDS_TETO = 250


@dataclass(frozen=True)
class ArtigoBusca:
    url: str
    titulo: str | None
    idioma: str | None
    pais_fonte: str | None
    publicado_em: str | None


@dataclass(frozen=True)
class ResultadoBusca:
    status: str  # "ok" | "429" | "erro"
    artigos: tuple[ArtigoBusca, ...] = ()
    erro: str | None = None


class ProvedorBusca(Protocol):
    @property
    def nome(self) -> str: ...

    def buscar(
        self,
        consulta: str,
        *,
        idioma: str | None = None,
        maxrecords: int = 75,
        timespan: str = "7d",
    ) -> ResultadoBusca: ...


class GdeltDoc:
    nome = "gdelt"

    def __init__(self, *, client: httpx.Client | None = None, timeout: float = 20.0) -> None:
        self._client = client or httpx.Client(timeout=timeout)
        self._client_proprio = client is None

    def close(self) -> None:
        if self._client_proprio:
            self._client.close()

    def buscar(
        self,
        consulta: str,
        *,
        idioma: str | None = None,
        maxrecords: int = 75,
        timespan: str = "7d",
    ) -> ResultadoBusca:
        query = f"{consulta} sourcelang:{idioma}" if idioma else consulta
        params = {
            "query": query,
            "mode": "artlist",
            "maxrecords": str(min(maxrecords, MAXRECORDS_TETO)),
            "format": "json",
            "timespan": timespan,
        }
        try:
            resp = self._client.get(BASE_URL, params=params)
        except httpx.HTTPError as exc:
            return ResultadoBusca(status="erro", erro=str(exc))

        if resp.status_code == 429:
            return ResultadoBusca(status="429", erro="rate limit do GDELT (não documentado)")
        if resp.is_error:
            return ResultadoBusca(status="erro", erro=f"HTTP {resp.status_code}")

        try:
            dado = json.loads(resp.content)
        except (json.JSONDecodeError, ValueError) as exc:
            return ResultadoBusca(status="erro", erro=f"resposta não é JSON válido: {exc}")

        artigos = tuple(
            ArtigoBusca(
                url=str(item["url"]),
                titulo=item.get("title"),
                idioma=item.get("language"),
                pais_fonte=item.get("sourcecountry"),
                publicado_em=item.get("seendate"),
            )
            for item in dado.get("articles", [])
            if isinstance(item, dict) and item.get("url")
        )
        return ResultadoBusca(status="ok", artigos=artigos)
