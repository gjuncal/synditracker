"""Desenho amostral e estimadores do ciclo de QA (Marco 3).

Há duas finalidades deliberadamente separadas:

* a rodada ``probabilistica`` estima erro populacional e guarda probabilidade de
  inclusão/peso por unidade;
* a rodada ``dirigida`` procura problemas (baixa confiança, raridade, fonte nova
  etc.), mas nunca entra na taxa populacional.

``parcial`` significa que a proposta não acertou integralmente a tarefa/campo e,
portanto, conta como erro na métrica binária daquela tarefa. Abstenção, idioma não
avaliável, evidência insuficiente, conflito ainda não adjudicado e ausência de
julgamento são não resposta: aparecem nos denominadores operacionais, mas não viram
acerto nem erro.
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
    proposta_id: int | None = None
    criterios_dirigidos: tuple[str, ...] = ()


@dataclass(frozen=True)
class ItemSorteado:
    evento_id: int
    estrato: str
    peso: float
    probabilidade_inclusao: float = 1.0
    populacao_estrato: int = 1
    tamanho_amostra_estrato: int = 1
    proposta_id: int | None = None
    criterios_dirigidos: tuple[str, ...] = ()


def sortear(
    populacao: list[UnidadeAmostravel],
    *,
    rng: random.Random,
    fracao_alvo: float = FRACAO_ALVO,
    n_min: int = N_MIN_POR_ESTRATO,
) -> list[ItemSorteado]:
    """Sorteia SRS independente dentro de estratos mutuamente exclusivos.

    A probabilidade de inclusão é ``n_h / N_h`` e o peso base é seu inverso. O
    estrato é uma propriedade única da unidade; sinais sobrepostos pertencem à
    seleção dirigida e não criam cópias da mesma unidade.
    """
    if not 0 < fracao_alvo <= 1:
        raise ValueError("fracao_alvo deve estar em (0, 1]")
    if n_min < 1:
        raise ValueError("n_min deve ser positivo")

    por_estrato: dict[str, list[UnidadeAmostravel]] = {}
    for unidade in populacao:
        por_estrato.setdefault(unidade.estrato, []).append(unidade)

    resultado: list[ItemSorteado] = []
    for estrato in sorted(por_estrato):
        unidades = por_estrato[estrato]
        n_populacao = len(unidades)
        tamanho_amostra = min(
            n_populacao, max(n_min, math.ceil(fracao_alvo * n_populacao))
        )
        probabilidade = tamanho_amostra / n_populacao
        peso = 1.0 / probabilidade
        sorteados = rng.sample(unidades, tamanho_amostra)
        for unidade in sorteados:
            resultado.append(
                ItemSorteado(
                    evento_id=unidade.evento_id,
                    estrato=estrato,
                    peso=peso,
                    probabilidade_inclusao=probabilidade,
                    populacao_estrato=n_populacao,
                    tamanho_amostra_estrato=tamanho_amostra,
                    proposta_id=unidade.proposta_id,
                    criterios_dirigidos=unidade.criterios_dirigidos,
                )
            )
    return resultado


def selecionar_dirigido(
    populacao: list[UnidadeAmostravel], *, limite: int
) -> list[ItemSorteado]:
    """Deduplica sinais sobrepostos e prioriza unidades com mais sinais de risco.

    O peso e a probabilidade ficam ausentes conceitualmente: os valores ``0`` abaixo
    são sentinelas persistíveis e esta função só pode alimentar rodada ``dirigida``.
    """
    if limite < 0:
        raise ValueError("limite não pode ser negativo")
    candidatas = [u for u in populacao if u.criterios_dirigidos]
    candidatas.sort(key=lambda u: (-len(u.criterios_dirigidos), u.evento_id))
    return [
        ItemSorteado(
            evento_id=u.evento_id,
            estrato=u.criterios_dirigidos[0],
            peso=0.0,
            probabilidade_inclusao=0.0,
            populacao_estrato=0,
            tamanho_amostra_estrato=0,
            proposta_id=u.proposta_id,
            criterios_dirigidos=u.criterios_dirigidos,
        )
        for u in candidatas[:limite]
    ]


def wilson(sucessos: float, n: float, *, z: float = Z_95) -> tuple[float, float]:
    """Intervalo de Wilson, inclusive para tamanho efetivo não inteiro."""
    if n <= 0:
        return (0.0, 1.0)
    p = min(1.0, max(0.0, sucessos / n))
    denominador = 1 + z * z / n
    centro = (p + z * z / (2 * n)) / denominador
    margem = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominador
    return (max(0.0, centro - margem), min(1.0, centro + margem))


@dataclass(frozen=True)
class VereditoQA:
    evento_id: int
    estrato: str
    peso: float
    correto: bool | None
    resultado: str | None = None
    populacao_estrato: int | None = None
    tamanho_amostra_estrato: int | None = None

    @property
    def erro(self) -> float | None:
        resultado = self.resultado
        if resultado in {"abstencao", "nao_avaliavel", "precisa_adjudicacao"}:
            return None
        if resultado is None:
            return None if self.correto is None else (0.0 if self.correto else 1.0)
        if resultado == "correto":
            return 0.0
        if resultado in {"incorreto", "parcial"}:
            return 1.0
        raise ValueError(f"resultado de QA desconhecido: {resultado!r}")


@dataclass(frozen=True)
class RelatorioEstrato:
    estrato: str
    n_amostrado: int
    n_respondido: int
    n_pendente: int
    n_nao_avaliavel: int
    n_corretos: int
    n_parciais: int
    taxa_erro: float | None
    ic_95: tuple[float, float] | None
    populacao: int | None


@dataclass(frozen=True)
class RelatorioQA:
    por_estrato: tuple[RelatorioEstrato, ...]
    taxa_erro_geral_ponderada: float | None
    ic_95_geral: tuple[float, float] | None
    n_amostrado: int
    n_respondido: int
    n_pendente: int
    n_nao_avaliavel: int
    metodo_ic: str = "Wilson ponderado pelo tamanho efetivo de Kish"


def _intervalo_ponderado(erros: list[float], pesos: list[float]) -> tuple[float, float]:
    soma_pesos = sum(pesos)
    soma_quadrados = sum(p * p for p in pesos)
    if soma_pesos <= 0 or soma_quadrados <= 0:
        return (0.0, 1.0)
    taxa = sum(p * e for p, e in zip(pesos, erros, strict=True)) / soma_pesos
    n_efetivo = soma_pesos * soma_pesos / soma_quadrados
    return wilson(taxa * n_efetivo, n_efetivo)


def taxa_erro_ponderada(vereditos: list[VereditoQA]) -> RelatorioQA:
    """Estima erro com pesos por unidade: ``Σ(wᵢ erroᵢ) / Σwᵢ``.

    Esse contrato corrige o erro anterior, que calculava uma taxa por estrato e a
    ponderava uma única vez. Um erro de peso 20 mais cinquenta acertos de peso 1
    resulta em ``20 / 70``, não ``20 / 21``.

    O IC global é calculado diretamente sobre as unidades ponderadas com tamanho
    efetivo de Kish; intervalos dos estratos não são somados. É uma aproximação de
    score apropriada aos pesos inversos conhecidos. Não resposta permanece explícita
    e a estimativa entre respondidos não deve ser lida como correção automática de
    viés de não resposta.
    """
    por_estrato: dict[str, list[VereditoQA]] = {}
    for veredito in vereditos:
        if veredito.peso < 0:
            raise ValueError("peso de QA não pode ser negativo")
        por_estrato.setdefault(veredito.estrato, []).append(veredito)

    relatorios: list[RelatorioEstrato] = []
    erros_gerais: list[float] = []
    pesos_gerais: list[float] = []
    for estrato in sorted(por_estrato):
        itens = por_estrato[estrato]
        respondidos = [(item, item.erro) for item in itens if item.erro is not None]
        erros = [erro for _, erro in respondidos if erro is not None]
        pesos = [item.peso for item, _ in respondidos]
        soma_pesos = sum(pesos)
        taxa = (
            sum(peso * erro for peso, erro in zip(pesos, erros, strict=True)) / soma_pesos
            if soma_pesos > 0
            else None
        )
        nao_avaliaveis = sum(
            item.resultado in {"abstencao", "nao_avaliavel", "precisa_adjudicacao"}
            for item in itens
        )
        pendentes = len(itens) - len(respondidos) - nao_avaliaveis
        populacoes = {item.populacao_estrato for item in itens if item.populacao_estrato}
        relatorios.append(
            RelatorioEstrato(
                estrato=estrato,
                n_amostrado=len(itens),
                n_respondido=len(respondidos),
                n_pendente=max(0, pendentes),
                n_nao_avaliavel=nao_avaliaveis,
                n_corretos=sum(item.erro == 0.0 for item, _ in respondidos),
                n_parciais=sum(item.resultado == "parcial" for item in itens),
                taxa_erro=taxa,
                ic_95=_intervalo_ponderado(erros, pesos) if erros else None,
                populacao=next(iter(populacoes)) if len(populacoes) == 1 else None,
            )
        )
        erros_gerais.extend(erros)
        pesos_gerais.extend(pesos)

    soma_pesos = sum(pesos_gerais)
    taxa_geral = (
        sum(peso * erro for peso, erro in zip(pesos_gerais, erros_gerais, strict=True))
        / soma_pesos
        if soma_pesos > 0
        else None
    )
    n_nao_avaliavel = sum(r.n_nao_avaliavel for r in relatorios)
    n_pendente = sum(r.n_pendente for r in relatorios)
    return RelatorioQA(
        por_estrato=tuple(relatorios),
        taxa_erro_geral_ponderada=taxa_geral,
        ic_95_geral=(
            _intervalo_ponderado(erros_gerais, pesos_gerais) if erros_gerais else None
        ),
        n_amostrado=len(vereditos),
        n_respondido=len(erros_gerais),
        n_pendente=n_pendente,
        n_nao_avaliavel=n_nao_avaliavel,
    )


@dataclass(frozen=True)
class MetricasClassificacao:
    matriz: tuple[tuple[str, str, int], ...]
    precisao_macro: float | None
    recall_macro: float | None
    f1_macro: float | None


def metricas_classificacao(pares: list[tuple[str, str]]) -> MetricasClassificacao:
    """Matriz ``(humano, proposta, n)`` e macro-métricas multiclasse."""
    if not pares:
        return MetricasClassificacao((), None, None, None)
    contagens: dict[tuple[str, str], int] = {}
    for esperado, previsto in pares:
        contagens[(esperado, previsto)] = contagens.get((esperado, previsto), 0) + 1
    classes = sorted({valor for par in pares for valor in par})
    precisoes: list[float] = []
    recalls: list[float] = []
    f1s: list[float] = []
    for classe in classes:
        vp = contagens.get((classe, classe), 0)
        previstos = sum(n for (_, previsto), n in contagens.items() if previsto == classe)
        esperados = sum(n for (esperado, _), n in contagens.items() if esperado == classe)
        precisao = vp / previstos if previstos else 0.0
        recall = vp / esperados if esperados else 0.0
        f1 = 2 * precisao * recall / (precisao + recall) if precisao + recall else 0.0
        precisoes.append(precisao)
        recalls.append(recall)
        f1s.append(f1)
    return MetricasClassificacao(
        matriz=tuple((e, p, n) for (e, p), n in sorted(contagens.items())),
        precisao_macro=sum(precisoes) / len(precisoes),
        recall_macro=sum(recalls) / len(recalls),
        f1_macro=sum(f1s) / len(f1s),
    )


def brier_score(confiancas: list[float], acertos: list[bool]) -> float | None:
    if not confiancas:
        return None
    if len(confiancas) != len(acertos):
        raise ValueError("confianças e acertos precisam ter o mesmo tamanho")
    return sum((c - float(a)) ** 2 for c, a in zip(confiancas, acertos, strict=True)) / len(
        confiancas
    )
