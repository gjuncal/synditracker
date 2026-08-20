"""Amostragem estratificada de QA + intervalo de Wilson. IMPLEMENTACAO_DESCOBERTA.md
§6.5, PRECOLETA.md §8.

Fora das verticais de foco, a codificação é de máquina — não é possível ratificar
manualmente a ação sindical do mundo (PRECOLETA.md §8). A defesa metodológica passa a
ser amostral: sortear por estrato (repertório × região × idioma) e medir a taxa de
erro, em vez de "revisamos tudo". Módulo puro — sem acesso a banco, mesmo padrão de
`campaign/link.py` (propõe a partir de dados já carregados; quem chama faz o round-trip
com o banco).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

N_MIN_POR_ESTRATO = 5
FRACAO_ALVO = 0.05
Z_95 = 1.96


@dataclass(frozen=True)
class UnidadeAmostravel:
    evento_id: int
    estrato: str


@dataclass(frozen=True)
class ItemSorteado:
    evento_id: int
    estrato: str
    peso: float  # N_estrato / n_amostrado — para o estimador ponderado


def sortear(
    populacao: list[UnidadeAmostravel],
    *,
    rng: random.Random,
    fracao_alvo: float = FRACAO_ALVO,
    n_min: int = N_MIN_POR_ESTRATO,
) -> list[ItemSorteado]:
    """`n_h = min(N_h, max(N_MIN, ceil(FRACAO_ALVO * N_h)))` — garante que todo
    estrato, mesmo raro, receba pelo menos `n_min` observações (ou toda a população,
    se o estrato for menor que isso). É onde o erro se esconde: um estrato com 4
    eventos e 0% de amostragem nunca aparece na taxa de erro geral."""
    por_estrato: dict[str, list[UnidadeAmostravel]] = {}
    for unidade in populacao:
        por_estrato.setdefault(unidade.estrato, []).append(unidade)

    resultado: list[ItemSorteado] = []
    for estrato, unidades in por_estrato.items():
        n_h = len(unidades)
        tamanho_amostra = min(n_h, max(n_min, math.ceil(fracao_alvo * n_h)))
        sorteados = rng.sample(unidades, tamanho_amostra)
        peso = n_h / tamanho_amostra
        for unidade in sorteados:
            resultado.append(ItemSorteado(evento_id=unidade.evento_id, estrato=estrato, peso=peso))
    return resultado


def wilson(sucessos: int, n: int, *, z: float = Z_95) -> tuple[float, float]:
    """Intervalo de Wilson, não normal: com n pequeno e poucos/nenhum erro, o
    intervalo normal dá largura zero — afirmaria erro 0% com certeza a partir de
    poucas observações. É exatamente o regime dos estratos raros que a amostragem
    acima garante cobrir."""
    if n == 0:
        return (0.0, 1.0)
    p = sucessos / n
    denominador = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / denominador
    margem = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominador
    return (max(0.0, centro - margem), min(1.0, centro + margem))


@dataclass(frozen=True)
class VereditoQA:
    evento_id: int
    estrato: str
    peso: float
    correto: bool


@dataclass(frozen=True)
class RelatorioEstrato:
    estrato: str
    n_amostrado: int
    n_corretos: int
    taxa_erro: float
    ic_95: tuple[float, float]


@dataclass(frozen=True)
class RelatorioQA:
    por_estrato: tuple[RelatorioEstrato, ...]
    taxa_erro_geral_ponderada: float


def taxa_erro_ponderada(vereditos: list[VereditoQA]) -> RelatorioQA:
    """Estimador ponderado por `peso = N_h/n_h` — estrato pequeno amostrado
    integralmente pesa proporcionalmente menos que estrato grande sub-amostrado."""
    por_estrato: dict[str, list[VereditoQA]] = {}
    for v in vereditos:
        por_estrato.setdefault(v.estrato, []).append(v)

    relatorios: list[RelatorioEstrato] = []
    soma_ponderada_erro = 0.0
    soma_pesos = 0.0
    for estrato, itens in por_estrato.items():
        n = len(itens)
        corretos = sum(1 for v in itens if v.correto)
        erros = n - corretos
        taxa_erro = erros / n if n else 0.0
        ic = wilson(erros, n)
        relatorios.append(
            RelatorioEstrato(
                estrato=estrato, n_amostrado=n, n_corretos=corretos, taxa_erro=taxa_erro, ic_95=ic
            )
        )
        peso_estrato = itens[0].peso
        soma_ponderada_erro += taxa_erro * peso_estrato
        soma_pesos += peso_estrato

    geral = soma_ponderada_erro / soma_pesos if soma_pesos else 0.0
    return RelatorioQA(por_estrato=tuple(relatorios), taxa_erro_geral_ponderada=geral)
