"""Coleta automática (jobs/agendador.py).

Nenhum teste aqui sobe a thread do relógio nem espera tempo real passar: `tick(agora)`
recebe o instante como argumento justamente para que a decisão seja exercida direto.
O que a thread faz — chamar `tick` de minuto em minuto — não tem lógica para testar.
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.jobs.agendador import (
    CARENCIA_INICIAL,
    Agendador,
    normalizar_intervalo,
)
from synditracker.jobs.runner import EtapaState, JobManager, JobState
from synditracker.review import uiconfig
from synditracker.settings import Settings, get_settings

AGORA = datetime(2026, 8, 26, 12, 0, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "auto.db")


@pytest.fixture
def db(settings: Settings) -> None:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.close()


def _configurar(settings: Settings, **campos: object) -> None:
    base = {"coleta_automatica": True, "intervalo_automatico_h": 6}
    base.update(campos)
    uiconfig.salvar(settings.ui_config_path, uiconfig.UIConfig(**base))  # type: ignore[arg-type]


def _vencido(agendador: Agendador) -> datetime:
    """Adianta o relógio para depois da carência inicial, que é o que separa 'o app
    acabou de subir' de 'já é hora'."""
    agendador.tick(AGORA)  # agenda a primeira
    return AGORA + CARENCIA_INICIAL + timedelta(seconds=1)


class TestNormalizarIntervalo:
    def test_prende_nos_limites(self) -> None:
        assert normalizar_intervalo(0) == 1
        assert normalizar_intervalo(-5) == 1
        assert normalizar_intervalo(6) == 6
        assert normalizar_intervalo(9999) == 168


class TestTick:
    def test_desligado_nao_dispara_nada(self, settings: Settings, db: None) -> None:
        _configurar(settings, coleta_automatica=False)
        jobs = JobManager()
        r = Agendador(settings, jobs).tick(AGORA)
        assert r.motivo == "desligado"
        assert jobs.estado() is None

    def test_sem_config_no_disco_e_desligado(self, settings: Settings, db: None) -> None:
        """Arquivo ausente = defaults, e o default é NÃO coletar sozinho. Ligar coleta
        de rede por omissão seria o pior default possível deste projeto."""
        assert not settings.ui_config_path.exists()
        assert Agendador(settings, JobManager()).tick(AGORA).motivo == "desligado"

    def test_primeiro_tick_apenas_agenda_dentro_da_carencia(
        self, settings: Settings, db: None
    ) -> None:
        _configurar(settings)
        agendador = Agendador(settings, JobManager())
        r = agendador.tick(AGORA)
        assert r.motivo == "cedo"
        assert r.proxima_em == (AGORA + CARENCIA_INICIAL).isoformat()

    def test_dispara_quando_vence(self, settings: Settings, db: None) -> None:
        _configurar(settings, intervalo_automatico_h=6)
        jobs = JobManager()
        agendador = Agendador(settings, jobs)
        depois = _vencido(agendador)

        r = agendador.tick(depois)

        assert r.motivo == "iniciado"
        assert jobs.estado() is not None
        # Reagendou a partir de AGORA+carência? Não: a partir do instante do disparo.
        assert r.proxima_em == (depois + timedelta(hours=6)).isoformat()

    def test_ocupado_nao_enfileira_e_nao_adia(self, settings: Settings, db: None) -> None:
        """O caso que justifica não ter fila: com um trabalho humano rodando, o ciclo
        automático é PERDIDO, não empilhado — mas `proxima_em` não anda, então ele
        dispara assim que liberar, não daqui a mais um intervalo inteiro."""
        _configurar(settings)
        jobs = JobManager()
        travar = threading.Event()
        jobs.iniciar(
            titulo="Trabalho humano",
            etapas=[EtapaState(chave="x", rotulo="x")],
            corpo=lambda estado, cancelar: travar.wait(5),
        )
        agendador = Agendador(settings, jobs)
        depois = _vencido(agendador)

        r = agendador.tick(depois)
        travar.set()

        assert r.motivo == "ocupado"
        assert r.proxima_em == (AGORA + CARENCIA_INICIAL).isoformat()
        assert jobs.estado() is not None
        assert jobs.estado().titulo == "Trabalho humano"  # type: ignore[union-attr]

    def test_teto_mensal_alcancado_nao_dispara_mas_reagenda(
        self, settings: Settings, db: None
    ) -> None:
        """Reagendar (em vez de só recusar) é o que faz a virada do mês destravar
        sozinha — sem isso alguém teria que lembrar de religar a coleta em 1º de
        setembro."""
        _configurar(settings, orcamento_mensal_usd=1.0)
        conn = connect(settings.resolved_db_path)
        run_id = conn.execute(
            "INSERT INTO run (comando, iniciado_em, status) VALUES ('x', ?, 'concluido')",
            (AGORA.isoformat(),),
        ).lastrowid
        conn.execute(
            "INSERT INTO llm_call (run_id, tier, provider, model, prompt_versao, tokens_in, "
            "tokens_out, custo_usd, latencia_ms, criado_em) "
            "VALUES (?, 1, 'p', 'm', 'v', 10, 10, 5.0, 1, "
            "strftime('%Y-%m-%dT%H:%M:%S', 'now'))",
            (run_id,),
        )
        conn.commit()
        conn.close()

        jobs = JobManager()
        agendador = Agendador(settings, jobs)
        depois = _vencido(agendador)

        r = agendador.tick(depois)

        assert r.motivo == "orcamento"
        assert jobs.estado() is None
        assert r.proxima_em == (depois + timedelta(hours=6)).isoformat()

    def test_intervalo_da_config_e_respeitado_e_prendido(
        self, settings: Settings, db: None
    ) -> None:
        _configurar(settings, intervalo_automatico_h=9999)
        agendador = Agendador(settings, JobManager())
        depois = _vencido(agendador)
        r = agendador.tick(depois)
        assert r.proxima_em == (depois + timedelta(hours=168)).isoformat()


class TestCicloDeVida:
    def test_iniciar_duas_vezes_nao_cria_duas_threads(
        self, settings: Settings, db: None
    ) -> None:
        agendador = Agendador(settings, JobManager())
        try:
            assert agendador.iniciar() is True
            assert agendador.iniciar() is False
        finally:
            agendador.parar()

    def test_religar_logo_apos_parar_sobe_relogio_de_novo(
        self, settings: Settings, db: None
    ) -> None:
        """`parar()` só levanta o evento — a thread ainda leva até um tick para
        acordar e sair. Sem tratar isso, desligar e religar em Configuração (dois
        cliques seguidos, que é como alguém testa a opção) deixava a preferência
        ligada e nenhum relógio atrás dela."""
        agendador = Agendador(settings, JobManager())
        try:
            agendador.iniciar()
            agendador.parar()
            assert agendador.esta_ativo() is False, "parada conta como inativa na hora"
            assert agendador.iniciar() is True
            assert agendador.esta_ativo() is True
        finally:
            agendador.parar()

    def test_parar_zera_a_proxima_execucao(self, settings: Settings, db: None) -> None:
        _configurar(settings)
        agendador = Agendador(settings, JobManager())
        agendador.iniciar()
        assert agendador.estado().proxima_em is not None
        agendador.parar()
        assert agendador.estado().proxima_em is None


class TestEstado:
    def test_reflete_config_do_disco_a_cada_leitura(self, settings: Settings, db: None) -> None:
        """A config é relida a cada chamada de propósito: ligar/desligar em
        Configuração vale no ciclo seguinte, sem reiniciar o app."""
        _configurar(settings, coleta_automatica=False)
        agendador = Agendador(settings, JobManager())
        assert agendador.estado().ligado is False

        _configurar(settings, coleta_automatica=True, intervalo_automatico_h=12)
        estado = agendador.estado()
        assert estado.ligado is True
        assert estado.intervalo_h == 12


class TestCorpoDoJob:
    def test_job_automatico_respeita_cadencia(
        self, settings: Settings, db: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """O contrato central: o ciclo automático NUNCA coleta ignorando a cadência
        declarada de cada fonte. É isso que permite um intervalo curto sem virar
        abuso — se este teste cair, o agendador vira um martelo."""
        capturado: dict[str, object] = {}

        def _falso(
            estado: JobState,
            cancelar: threading.Event,
            settings_: Settings,
            *,
            respeitar_cadencia: bool = False,
        ) -> None:
            capturado["respeitar_cadencia"] = respeitar_cadencia

        from synditracker.jobs import pipeline

        monkeypatch.setattr(pipeline, "rodar_cadeia_rotina", _falso)
        _configurar(settings)
        jobs = JobManager()
        agendador = Agendador(settings, jobs)
        depois = _vencido(agendador)

        assert agendador.tick(depois).motivo == "iniciado"
        for _ in range(200):  # a thread do JobManager roda o corpo de forma assíncrona
            if "respeitar_cadencia" in capturado:
                break
            threading.Event().wait(0.01)

        assert capturado["respeitar_cadencia"] is True
