"""IMPLEMENTACAO_DESCOBERTA.md §6.4/§9 — monotonicidade, ECE cai após calibrar,
round-trip de serialização, CalibracaoInsuficiente com poucos pares."""

from __future__ import annotations

import random

import pytest

from synditracker.sort.calibration import (
    MIN_PARES_CALIBRACAO,
    CalibracaoInsuficiente,
    aplicar,
    aplicar_sem_calibracao,
    desserializar,
    ece,
    serializar,
    treinar,
)


def _pares_mal_calibrados(n: int, *, seed: int = 42) -> list[tuple[float, bool]]:
    """LLM sistematicamente excessivo: confiança 0.9 acerta só ~60% das vezes,
    confiança 0.5 acerta ~50%, confiança 0.99 acerta ~80% — mal calibrado de propósito,
    para que treinar() tenha algo real para corrigir."""
    rng = random.Random(seed)
    pares = []
    for _ in range(n):
        bruta = rng.choice([0.5, 0.7, 0.9, 0.99])
        taxa_real = {0.5: 0.50, 0.7: 0.55, 0.9: 0.60, 0.99: 0.80}[bruta]
        acerto = rng.random() < taxa_real
        pares.append((bruta, acerto))
    return pares


def test_poucos_pares_levanta_calibracao_insuficiente() -> None:
    with pytest.raises(CalibracaoInsuficiente):
        treinar([(0.9, True)] * 10, alvo="triagem")


def test_treinar_produz_calibracao_monotona() -> None:
    cal = treinar(_pares_mal_calibrados(500), alvo="triagem")
    assert cal.n_treino == 500
    ys = list(cal.ys)
    assert ys == sorted(ys)  # isotônica: nunca decresce


def test_ece_cai_apos_calibrar() -> None:
    pares = _pares_mal_calibrados(500)
    ece_crua = ece([p[0] for p in pares], [1.0 if p[1] else 0.0 for p in pares])
    cal = treinar(pares, alvo="triagem")
    assert cal.ece < ece_crua


def test_aplicar_interpola_dentro_do_treino() -> None:
    cal = treinar(_pares_mal_calibrados(500), alvo="triagem")
    calibrada_09 = aplicar(cal, 0.9)
    assert 0.0 <= calibrada_09 <= 1.0
    # o LLM era excessivo em 0.9 (acerto real ~60%) — calibrado deve puxar pra baixo
    assert calibrada_09 < 0.9


def test_serializacao_round_trip_reproduz_predicao() -> None:
    cal = treinar(_pares_mal_calibrados(500), alvo="triagem")
    reconstruida = desserializar(serializar(cal))
    for bruta in (0.5, 0.7, 0.9, 0.99):
        assert aplicar(cal, bruta) == pytest.approx(aplicar(reconstruida, bruta), abs=1e-9)


def test_aplicar_sem_calibracao_aplica_desconto() -> None:
    assert aplicar_sem_calibracao(0.99) == pytest.approx(0.85)
    assert aplicar_sem_calibracao(0.5) == pytest.approx(0.5)


def test_ece_vazio_e_zero() -> None:
    assert ece([], []) == 0.0


def test_min_pares_calibracao_e_200() -> None:
    assert MIN_PARES_CALIBRACAO == 200
