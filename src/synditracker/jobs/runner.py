"""Motor de trabalhos da UI web — um trabalho ativo por vez, com progresso e
cancelamento. Plano de UI, Decisão 3 ("toda execução é visível e cancelável").

Não há fila nem thread consumidora persistente: como só um trabalho roda por vez
(DECISÃO 5 do plano — "botão desabilitado enquanto houver trabalho ativo"), `iniciar()`
simplesmente recusa uma segunda chamada enquanto a primeira está `rodando` e, quando
livre, sobe uma `threading.Thread` nova. Mais simples que uma fila real, e suficiente
porque nunca há mais de um item para enfileirar.

Cancelar não mata a thread — levanta uma `threading.Event` que o corpo do trabalho
(jobs/pipeline.py, e os estágios em jobs/stages.py) checa entre um item e o próximo.
O que já foi processado permanece gravado.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal

JobStatus = Literal["rodando", "concluido", "cancelado", "erro"]
EtapaStatus = Literal["pendente", "rodando", "concluida", "erro"]


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class EtapaState:
    chave: str
    rotulo: str
    status: EtapaStatus = "pendente"
    atual: int = 0
    total: int = 0
    detalhe: str = ""


@dataclass
class JobState:
    """Mutada in-place pela thread do trabalho enquanto roda — quem lê (as rotas
    HTTP) só faz `dataclasses.replace`-free leitura direta dos campos; não há cópia
    defensiva porque o pior caso de uma leitura no meio de uma escrita é um número
    de progresso um instante desatualizado, nunca um estado inconsistente que quebre
    algo (cada campo é escrito por uma atribuição atômica do GIL)."""

    titulo: str
    etapas: list[EtapaState]
    status: JobStatus = "rodando"
    iniciado_em: str = field(default_factory=_agora)
    concluido_em: str | None = None
    custo_usd: float = 0.0
    erro: str | None = None
    erro_codigo: str | None = None
    avisos: list[str] = field(default_factory=list)


CorpoTrabalho = Callable[[JobState, threading.Event], None]


class JobManager:
    """Uma instância por processo (`review/app.py` a guarda em `app.state.jobs`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._estado: JobState | None = None
        self._cancelar = threading.Event()

    def estado(self) -> JobState | None:
        with self._lock:
            return self._estado

    def esta_rodando(self) -> bool:
        with self._lock:
            return self._estado is not None and self._estado.status == "rodando"

    def iniciar(self, *, titulo: str, etapas: list[EtapaState], corpo: CorpoTrabalho) -> bool:
        """`corpo` roda numa thread daemon nova. Retorna False sem fazer nada se já
        houver um trabalho `rodando` — a rota chamadora decide como comunicar isso
        (o botão já vem desabilitado nesse estado, então é defesa em profundidade,
        não o caminho esperado)."""
        with self._lock:
            if self._estado is not None and self._estado.status == "rodando":
                return False
            self._cancelar = threading.Event()
            cancelar = self._cancelar
            estado = JobState(titulo=titulo, etapas=etapas)
            self._estado = estado

        def _run() -> None:
            try:
                corpo(estado, cancelar)
            except Exception as exc:  # noqa: BLE001 — job precisa terminar com status de erro, não travar a thread
                estado.status = "erro"
                estado.erro = str(exc)
            finally:
                if estado.status == "rodando":
                    estado.status = "concluido"
                estado.concluido_em = _agora()

        threading.Thread(target=_run, daemon=True, name=f"synditracker-job:{titulo}").start()
        return True

    def cancelar_atual(self) -> bool:
        with self._lock:
            if self._estado is None or self._estado.status != "rodando":
                return False
            self._cancelar.set()
            return True
