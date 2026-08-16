"""jobs/runner.py — JobManager: um trabalho ativo por vez, cancelamento por Event,
estado atualizado in-place. `corpo` aqui é sempre uma função de teste rápida e
determinística — a lógica real de pipeline (jobs/pipeline.py) tem sua própria
cobertura via test_jobs_stages.py; o que importa testar aqui é só a máquina de
estados do motor, não o trabalho em si.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from synditracker.jobs.runner import EtapaState, JobManager, JobState


def _espera(condicao: Callable[[], bool], *, timeout: float = 2.0) -> None:
    fim = time.monotonic() + timeout
    while time.monotonic() < fim:
        if condicao():
            return
        time.sleep(0.01)
    raise AssertionError("condição não satisfeita a tempo")


def _espera_parado(manager: JobManager) -> JobState:
    """Espera o trabalho sair de 'rodando' e devolve o estado final, já não-None —
    evita repetir a checagem de nulidade (estado só é None antes do primeiro
    `iniciar`, nunca depois) em cada teste."""
    _espera(lambda: not manager.esta_rodando())
    estado = manager.estado()
    assert estado is not None
    return estado


def test_iniciar_roda_o_corpo_em_thread_separada_e_conclui() -> None:
    manager = JobManager()
    resultado: list[str] = []

    def corpo(estado: JobState, cancelar: threading.Event) -> None:
        resultado.append("rodou")

    aceito = manager.iniciar(titulo="teste", etapas=[], corpo=corpo)
    assert aceito is True

    estado_final = _espera_parado(manager)
    assert estado_final.status == "concluido"
    assert resultado == ["rodou"]


def test_segunda_chamada_recusada_enquanto_a_primeira_roda() -> None:
    manager = JobManager()
    liberar = threading.Event()

    def corpo_lento(estado: JobState, cancelar: threading.Event) -> None:
        liberar.wait(timeout=2.0)

    aceito1 = manager.iniciar(titulo="primeiro", etapas=[], corpo=corpo_lento)
    assert aceito1 is True
    _espera(manager.esta_rodando)

    aceito2 = manager.iniciar(titulo="segundo", etapas=[], corpo=lambda e, c: None)
    assert aceito2 is False
    estado = manager.estado()
    assert estado is not None
    assert estado.titulo == "primeiro"

    liberar.set()
    _espera_parado(manager)


def test_corpo_que_levanta_excecao_termina_com_status_erro() -> None:
    manager = JobManager()

    def corpo_com_erro(estado: JobState, cancelar: threading.Event) -> None:
        raise ValueError("algo deu errado")

    manager.iniciar(titulo="teste", etapas=[], corpo=corpo_com_erro)
    estado = _espera_parado(manager)

    assert estado.status == "erro"
    assert "algo deu errado" in (estado.erro or "")


def test_cancelar_atual_seta_o_event_que_o_corpo_recebe() -> None:
    manager = JobManager()
    cancelamento_visto = threading.Event()

    def corpo(estado: JobState, cancelar: threading.Event) -> None:
        # simula um laço de estágio checando o Event entre itens, como stages.py faz
        for _ in range(200):
            if cancelar.is_set():
                cancelamento_visto.set()
                estado.status = "cancelado"
                return
            time.sleep(0.01)

    manager.iniciar(titulo="teste", etapas=[], corpo=corpo)
    _espera(manager.esta_rodando)

    parou = manager.cancelar_atual()
    assert parou is True

    _espera(cancelamento_visto.is_set)
    estado = _espera_parado(manager)
    assert estado.status == "cancelado"


def test_cancelar_atual_sem_trabalho_ativo_retorna_false() -> None:
    manager = JobManager()
    assert manager.cancelar_atual() is False


def test_etapas_sao_preservadas_no_estado() -> None:
    manager = JobManager()
    etapas = [EtapaState(chave="a", rotulo="Primeira"), EtapaState(chave="b", rotulo="Segunda")]

    manager.iniciar(titulo="teste", etapas=etapas, corpo=lambda e, c: None)
    estado = _espera_parado(manager)

    assert [e.chave for e in estado.etapas] == ["a", "b"]
