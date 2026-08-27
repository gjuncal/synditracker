"""Coleta automática — o relógio que dispara a cadeia de rotina sem ninguém clicar.

Divisão de trabalho deliberada, e é ela que mantém este arquivo pequeno:

- **O agendador é burro.** Ele só sabe "já passou `intervalo_h` desde a última vez?".
  Nenhuma inteligência sobre quais fontes valem a pena, nenhuma janela, nenhum bandit.
- **A educação mora na `cadencia_h` de cada fonte** (`repo.fontes_ativas_por_tier(...,
  vencidas_em=...)`). Um ciclo automático de hora em hora não vira 24 batidas por dia
  num feed diário: o ciclo roda, e o feed simplesmente não está vencido ainda.

Isso é o que permite ligar um intervalo curto sem virar abuso, e é por isso que a
cadência precisou deixar de ser configuração morta antes desta função existir.

Não enfileira. Se já existe trabalho rodando (o humano clicou "Buscar novidades", ou o
ciclo anterior ainda não terminou), o tick reporta `ocupado` e vai embora — a mesma
DECISÃO 5 do plano de UI que `JobManager` já implementa ("um trabalho por vez"). Sem
fila, um ciclo perdido é só um ciclo perdido; com fila, uma noite de app aberto e rede
caída acordaria de manhã com dezenas de execuções empilhadas.

Também não gasta o que não pode: se o teto mensal já foi alcançado, o tick nem começa
(`orcamento`). Sem essa checagem o agendador entraria em looping caro — cada ciclo
subindo o pipeline até o primeiro estágio de LLM só para morrer no mesmo teto.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.jobs import pipeline
from synditracker.jobs.runner import JobManager, JobState
from synditracker.review import uiconfig
from synditracker.settings import Settings

Motivo = Literal["iniciado", "cedo", "ocupado", "desligado", "orcamento"]

TITULO_JOB = "Buscando novidades (automático)"

# Espera entre uma checagem e outra. Não é o intervalo da coleta — é só a resolução do
# relógio: com 60 s, um intervalo de 1 h dispara com no máximo um minuto de atraso.
INTERVALO_TICK_S = 60.0

# Carência depois que o app sobe, antes do primeiro ciclo automático. Existe para que
# abrir o programa não signifique disputa entre a primeira tela e uma rodada de rede —
# e porque quem abre o app muitas vezes vai clicar em "Buscar novidades" em seguida.
CARENCIA_INICIAL = timedelta(minutes=2)

INTERVALO_MIN_H = 1
INTERVALO_MAX_H = 168  # uma semana


@dataclass(frozen=True)
class ResultadoTick:
    motivo: Motivo
    proxima_em: str | None


@dataclass(frozen=True)
class EstadoAgendador:
    """O que a UI mostra. Separado de `ResultadoTick` porque tick é o que ACONTECEU
    num instante e isto é o que VALE agora — a tela precisa do segundo."""

    ligado: bool
    intervalo_h: int
    proxima_em: str | None
    ultima_em: str | None
    ultimo_motivo: Motivo | None


def normalizar_intervalo(horas: int) -> int:
    return max(INTERVALO_MIN_H, min(INTERVALO_MAX_H, horas))


class Agendador:
    """Uma instância por processo (`review/app.py` a guarda em `app.state.agendador`).

    A configuração é relida a cada tick, de propósito: ligar/desligar ou trocar o
    intervalo em Configuração passa a valer no ciclo seguinte, sem reiniciar o app.
    """

    def __init__(self, settings: Settings, jobs: JobManager) -> None:
        self._settings = settings
        self._jobs = jobs
        self._lock = threading.Lock()
        self._parar_evento = threading.Event()
        self._thread: threading.Thread | None = None
        self._proxima_em: datetime | None = None
        self._ultima_em: str | None = None
        self._ultimo_motivo: Motivo | None = None

    # ───────────────────────────── ciclo de vida ─────────────────────────────

    def iniciar(self) -> bool:
        """Sobe a thread do relógio. Idempotente: chamar duas vezes não cria duas.

        "Viva" não basta como teste: `parar()` só levanta o evento, e a thread ainda
        leva até um tick (60 s) para acordar e sair. Desligar e religar a coleta nesse
        intervalo — dois cliques seguidos em Configuração, que é exatamente o que
        alguém faz ao testar a opção — reusaria a thread condenada e deixaria a
        preferência ligada sem relógio nenhum atrás dela.
        """
        with self._lock:
            if self._esta_ativo_sem_lock():
                return False
            self._parar_evento = threading.Event()
            parar = self._parar_evento
            self._proxima_em = datetime.now(UTC) + CARENCIA_INICIAL
            thread = threading.Thread(
                target=self._laco, args=(parar,), daemon=True, name="synditracker-agendador"
            )
            self._thread = thread
        thread.start()
        return True

    def parar(self) -> None:
        with self._lock:
            self._parar_evento.set()
            self._proxima_em = None

    def esta_ativo(self) -> bool:
        with self._lock:
            return self._esta_ativo_sem_lock()

    def _esta_ativo_sem_lock(self) -> bool:
        """Chamado sempre com `self._lock` tomado. Uma thread com o evento levantado
        conta como INATIVA já: ela ainda pode levar até um tick para acordar e sair,
        mas para todo mundo que pergunta ela já parou."""
        if self._thread is None or not self._thread.is_alive():
            return False
        return not self._parar_evento.is_set()

    def _laco(self, parar: threading.Event) -> None:
        # `wait` em vez de `sleep`: parar() acorda a thread na hora, não daqui a um
        # minuto — importante para o app fechar sem pendurar.
        while not parar.wait(INTERVALO_TICK_S):
            with self._lock:
                # Uma thread substituída por `iniciar()` sai aqui, antes de mexer em
                # `_proxima_em` — senão a antiga e a nova disputariam o mesmo estado
                # durante o minuto em que as duas coexistem.
                if parar is not self._parar_evento:
                    return
            try:
                self.tick(datetime.now(UTC))
            except Exception:  # noqa: BLE001 — um tick ruim não pode matar o relógio
                continue

    # ─────────────────────────────── decisão ───────────────────────────────

    def estado(self) -> EstadoAgendador:
        config = uiconfig.carregar(self._settings.ui_config_path)
        with self._lock:
            proxima = self._proxima_em
            return EstadoAgendador(
                ligado=config.coleta_automatica,
                intervalo_h=normalizar_intervalo(config.intervalo_automatico_h),
                proxima_em=proxima.isoformat() if proxima and config.coleta_automatica else None,
                ultima_em=self._ultima_em,
                ultimo_motivo=self._ultimo_motivo,
            )

    def tick(self, agora: datetime) -> ResultadoTick:
        """Uma checagem do relógio. Público e sem efeito de thread para poder ser
        exercido direto no teste — a thread do `_laco` não faz nada além de chamar
        isto em intervalos."""
        config = uiconfig.carregar(self._settings.ui_config_path)

        if not config.coleta_automatica:
            return self._registrar("desligado", None)

        intervalo = normalizar_intervalo(config.intervalo_automatico_h)
        with self._lock:
            if self._proxima_em is None:
                # Ligada agora em Configuração (ou depois de um parar()): agenda a
                # primeira sem disparar já — mesma carência de quando o app sobe.
                self._proxima_em = agora + CARENCIA_INICIAL
            proxima = self._proxima_em

        if agora < proxima:
            return self._registrar("cedo", proxima)

        if self._jobs.esta_rodando():
            # Não avança `proxima_em`: assim que o trabalho atual liberar, o próximo
            # tick dispara. Perder o ciclo por estar ocupado seria pior que atrasá-lo.
            return self._registrar("ocupado", proxima)

        if self._teto_alcancado(config.orcamento_mensal_usd):
            # Reagenda mesmo assim — o teto é mensal, e a virada do mês tem que
            # destravar sozinha, sem alguém precisar lembrar de religar isto.
            return self._registrar("orcamento", self._reagendar(agora, intervalo))

        iniciou = self._jobs.iniciar(
            titulo=TITULO_JOB,
            etapas=pipeline.etapas_iniciais(),
            corpo=self._corpo,
        )
        if not iniciou:
            # Corrida com um clique humano entre `esta_rodando()` e aqui. Mesmo
            # tratamento de `ocupado`: não avança, tenta de novo no próximo tick.
            return self._registrar("ocupado", proxima)

        with self._lock:
            self._ultima_em = agora.isoformat()
        return self._registrar("iniciado", self._reagendar(agora, intervalo))

    def _corpo(self, estado: JobState, cancelar: threading.Event) -> None:
        pipeline.rodar_cadeia_rotina(estado, cancelar, self._settings, respeitar_cadencia=True)

    def _reagendar(self, agora: datetime, intervalo_h: int) -> datetime:
        proxima = agora + timedelta(hours=intervalo_h)
        with self._lock:
            self._proxima_em = proxima
        return proxima

    def _registrar(self, motivo: Motivo, proxima: datetime | None) -> ResultadoTick:
        with self._lock:
            self._ultimo_motivo = motivo
        return ResultadoTick(motivo=motivo, proxima_em=proxima.isoformat() if proxima else None)

    def _teto_alcancado(self, teto: float | None) -> bool:
        if teto is None:
            return False
        conn = connect(self._settings.resolved_db_path)
        try:
            return repo.gasto_mes_atual(conn) >= teto
        finally:
            conn.close()
