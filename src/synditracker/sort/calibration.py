"""Calibração de confiança — regressão isotônica. IMPLEMENTACAO_DESCOBERTA.md §6.4.

Confiança auto-relatada por LLM é notoriamente mal calibrada — usar a confiança CRUA
para decidir quem vai para `proposto` sem revisão (PRECOLETA.md §5.3) seria enganar a
si mesmo. Serializado como (xs, ys) + interpolação linear, não pickle do sklearn:
pickle quebra entre versões da biblioteca e é execução arbitrária ao carregar; a
função isotônica é uma escada monótona — dois arrays reproduzem a predição exatamente.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression

MIN_PARES_CALIBRACAO = 200
DESCONTO_SEM_CALIBRACAO = 0.85


class CalibracaoInsuficiente(Exception):
    pass


@dataclass(frozen=True)
class Calibracao:
    alvo: str
    xs: tuple[float, ...]
    ys: tuple[float, ...]
    n_treino: int
    ece: float


def treinar(pares: list[tuple[float, bool]], *, alvo: str) -> Calibracao:
    if len(pares) < MIN_PARES_CALIBRACAO:
        raise CalibracaoInsuficiente(
            f"{len(pares)} pares — mínimo de {MIN_PARES_CALIBRACAO} para calibrar "
            f"'{alvo}'. Antes disso, usar aplicar_sem_calibracao() (desconto conservador)."
        )
    x = np.array([p[0] for p in pares], dtype=float)
    y = np.array([1.0 if p[1] else 0.0 for p in pares], dtype=float)

    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0)
    iso.fit(x, y)

    xs = np.unique(x)
    ys = iso.predict(xs)

    confiancas_calibradas = np.interp(x, xs, ys).tolist()
    valor_ece = ece(confiancas_calibradas, y.tolist())

    return Calibracao(
        alvo=alvo,
        xs=tuple(xs.tolist()),
        ys=tuple(ys.tolist()),
        n_treino=len(pares),
        ece=valor_ece,
    )


def aplicar(cal: Calibracao, bruta: float) -> float:
    if not cal.xs:
        return bruta
    return float(np.interp(bruta, np.array(cal.xs), np.array(cal.ys)))


def aplicar_ou_descontar(cal: Calibracao | None, bruta: float) -> float:
    """Ponto único de decisão entre confiança calibrada e teto conservador.

    Existe para que o estágio não tenha que escolher entre `aplicar` e
    `aplicar_sem_calibracao` num `if` espalhado — a regra "sem calibração treinada,
    desconta" é do módulo de calibração, não de quem roteia. Enquanto não houver
    `MIN_PARES_CALIBRACAO` ratificações, o comportamento é bit-a-bit o de antes."""
    if cal is None:
        return aplicar_sem_calibracao(bruta)
    return aplicar(cal, bruta)


def aplicar_sem_calibracao(bruta: float) -> float:
    """Antes de MIN_PARES_CALIBRACAO existir: desconto conservador — "alta confiança"
    não deve rotear automaticamente para `proposto` sem que ninguém tenha medido nada."""
    return min(bruta, DESCONTO_SEM_CALIBRACAO)


def ece(confiancas: list[float], acertos: list[float], n_bins: int = 10) -> float:
    """Expected Calibration Error — média ponderada de |acurácia - confiança| por bin."""
    if not confiancas:
        return 0.0
    confiancas_arr = np.array(confiancas)
    acertos_arr = np.array(acertos)
    limites = np.linspace(0.0, 1.0, n_bins + 1)
    total = len(confiancas_arr)
    erro = 0.0
    for i in range(n_bins):
        lo, hi = limites[i], limites[i + 1]
        if i == n_bins - 1:
            mascara = (confiancas_arr >= lo) & (confiancas_arr <= hi)
        else:
            mascara = (confiancas_arr >= lo) & (confiancas_arr < hi)
        n_bin = int(mascara.sum())
        if n_bin == 0:
            continue
        confianca_media = float(confiancas_arr[mascara].mean())
        acuracia_media = float(acertos_arr[mascara].mean())
        erro += (n_bin / total) * abs(acuracia_media - confianca_media)
    return erro


def serializar(cal: Calibracao) -> dict[str, object]:
    return {
        "alvo": cal.alvo,
        "xs": list(cal.xs),
        "ys": list(cal.ys),
        "n_treino": cal.n_treino,
        "ece": cal.ece,
    }


def desserializar(dado: dict[str, object]) -> Calibracao:
    xs = dado["xs"]
    ys = dado["ys"]
    n_treino = dado["n_treino"]
    valor_ece = dado["ece"]
    assert isinstance(xs, list) and isinstance(ys, list)
    assert isinstance(n_treino, int) and isinstance(valor_ece, float)
    return Calibracao(
        alvo=str(dado["alvo"]),
        xs=tuple(float(v) for v in xs),
        ys=tuple(float(v) for v in ys),
        n_treino=n_treino,
        ece=valor_ece,
    )
