"""Calibração de confiança — regressão isotônica. IMPLEMENTACAO_DESCOBERTA.md §6.4.

Confiança auto-relatada por LLM é notoriamente mal calibrada — usar a confiança CRUA
para decidir quem vai para `proposto` sem revisão (PRECOLETA.md §5.3) seria enganar a
si mesmo. Serializado como (xs, ys) + interpolação linear, não pickle do sklearn:
pickle quebra entre versões da biblioteca e é execução arbitrária ao carregar; a
função isotônica é uma escada monótona — dois arrays reproduzem a predição exatamente.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

import numpy as np
from sklearn.isotonic import IsotonicRegression

MIN_PARES_CALIBRACAO = 200
MIN_PARES_VALIDACAO = 50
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


@dataclass(frozen=True)
class ParCalibracao:
    confianca: float
    acertou: bool
    grupo: str


@dataclass(frozen=True)
class CalibracaoValidada:
    calibracao: Calibracao
    dataset_versao: str
    n_validacao: int
    brier_bruto: float
    brier_calibrado: float
    ece_bruto: float
    ece_calibrado: float
    aprovada: bool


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


def _brier(confiancas: list[float], acertos: list[float]) -> float:
    if not confiancas:
        return 0.0
    return float(np.mean([(c - a) ** 2 for c, a in zip(confiancas, acertos, strict=True)]))


def versao_dataset(pares: list[ParCalibracao]) -> str:
    """Hash reproduzível do conjunto, incluindo grupos usados na separação."""
    serializado = json.dumps(
        sorted((p.grupo, round(p.confianca, 12), p.acertou) for p in pares),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(serializado.encode("utf-8")).hexdigest()[:16]


def treinar_validado(
    pares: list[ParCalibracao], *, alvo: str
) -> CalibracaoValidada:
    """Ajusta em grupos de treino e decide o gate em grupos independentes.

    São exigidos 200 pares de treino *mais* 50 de validação. A ordenação por hash do
    grupo torna a partição reproduzível e mantém todas as observações da mesma família
    documental/evento do mesmo lado. A versão só é aprovada quando Brier e ECE na
    validação melhoram em relação à confiança bruta.
    """
    grupos = sorted(
        {p.grupo for p in pares},
        key=lambda grupo: hashlib.sha256(grupo.encode("utf-8")).hexdigest(),
    )
    if len(pares) < MIN_PARES_CALIBRACAO + MIN_PARES_VALIDACAO:
        raise CalibracaoInsuficiente(
            f"{len(pares)} pares — são necessários {MIN_PARES_CALIBRACAO} para ajuste e "
            f"{MIN_PARES_VALIDACAO} independentes para validação de '{alvo}'."
        )
    if len(grupos) < 2:
        raise CalibracaoInsuficiente("a calibração exige ao menos duas famílias independentes")

    grupos_validacao: set[str] = set()
    n_validacao = 0
    for grupo in grupos:
        tamanho_grupo = sum(p.grupo == grupo for p in pares)
        if len(pares) - n_validacao - tamanho_grupo < MIN_PARES_CALIBRACAO:
            continue
        grupos_validacao.add(grupo)
        n_validacao += tamanho_grupo
        if n_validacao >= MIN_PARES_VALIDACAO:
            break
    treino = [p for p in pares if p.grupo not in grupos_validacao]
    validacao = [p for p in pares if p.grupo in grupos_validacao]
    if len(treino) < MIN_PARES_CALIBRACAO or len(validacao) < MIN_PARES_VALIDACAO:
        raise CalibracaoInsuficiente(
            "não foi possível formar treino/validação mínimos sem separar uma família"
        )

    calibracao = treinar([(p.confianca, p.acertou) for p in treino], alvo=alvo)
    brutas = [p.confianca for p in validacao]
    acertos = [1.0 if p.acertou else 0.0 for p in validacao]
    calibradas = [aplicar(calibracao, confianca) for confianca in brutas]
    brier_bruto = _brier(brutas, acertos)
    brier_calibrado = _brier(calibradas, acertos)
    ece_bruto = ece(brutas, acertos)
    ece_calibrado = ece(calibradas, acertos)
    return CalibracaoValidada(
        calibracao=calibracao,
        dataset_versao=versao_dataset(pares),
        n_validacao=len(validacao),
        brier_bruto=brier_bruto,
        brier_calibrado=brier_calibrado,
        ece_bruto=ece_bruto,
        ece_calibrado=ece_calibrado,
        aprovada=brier_calibrado < brier_bruto and ece_calibrado < ece_bruto,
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
