"""Krippendorff's alpha — confiabilidade entre codificadores. IMPLEMENTATION_PLAN.md §7 M7.

Camada A é rótulo único por (evento, codificador): alpha nominal clássico, via a lib
`krippendorff` (pinada em pyproject.toml).

Camadas B/C são multi-label por (unidade, codificador) — a distância nominal de
valor-único não serve, porque a lib `krippendorff` só aceita um escalar por célula da
matriz coder×unidade. `codebook.yaml confiabilidade.metrica_alpha.variante: soft_match`
(IMPLEMENTATION_PLAN.md §4.2, §10 bloqueio 2) usa a generalização padrão do alpha para
qualquer função de distância (Krippendorff, 2004, cap. 11) com distância de Jaccard
entre os conjuntos de rótulos, reimplementada aqui diretamente.
"""

from __future__ import annotations

from dataclasses import dataclass

import krippendorff
import numpy as np

# {unidade_id: {codificador_id: [valores]}} — ver db/repo.py:matriz_codificacoes
MatrizCodificacoes = dict[int, dict[str, list[str]]]


@dataclass(frozen=True)
class AlphaResult:
    alpha: float | None  # None quando não há dados suficientes para calcular
    n_unidades: int
    n_unidades_multiplas: int  # unidades com ≥2 codificadores — só estas contam p/ D_o
    n_codificadores: int
    variante: str


def alpha_nominal(dados: MatrizCodificacoes) -> AlphaResult:
    """Camada A: um valor por (unidade, codificador) — usa o primeiro se houver mais de
    um (recodificação; a UI não deveria produzir isso, mas não é um erro)."""
    codificadores = sorted({cid for por_cod in dados.values() for cid in por_cod})
    unidades = sorted(dados.keys())
    n_multiplas = sum(1 for u in unidades if len(dados[u]) >= 2)

    if len(codificadores) < 2 or n_multiplas == 0:
        return AlphaResult(
            alpha=None,
            n_unidades=len(unidades),
            n_unidades_multiplas=n_multiplas,
            n_codificadores=len(codificadores),
            variante="nominal",
        )

    valores_unicos = sorted(
        {v for por_cod in dados.values() for vs in por_cod.values() for v in vs}
    )
    if len(valores_unicos) < 2:
        # um único valor em todo o corpus: sem variância, sem desacordo possível — a
        # lib `krippendorff` levanta ValueError nesse caso ("more than one value in
        # the domain"); a convenção é alpha=1.0 (acordo trivial, perfeito).
        return AlphaResult(
            alpha=1.0,
            n_unidades=len(unidades),
            n_unidades_multiplas=n_multiplas,
            n_codificadores=len(codificadores),
            variante="nominal",
        )
    indice = {v: i for i, v in enumerate(valores_unicos)}

    matriz = np.full((len(codificadores), len(unidades)), np.nan)
    for j, unidade_id in enumerate(unidades):
        for i, cid in enumerate(codificadores):
            valores = dados[unidade_id].get(cid)
            if valores:
                matriz[i, j] = indice[valores[0]]

    valor_alpha = krippendorff.alpha(reliability_data=matriz, level_of_measurement="nominal")
    # A lib retorna NaN (divisão 0/0) quando as unidades pareáveis são poucas demais para
    # estimar D_e — ex.: só 1 unidade com ≥2 codificadores. Não é "acordo perfeito nem
    # zero": é dado insuficiente, mesmo bucket de `alpha=None` que a tela já trata.
    if np.isnan(valor_alpha):
        return AlphaResult(
            alpha=None,
            n_unidades=len(unidades),
            n_unidades_multiplas=n_multiplas,
            n_codificadores=len(codificadores),
            variante="nominal",
        )
    return AlphaResult(
        alpha=float(valor_alpha),
        n_unidades=len(unidades),
        n_unidades_multiplas=n_multiplas,
        n_codificadores=len(codificadores),
        variante="nominal",
    )


def _distancia_soft_match(a: frozenset[str], b: frozenset[str]) -> float:
    """Distância de Jaccard entre conjuntos de rótulos: 0 se idênticos (incluindo
    ambos vazios), 1 se disjuntos e não-vazios."""
    if not a and not b:
        return 0.0
    uniao = a | b
    if not uniao:
        return 0.0
    return 1.0 - len(a & b) / len(uniao)


def alpha_soft_match(dados: MatrizCodificacoes) -> AlphaResult:
    """Generalização de Krippendorff's alpha para rótulos multi-valorados: alpha =
    1 - D_o/D_e com distância de Jaccard.

      D_o = observado — distância média entre pares de codificadores DENTRO da mesma
            unidade (só unidades com ≥2 codificadores entram).
      D_e = esperado — distância média entre pares de valores tomados do conjunto
            inteiro de valores emitidos, como se pareados ao acaso, ignorando unidade.
    """
    unidades_multiplas = {u: por_cod for u, por_cod in dados.items() if len(por_cod) >= 2}
    codificadores = sorted({cid for por_cod in dados.values() for cid in por_cod})
    variante = "soft_match"

    if not unidades_multiplas:
        return AlphaResult(
            alpha=None,
            n_unidades=len(dados),
            n_unidades_multiplas=0,
            n_codificadores=len(codificadores),
            variante=variante,
        )

    todos_os_valores: list[frozenset[str]] = []
    soma_do = 0.0
    pares_do = 0
    for por_cod in unidades_multiplas.values():
        conjuntos = [frozenset(vs) for vs in por_cod.values()]
        todos_os_valores.extend(conjuntos)
        for i in range(len(conjuntos)):
            for j in range(i + 1, len(conjuntos)):
                soma_do += _distancia_soft_match(conjuntos[i], conjuntos[j])
                pares_do += 1

    soma_de = 0.0
    pares_de = 0
    for i in range(len(todos_os_valores)):
        for j in range(i + 1, len(todos_os_valores)):
            soma_de += _distancia_soft_match(todos_os_valores[i], todos_os_valores[j])
            pares_de += 1

    alpha_valor: float | None
    if pares_do == 0 or pares_de == 0 or soma_de == 0:
        alpha_valor = 1.0 if soma_do == 0 else None
    else:
        d_o = soma_do / pares_do
        d_e = soma_de / pares_de
        alpha_valor = 1.0 - d_o / d_e

    return AlphaResult(
        alpha=alpha_valor,
        n_unidades=len(dados),
        n_unidades_multiplas=len(unidades_multiplas),
        n_codificadores=len(codificadores),
        variante=variante,
    )


def alpha(dados: MatrizCodificacoes, *, camada: str, variante: str = "soft_match") -> AlphaResult:
    """Ponto de entrada único: Camada A é sempre nominal; B/C seguem a variante
    declarada no codebook (`confiabilidade.metrica_alpha.variante`) — a escolha fica
    visível na tela de Concordância, não escondida (IMPLEMENTATION_PLAN.md §10.2)."""
    if camada == "A":
        return alpha_nominal(dados)
    if variante != "soft_match":
        raise ValueError(f"variante de alpha não suportada para multi-label: {variante!r}")
    return alpha_soft_match(dados)
