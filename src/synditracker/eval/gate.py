"""Gate conservador e auditável de promoção do M5.8."""

from __future__ import annotations

import json
import random
import sqlite3
from collections import defaultdict
from dataclasses import asdict, dataclass
from statistics import fmean
from typing import Literal

from synditracker.eval.benchmark import ResumoExecucao, resumir_execucao
from synditracker.eval.routing import PoliticaPromocao


class GateError(ValueError):
    pass


@dataclass(frozen=True)
class CriterioGate:
    nome: str
    passou: bool
    valor: object


ResultadoPromocao = Literal["inconclusiva", "manter_incumbent", "aprovar_canario"]


@dataclass(frozen=True)
class DecisaoPromocao:
    decisao_id: int
    resultado: ResultadoPromocao
    criterios: tuple[CriterioGate, ...]


def _execucoes(
    conn: sqlite3.Connection, ids: tuple[int, ...]
) -> tuple[sqlite3.Row, ...]:
    if not ids:
        return ()
    placeholders = ",".join("?" for _ in ids)
    return tuple(
        conn.execute(
            f"SELECT * FROM execucao_avaliacao WHERE id IN ({placeholders}) ORDER BY repeticao",  # noqa: S608
            ids,
        ).fetchall()
    )


def _validar_pares(
    incumbent: tuple[sqlite3.Row, ...], desafiante: tuple[sqlite3.Row, ...]
) -> str:
    if len(incumbent) != len(desafiante):
        raise GateError("incumbent e desafiante precisam ter o mesmo número de repetições")
    if not incumbent:
        raise GateError("gate exige execuções de benchmark")
    assinaturas: set[tuple[object, ...]] = set()
    for a, b in zip(incumbent, desafiante, strict=True):
        if a["repeticao"] != b["repeticao"]:
            raise GateError("repetições não pareadas")
        assinaturas.add(
            (
                a["corpus_id"],
                a["tarefa"],
                a["prompt_hash"],
                a["schema_hash"],
                a["codebook_hash"],
            )
        )
        if (
            a["corpus_id"] != b["corpus_id"]
            or a["tarefa"] != b["tarefa"]
            or a["prompt_hash"] != b["prompt_hash"]
            or a["schema_hash"] != b["schema_hash"]
            or a["codebook_hash"] != b["codebook_hash"]
        ):
            raise GateError("pares precisam usar o mesmo corpus, tarefa, prompt, schema e codebook")
    if len(assinaturas) != 1:
        raise GateError("repetições precisam manter o mesmo instrumento")
    return str(incumbent[0]["tarefa"])


def _correto(tarefa: str, status: str, previsto: str | None, esperado: str) -> bool:
    if status != "ok" or previsto is None:
        return False
    p, e = json.loads(previsto), json.loads(esperado)
    campo = "e_acao_sindical" if tarefa == "tier1" else "tipo_repertorio"
    return bool(p.get(campo) == e.get(campo))


def _diferencas_pareadas(
    conn: sqlite3.Connection,
    pares: tuple[tuple[int, int], ...],
    tarefa: str,
) -> tuple[dict[str, list[int]], dict[str, list[int]], dict[str, list[int]]]:
    grupos: dict[str, list[int]] = defaultdict(list)
    idiomas: dict[str, list[int]] = defaultdict(list)
    regioes: dict[str, list[int]] = defaultdict(list)
    for incumbent_id, desafiante_id in pares:
        linhas = conn.execute(
            """
            SELECT ia.familia_documental_id, ia.evento_grupo_id, ia.metadados,
                   a.status AS status_a, a.previsto AS previsto_a, a.esperado,
                   b.status AS status_b, b.previsto AS previsto_b
            FROM resposta_avaliacao a
            JOIN resposta_avaliacao b ON b.item_id = a.item_id
            JOIN item_corpus_avaliacao ia ON ia.id = a.item_id
            WHERE a.execucao_id = ? AND b.execucao_id = ?
            """,
            (incumbent_id, desafiante_id),
        ).fetchall()
        for linha in linhas:
            a = _correto(tarefa, linha["status_a"], linha["previsto_a"], linha["esperado"])
            b = _correto(tarefa, linha["status_b"], linha["previsto_b"], linha["esperado"])
            diferenca = int(b) - int(a)
            metadados = json.loads(linha["metadados"])
            grupo = str(linha["evento_grupo_id"] or linha["familia_documental_id"])
            idioma = str(metadados.get("idioma", "und"))
            regiao = metadados.get("regiao")
            grupos[grupo].append(diferenca)
            idiomas[idioma].append(diferenca)
            if isinstance(regiao, str) and regiao:
                regioes[regiao].append(diferenca)
    return grupos, idiomas, regioes


def _intervalo_por_grupo(
    grupos: dict[str, list[int]], politica: PoliticaPromocao
) -> tuple[float, float]:
    medias = [fmean(valores) for valores in grupos.values()]
    if len(medias) < 2:
        return (-1.0, 1.0)
    gerador = random.Random(politica.semente)
    simulacoes = sorted(
        fmean(gerador.choices(medias, k=len(medias)))
        for _ in range(politica.reamostragens)
    )
    cauda = (1 - politica.confianca_intervalo) / 2
    inferior = simulacoes[int(cauda * (len(simulacoes) - 1))]
    superior = simulacoes[int((1 - cauda) * (len(simulacoes) - 1))]
    return inferior, superior


def _media(resumos: list[ResumoExecucao], campo: str) -> float | None:
    valores = [getattr(resumo, campo) for resumo in resumos]
    validos = [float(valor) for valor in valores if valor is not None]
    return fmean(validos) if len(validos) == len(valores) and validos else None


def _razao(desafiante: float | None, incumbent: float | None) -> float | None:
    if desafiante is None or incumbent is None:
        return None
    if incumbent == 0:
        return 1.0 if desafiante == 0 else float("inf")
    return desafiante / incumbent


def avaliar_promocao(
    conn: sqlite3.Connection,
    *,
    politica: PoliticaPromocao,
    candidato_id: str,
    execucoes_incumbent: tuple[int, ...],
    execucoes_desafiante: tuple[int, ...],
    criado_em: str,
) -> DecisaoPromocao:
    linhas_a = _execucoes(conn, execucoes_incumbent)
    linhas_b = _execucoes(conn, execucoes_desafiante)
    if len(linhas_a) != len(execucoes_incumbent) or len(linhas_b) != len(execucoes_desafiante):
        raise GateError("uma ou mais execuções não existem")
    tarefa = _validar_pares(linhas_a, linhas_b)
    resumos_a = [resumir_execucao(conn, int(linha["id"])) for linha in linhas_a]
    resumos_b = [resumir_execucao(conn, int(linha["id"])) for linha in linhas_b]
    pares = tuple(
        (int(a["id"]), int(b["id"])) for a, b in zip(linhas_a, linhas_b, strict=True)
    )
    grupos, idiomas, regioes = _diferencas_pareadas(conn, pares, tarefa)
    intervalo = _intervalo_por_grupo(grupos, politica)
    pares_completos = (
        sum(len(valores) for valores in grupos.values())
        == sum(resumo.total for resumo in resumos_a)
        == sum(resumo.total for resumo in resumos_b)
    )

    qualidade_campo = "f1" if tarefa == "tier1" else "macro_f1_categoria"
    qualidade_a = _media(resumos_a, qualidade_campo)
    qualidade_b = _media(resumos_b, qualidade_campo)
    evidencia_a = _media(resumos_a, "evidencia_suportada")
    evidencia_b = _media(resumos_b, "evidencia_suportada")
    ganho_qualidade = (
        qualidade_b - qualidade_a
        if qualidade_a is not None and qualidade_b is not None
        else None
    )
    ganho_evidencia = (
        evidencia_b - evidencia_a
        if evidencia_a is not None and evidencia_b is not None
        else None
    )
    recall_a, recall_b = _media(resumos_a, "recall"), _media(resumos_b, "recall")
    schema_b = _media(resumos_b, "schema_valido")
    custo_razao = _razao(
        _media(resumos_b, "custo_por_documento_usd"),
        _media(resumos_a, "custo_por_documento_usd"),
    )
    p95_razao = _razao(_media(resumos_b, "p95_ms"), _media(resumos_a, "p95_ms"))

    shadow = conn.execute(
        """SELECT id, varredura_id FROM execucao_shadow
           WHERE candidato_id = ? AND tarefa = 'sort' AND status = 'concluida'""",
        (candidato_id,),
    ).fetchall()
    shadow_ids = [int(linha["id"]) for linha in shadow]
    varreduras = {int(linha["varredura_id"]) for linha in shadow}
    nao_revisadas = 0
    acordos_insuficientes = 0
    vitorias_shadow = derrotas_shadow = 0
    for shadow_id in shadow_ids:
        nao_revisadas += int(
            conn.execute(
                """SELECT COUNT(*) FROM resposta_shadow rs
                   WHERE rs.execucao_id = ? AND rs.divergente = 1
                     AND NOT EXISTS (
                       SELECT 1 FROM revisao_shadow rv WHERE rv.resposta_id = rs.id
                     )""",
                (shadow_id,),
            ).fetchone()[0]
        )
        acordos_revisados = int(
            conn.execute(
                """SELECT COUNT(DISTINCT rs.id) FROM resposta_shadow rs
                   JOIN revisao_shadow rv ON rv.resposta_id = rs.id
                   WHERE rs.execucao_id = ? AND rs.divergente = 0""",
                (shadow_id,),
            ).fetchone()[0]
        )
        acordos_insuficientes += int(
            acordos_revisados < politica.min_acordos_revisados_por_varredura
        )
    if shadow_ids:
        placeholders = ",".join("?" for _ in shadow_ids)
        vereditos = conn.execute(
            f"""SELECT rv.veredito, COUNT(*) AS n FROM revisao_shadow rv
                JOIN resposta_shadow rs ON rs.id = rv.resposta_id
                WHERE rs.execucao_id IN ({placeholders}) GROUP BY rv.veredito""",  # noqa: S608
            shadow_ids,
        ).fetchall()
        por_veredito = {str(linha["veredito"]): int(linha["n"]) for linha in vereditos}
        vitorias_shadow = por_veredito.get("desafiante", 0)
        derrotas_shadow = por_veredito.get("producao", 0)

    idiomas_ausentes = sorted(politica.idiomas_criticos - idiomas.keys())
    regioes_ausentes = sorted(politica.regioes_criticas - regioes.keys())
    regressoes = sorted(
        chave
        for chave, valores in {**idiomas, **regioes}.items()
        if chave in politica.idiomas_criticos | politica.regioes_criticas and sum(valores) < 0
    )
    repeticoes_ok = len(linhas_a) >= politica.min_repeticoes and all(
        linha["status"] == "concluida" for linha in (*linhas_a, *linhas_b)
    )
    recall_ok = (
        tarefa != "tier1"
        or (
            recall_a is not None
            and recall_b is not None
            and recall_b >= recall_a - politica.max_regressao_recall
        )
    )
    ganho_ok = (
        ganho_qualidade is not None and ganho_qualidade >= politica.min_ganho_qualidade
    ) or (ganho_evidencia is not None and ganho_evidencia >= politica.min_ganho_qualidade)
    criterios = (
        CriterioGate("repeticoes", repeticoes_ok, len(linhas_a)),
        CriterioGate("pares_completos", pares_completos, sum(map(len, grupos.values()))),
        CriterioGate(
            "varreduras_shadow",
            len(varreduras) >= politica.min_varreduras_shadow,
            len(varreduras),
        ),
        CriterioGate("divergencias_revisadas", nao_revisadas == 0, nao_revisadas),
        CriterioGate(
            "acordos_revisados", acordos_insuficientes == 0, acordos_insuficientes
        ),
        CriterioGate(
            "estratos_cobertos",
            not idiomas_ausentes and not regioes_ausentes,
            {"idiomas": idiomas_ausentes, "regioes": regioes_ausentes},
        ),
        CriterioGate("recall", recall_ok, {"incumbent": recall_a, "desafiante": recall_b}),
        CriterioGate(
            "ganho_qualidade_ou_evidencia",
            ganho_ok,
            {"qualidade": ganho_qualidade, "evidencia": ganho_evidencia},
        ),
        CriterioGate(
            "schema",
            schema_b is not None and schema_b >= politica.min_schema_valido,
            schema_b,
        ),
        CriterioGate(
            "custo",
            custo_razao is not None and custo_razao <= politica.max_razao_custo,
            custo_razao,
        ),
        CriterioGate(
            "latencia_p95",
            p95_razao is not None and p95_razao <= politica.max_razao_p95,
            p95_razao,
        ),
        CriterioGate("incerteza_agrupada", intervalo[0] > 0, intervalo),
        CriterioGate("sem_regressao_estrato", not regressoes, regressoes),
        CriterioGate(
            "shadow_humano",
            vitorias_shadow >= derrotas_shadow,
            {"vitorias": vitorias_shadow, "derrotas": derrotas_shadow},
        ),
    )
    precondicoes = criterios[:6]
    if not all(criterio.passou for criterio in precondicoes):
        resultado: ResultadoPromocao = "inconclusiva"
    elif all(criterio.passou for criterio in criterios[5:]):
        resultado = "aprovar_canario"
    else:
        resultado = "manter_incumbent"

    anterior = politica.roteamento.producao_por_tier.get(1 if tarefa == "tier1" else 2)
    evidencia = {"criterios": [asdict(criterio) for criterio in criterios]}
    cursor = conn.execute(
        """
        INSERT INTO decisao_promocao_llm
          (politica_versao, candidato_id, tarefa, resultado, execucoes_incumbent,
           execucoes_desafiante, evidencia, roteamento_anterior, roteamento_proposto,
           criado_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            politica.versao,
            candidato_id,
            tarefa,
            resultado,
            json.dumps(execucoes_incumbent),
            json.dumps(execucoes_desafiante),
            json.dumps(evidencia, ensure_ascii=False, sort_keys=True),
            json.dumps({"candidato": anterior, "rollback": politica.roteamento.rollback}),
            json.dumps({"candidato": candidato_id, "modo": "canario"}),
            criado_em,
        ),
    )
    assert cursor.lastrowid is not None
    return DecisaoPromocao(cursor.lastrowid, resultado, criterios)
