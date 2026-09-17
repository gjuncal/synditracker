"""Executor e relatório offline reproduzível do benchmark M5.4–M5.5."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections import defaultdict
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from synditracker.eval.harness import GoldEvento
from synditracker.eval.matrix import CandidatoLLM, MatrizLLM
from synditracker.eval.protocol import CorpusCarregado, Particao
from synditracker.eval.store import (
    ConfiguracaoExecucao,
    RespostaAvaliacao,
    finalizar_execucao,
    iniciar_execucao,
    registrar_corpus_classificacao,
    registrar_resposta,
)
from synditracker.llm.client import LLMTimeout

TarefaBenchmark = Literal["tier1", "tier2"]
ModoBenchmark = Literal["compatibilidade", "comparacao"]


class BenchmarkError(ValueError):
    pass


@dataclass(frozen=True)
class OrcamentoBenchmark:
    max_documentos: int
    max_custo_usd: float

    def __post_init__(self) -> None:
        if self.max_documentos < 1:
            raise ValueError("max_documentos deve ser positivo")
        if self.max_custo_usd <= 0:
            raise ValueError("max_custo_usd deve ser positivo")


@dataclass(frozen=True)
class ChamadaBenchmark:
    dado: BaseModel
    provider_upstream: str | None
    modelo_resposta: str | None
    finish_reason: str | None
    tentativas: int
    saida_hash: str
    tokens_in: int | None
    tokens_cache_read: int | None
    tokens_out: int | None
    latencia_ms: int
    custo_faturado_usd: float | None
    custo_retries_usd: float | None = None


Invocador = Callable[[GoldEvento, CandidatoLLM, TarefaBenchmark], ChamadaBenchmark]


@dataclass(frozen=True)
class ResultadoBenchmark:
    execucao_id: int
    selecionados: int
    processados: int
    sucessos: int
    falhas: int
    custo_usd: float
    motivo_termino: str


def hash_arquivo(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def hash_schema(schema: type[BaseModel]) -> str:
    canonico = json.dumps(
        schema.model_json_schema(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def normalizar_upstream(valor: str) -> str:
    return "".join(caractere for caractere in valor.casefold() if caractere.isalnum())


def estimar_custo(chamada: ChamadaBenchmark, candidato: CandidatoLLM) -> float | None:
    if chamada.tokens_in is None and chamada.tokens_out is None:
        return None
    tokens_in = chamada.tokens_in or 0
    cache = min(chamada.tokens_cache_read or 0, tokens_in)
    miss = tokens_in - cache
    preco_cache = candidato.preco.input_cache_hit
    if cache and preco_cache is None:
        return None
    custo = (
        miss * candidato.preco.input_cache_miss
        + cache * (preco_cache or 0)
        + (chamada.tokens_out or 0) * candidato.preco.output
    ) / 1_000_000
    return round(custo, 8)


def _esperado(tarefa: TarefaBenchmark, documento: GoldEvento) -> dict[str, object]:
    if tarefa == "tier1":
        return {"e_acao_sindical": documento.tier1_esperado}
    if documento.tier2_esperado is None:
        raise BenchmarkError(f"{documento.id}: tier2_esperado ausente")
    return documento.tier2_esperado.model_dump(mode="json")


def _metricas_item(
    tarefa: TarefaBenchmark, documento: GoldEvento, previsto: dict[str, object]
) -> dict[str, object]:
    if tarefa != "tier2":
        return {}
    spans_raw = previsto.get("spans_evidencia", [])
    spans = spans_raw if isinstance(spans_raw, list) else []
    textos = [span.get("texto") for span in spans if isinstance(span, dict)]
    citacoes = [texto for texto in textos if isinstance(texto, str) and texto]
    suportadas = sum(citacao in documento.documento_texto for citacao in citacoes)
    return {
        "spans_evidencia": len(citacoes),
        "spans_suportados": suportadas,
        "todas_evidencias_suportadas": bool(citacoes) and suportadas == len(citacoes),
    }


def status_erro(exc: Exception) -> Literal["timeout", "schema_invalido", "erro"]:
    if isinstance(exc, LLMTimeout):
        return "timeout"
    texto = f"{type(exc).__name__}: {exc}".casefold()
    if "schema" in texto or "validation" in texto or "json" in texto:
        return "schema_invalido"
    return "erro"


def executar_benchmark(
    conn: sqlite3.Connection,
    *,
    corpus: CorpusCarregado,
    matriz: MatrizLLM,
    candidato: CandidatoLLM,
    tarefa: TarefaBenchmark,
    modo: ModoBenchmark,
    particao: Particao,
    repeticao: int,
    orcamento: OrcamentoBenchmark,
    prompt_path: Path,
    schema: type[BaseModel],
    codebook_path: Path,
    codebook_versao: str,
    invocar: Invocador,
    agora: Callable[[], str],
) -> ResultadoBenchmark:
    """Executa sem fallback e persiste cada resposta antes de avançar ao próximo item."""
    if candidato.disponibilidade != "disponivel":
        raise BenchmarkError(f"candidato {candidato.id} não está disponível")
    if tarefa not in candidato.tarefas:
        raise BenchmarkError(f"candidato {candidato.id} não declara suporte a {tarefa}")
    if modo == "comparacao":
        if corpus.manifesto.congelado_em is None:
            raise BenchmarkError("comparação exige corpus congelado")
        if particao not in {"teste", "temporal"}:
            raise BenchmarkError("comparação só pode usar partição teste ou temporal")

    selecionados = [
        (item, documento)
        for item, documento in corpus.documentos
        if item.particao == particao and (tarefa == "tier1" or documento.tier2_esperado is not None)
    ][: orcamento.max_documentos]
    if not selecionados:
        raise BenchmarkError(f"nenhum item elegível na partição {particao} para {tarefa}")

    corpus_id = registrar_corpus_classificacao(conn, corpus, criado_em=agora())
    parametros = {
        "matriz_versao": matriz.versao,
        "modo": modo,
        "particao": particao,
        "mode_instructor": candidato.mode_instructor,
        "modo_structured_output": candidato.modo_structured_output,
        "timeout_s": candidato.timeout_s,
        "max_tokens": candidato.max_tokens,
        "max_retries": candidato.max_retries,
        "temperatura": candidato.temperatura,
        "reasoning": candidato.reasoning,
        "request_options": candidato.request_options,
    }
    config = ConfiguracaoExecucao(
        tarefa=tarefa,
        modelo_solicitado=candidato.modelo,
        endpoint=str(candidato.endpoint),
        provider=candidato.provider,
        upstream_exigido=candidato.upstream_exigido,
        prompt_versao=prompt_path.name,
        prompt_hash=hash_arquivo(prompt_path),
        schema_versao=schema.__name__,
        schema_hash=hash_schema(schema),
        codebook_versao=codebook_versao,
        codebook_hash=hash_arquivo(codebook_path),
        parametros=parametros,
        preco_versao=(f"{candidato.upstream_exigido}:{candidato.preco.verificado_em.isoformat()}"),
        orcamento={
            "max_documentos": orcamento.max_documentos,
            "max_custo_usd": orcamento.max_custo_usd,
        },
        fallback_permitido=False,
        repeticao=repeticao,
    )
    execucao_id = iniciar_execucao(conn, corpus_id=corpus_id, config=config, iniciada_em=agora())
    ids_itens = {
        str(row["chave"]): int(row["id"])
        for row in conn.execute(
            "SELECT id, chave FROM item_corpus_avaliacao WHERE corpus_id = ?", (corpus_id,)
        )
    }

    processados = sucessos = falhas = 0
    custo_total = 0.0
    motivo = "itens_esgotados"
    try:
        for item, documento in selecionados:
            if custo_total >= orcamento.max_custo_usd:
                motivo = "orcamento_custo"
                break
            processados += 1
            try:
                chamada = invocar(documento, candidato, tarefa)
                previsto = chamada.dado.model_dump(mode="json")
                custo_estimado = estimar_custo(chamada, candidato)
                custo_contabil = chamada.custo_faturado_usd
                if custo_contabil is None:
                    custo_contabil = custo_estimado
                custo_total += custo_contabil or 0.0

                upstream_ok = chamada.provider_upstream is not None and normalizar_upstream(
                    chamada.provider_upstream
                ) == normalizar_upstream(candidato.upstream_exigido)
                modelo_ok = chamada.modelo_resposta in {None, candidato.modelo}
                fallback = not upstream_ok or not modelo_ok
                status: Literal["ok", "erro"] = "erro" if fallback else "ok"
                if fallback:
                    falhas += 1
                else:
                    sucessos += 1
                registrar_resposta(
                    conn,
                    execucao_id=execucao_id,
                    item_id=ids_itens[item.id],
                    resposta=RespostaAvaliacao(
                        status=status,
                        provider_upstream=chamada.provider_upstream,
                        modelo_resposta=chamada.modelo_resposta,
                        finish_reason=chamada.finish_reason,
                        tentativas=chamada.tentativas,
                        fallback_usado=fallback,
                        schema_valido=True,
                        saida_hash=chamada.saida_hash,
                        previsto=previsto,
                        esperado=_esperado(tarefa, documento),
                        erro_tipo="roteamento_divergente" if fallback else None,
                        tokens_in=chamada.tokens_in,
                        tokens_cache_read=chamada.tokens_cache_read,
                        tokens_out=chamada.tokens_out,
                        latencia_ms=chamada.latencia_ms,
                        custo_faturado_usd=chamada.custo_faturado_usd,
                        custo_estimado_usd=custo_estimado,
                        custo_retries_usd=chamada.custo_retries_usd,
                        metricas=_metricas_item(tarefa, documento, previsto),
                    ),
                    criado_em=agora(),
                )
            except Exception as exc:  # noqa: BLE001 — falha de candidato não aborta o lote
                falhas += 1
                tipo_status = status_erro(exc)
                registrar_resposta(
                    conn,
                    execucao_id=execucao_id,
                    item_id=ids_itens[item.id],
                    resposta=RespostaAvaliacao(
                        status=tipo_status,
                        schema_valido=False if tipo_status == "schema_invalido" else None,
                        erro_tipo=type(exc).__name__,
                        erro_mensagem=str(exc)[:500],
                        esperado=_esperado(tarefa, documento),
                    ),
                    criado_em=agora(),
                )
        metricas: dict[str, object] = {
            "selecionados": len(selecionados),
            "processados": processados,
            "sucessos": sucessos,
            "falhas": falhas,
            "custo_usd": round(custo_total, 8),
        }
        finalizar_execucao(
            conn,
            execucao_id,
            status="concluida",
            concluida_em=agora(),
            motivo_termino=motivo,
            metricas=metricas,
        )
    except BaseException:
        finalizar_execucao(
            conn,
            execucao_id,
            status="interrompida",
            concluida_em=agora(),
            motivo_termino="excecao_nao_tratada",
            metricas={"processados": processados, "sucessos": sucessos, "falhas": falhas},
        )
        raise
    return ResultadoBenchmark(
        execucao_id=execucao_id,
        selecionados=len(selecionados),
        processados=processados,
        sucessos=sucessos,
        falhas=falhas,
        custo_usd=round(custo_total, 8),
        motivo_termino=motivo,
    )


@dataclass(frozen=True)
class ResumoExecucao:
    execucao_id: int
    tarefa: str
    modelo: str
    total: int
    respostas_validas: int
    schema_valido: float | None
    precisao: float | None
    recall: float | None
    f1: float | None
    brier: float | None
    ece: float | None
    macro_f1_categoria: float | None
    acuracia_campos: tuple[tuple[str, int, int], ...]
    evidencia_suportada: float | None
    p50_ms: int | None
    p95_ms: int | None
    custo_total_usd: float
    custo_por_documento_usd: float | None
    custo_por_acerto_usd: float | None


def _percentil(valores: list[int], proporcao: float) -> int | None:
    if not valores:
        return None
    ordenados = sorted(valores)
    indice = max(math.ceil(len(ordenados) * proporcao) - 1, 0)
    return ordenados[indice]


def _f1_macro_categoria(pares: list[tuple[str, str | None]]) -> float | None:
    classes = sorted({esperado for esperado, _ in pares} | {p for _, p in pares if p is not None})
    if not classes:
        return None
    valores: list[float] = []
    for classe in classes:
        tp = sum(e == classe and p == classe for e, p in pares)
        fp = sum(e != classe and p == classe for e, p in pares)
        fn = sum(e == classe and p != classe for e, p in pares)
        denominador = 2 * tp + fp + fn
        valores.append((2 * tp / denominador) if denominador else 0.0)
    return sum(valores) / len(valores)


def _calibracao_binaria(
    observacoes: list[tuple[bool, bool, float]], *, n_bins: int = 10
) -> tuple[float | None, float | None]:
    """Calcula Brier/ECE; confiança é convertida em probabilidade da classe positiva."""
    if not observacoes:
        return None, None
    probabilidades = [
        (confianca if previsto else 1 - confianca, int(esperado))
        for esperado, previsto, confianca in observacoes
    ]
    brier = sum((probabilidade - esperado) ** 2 for probabilidade, esperado in probabilidades)
    brier /= len(probabilidades)
    ece = 0.0
    for indice in range(n_bins):
        minimo = indice / n_bins
        maximo = (indice + 1) / n_bins
        bin_atual = [
            (probabilidade, esperado)
            for probabilidade, esperado in probabilidades
            if minimo <= probabilidade < maximo or (indice == n_bins - 1 and probabilidade == 1)
        ]
        if not bin_atual:
            continue
        confianca_media = sum(par[0] for par in bin_atual) / len(bin_atual)
        acuracia_media = sum(par[1] for par in bin_atual) / len(bin_atual)
        ece += len(bin_atual) / len(probabilidades) * abs(confianca_media - acuracia_media)
    return brier, ece


def resumir_execucao(conn: sqlite3.Connection, execucao_id: int) -> ResumoExecucao:
    execucao = conn.execute(
        "SELECT tarefa, modelo_solicitado FROM execucao_avaliacao WHERE id = ?", (execucao_id,)
    ).fetchone()
    if execucao is None:
        raise BenchmarkError(f"execução {execucao_id} não existe")
    linhas = conn.execute(
        "SELECT * FROM resposta_avaliacao WHERE execucao_id = ? ORDER BY item_id",
        (execucao_id,),
    ).fetchall()
    tarefa = str(execucao["tarefa"])
    validas = [linha for linha in linhas if linha["status"] == "ok"]
    latencias = [int(linha["latencia_ms"]) for linha in validas if linha["latencia_ms"] is not None]
    custos = [
        float(linha["custo_faturado_usd"])
        if linha["custo_faturado_usd"] is not None
        else float(linha["custo_estimado_usd"] or 0)
        for linha in linhas
    ]
    precisao = recall = f1 = brier = ece = macro_f1 = evidencia = None
    campos: list[tuple[str, int, int]] = []
    acertos_principais = 0

    if tarefa == "tier1":
        tp = fp = fn = 0
        calibracao: list[tuple[bool, bool, float]] = []
        for linha in linhas:
            esperado = json.loads(linha["esperado"])["e_acao_sindical"]
            previsto_raw = (
                json.loads(linha["previsto"])
                if linha["status"] == "ok" and linha["previsto"]
                else None
            )
            previsto = previsto_raw.get("e_acao_sindical") if previsto_raw else None
            tp += int(esperado is True and previsto is True)
            fp += int(esperado is False and previsto is True)
            fn += int(esperado is True and previsto is not True)
            acertos_principais += int(previsto is not None and previsto == esperado)
            if previsto_raw is not None and isinstance(previsto_raw.get("confianca"), int | float):
                calibracao.append(
                    (bool(esperado), bool(previsto), float(previsto_raw["confianca"]))
                )
        precisao = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        denominador = 2 * tp + fp + fn
        f1 = 2 * tp / denominador if denominador else None
        brier, ece = _calibracao_binaria(calibracao)
    else:
        pares_categoria: list[tuple[str, str | None]] = []
        contagens: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        spans_total = spans_suportados = 0
        for linha in linhas:
            esperado = json.loads(linha["esperado"])
            previsto = (
                json.loads(linha["previsto"])
                if linha["status"] == "ok" and linha["previsto"]
                else None
            )
            categoria_prevista = previsto.get("tipo_repertorio") if previsto else None
            pares_categoria.append((esperado["tipo_repertorio"], categoria_prevista))
            acertos_principais += int(categoria_prevista == esperado["tipo_repertorio"])
            for campo in (
                "tipo_repertorio",
                "data_evento",
                "paises",
                "organizacoes_atores",
                "empresas_alvo",
                "resumo",
            ):
                contagens[campo][1] += 1
                contagens[campo][0] += int(
                    previsto is not None and previsto.get(campo) == esperado[campo]
                )
            metricas = json.loads(linha["metricas"])
            spans_total += int(metricas.get("spans_evidencia", 0))
            spans_suportados += int(metricas.get("spans_suportados", 0))
        macro_f1 = _f1_macro_categoria(pares_categoria)
        campos = [(campo, valores[0], valores[1]) for campo, valores in sorted(contagens.items())]
        evidencia = spans_suportados / spans_total if spans_total else None

    total = len(linhas)
    schemas_validos = sum(linha["schema_valido"] == 1 for linha in linhas)
    schema_valido = schemas_validos / total if total else None
    custo_total = round(sum(custos), 8)
    return ResumoExecucao(
        execucao_id=execucao_id,
        tarefa=tarefa,
        modelo=str(execucao["modelo_solicitado"]),
        total=total,
        respostas_validas=len(validas),
        schema_valido=schema_valido,
        precisao=precisao,
        recall=recall,
        f1=f1,
        brier=brier,
        ece=ece,
        macro_f1_categoria=macro_f1,
        acuracia_campos=tuple(campos),
        evidencia_suportada=evidencia,
        p50_ms=_percentil(latencias, 0.50),
        p95_ms=_percentil(latencias, 0.95),
        custo_total_usd=custo_total,
        custo_por_documento_usd=(custo_total / total) if total else None,
        custo_por_acerto_usd=(custo_total / acertos_principais) if acertos_principais else None,
    )


@dataclass(frozen=True)
class ComparacaoPareada:
    incumbent_id: int
    desafiante_id: int
    pares: int
    vitorias_desafiante: int
    derrotas_desafiante: int
    empates: int
    por_idioma: tuple[tuple[str, int, int, int], ...]


def gerar_relatorio_versionado(
    conn: sqlite3.Connection,
    execucoes_ids: tuple[int, ...],
    *,
    gerado_em: str,
    comparacao: tuple[int, int] | None = None,
) -> dict[str, object]:
    """Gera artefato JSON autocontido com configuração, métricas e confronto pareado."""
    if not execucoes_ids:
        raise BenchmarkError("relatório exige ao menos uma execução")
    execucoes: list[dict[str, object]] = []
    for execucao_id in execucoes_ids:
        row = conn.execute(
            "SELECT * FROM execucao_avaliacao WHERE id = ?", (execucao_id,)
        ).fetchone()
        if row is None:
            raise BenchmarkError(f"execução {execucao_id} não existe")
        resumo = resumir_execucao(conn, execucao_id)
        execucoes.append(
            {
                "id": execucao_id,
                "corpus_id": int(row["corpus_id"]),
                "tarefa": str(row["tarefa"]),
                "modelo_solicitado": str(row["modelo_solicitado"]),
                "endpoint": str(row["endpoint"]),
                "provider": str(row["provider"]),
                "upstream_exigido": row["upstream_exigido"],
                "prompt_versao": str(row["prompt_versao"]),
                "prompt_hash": str(row["prompt_hash"]),
                "schema_versao": str(row["schema_versao"]),
                "schema_hash": str(row["schema_hash"]),
                "codebook_versao": str(row["codebook_versao"]),
                "codebook_hash": str(row["codebook_hash"]),
                "parametros": json.loads(row["parametros"]),
                "preco_versao": row["preco_versao"],
                "orcamento": json.loads(row["orcamento"]),
                "repeticao": int(row["repeticao"]),
                "status": str(row["status"]),
                "motivo_termino": row["motivo_termino"],
                "metricas_lote": json.loads(row["metricas"]),
                "resumo": asdict(resumo),
            }
        )
    pareado = (
        asdict(comparar_execucoes(conn, comparacao[0], comparacao[1]))
        if comparacao is not None
        else None
    )
    return {
        "formato": "synditracker.m5.benchmark",
        "versao_formato": 1,
        "gerado_em": gerado_em,
        "execucoes": execucoes,
        "comparacao_pareada": pareado,
    }


def comparar_execucoes(
    conn: sqlite3.Connection, incumbent_id: int, desafiante_id: int
) -> ComparacaoPareada:
    execucoes = conn.execute(
        """SELECT id, corpus_id, tarefa FROM execucao_avaliacao WHERE id IN (?, ?)
           ORDER BY id""",
        (incumbent_id, desafiante_id),
    ).fetchall()
    if len(execucoes) != 2:
        raise BenchmarkError("as duas execuções precisam existir")
    por_id = {int(row["id"]): row for row in execucoes}
    a, b = por_id[incumbent_id], por_id[desafiante_id]
    if a["corpus_id"] != b["corpus_id"] or a["tarefa"] != b["tarefa"]:
        raise BenchmarkError("comparação pareada exige mesmo corpus e tarefa")
    tarefa = str(a["tarefa"])
    linhas = conn.execute(
        """
        SELECT ia.chave, ia.metadados, ra.status AS status_a,
               ra.previsto AS previsto_a, ra.esperado, rb.status AS status_b,
               rb.previsto AS previsto_b
        FROM resposta_avaliacao ra
        JOIN resposta_avaliacao rb ON rb.item_id = ra.item_id
        JOIN item_corpus_avaliacao ia ON ia.id = ra.item_id
        WHERE ra.execucao_id = ? AND rb.execucao_id = ?
        ORDER BY ia.chave
        """,
        (incumbent_id, desafiante_id),
    ).fetchall()

    def _correto(status: str, previsto_json: str | None, esperado_json: str) -> bool:
        if status != "ok" or previsto_json is None:
            return False
        previsto, esperado = json.loads(previsto_json), json.loads(esperado_json)
        if tarefa == "tier1":
            return bool(previsto.get("e_acao_sindical") == esperado["e_acao_sindical"])
        return bool(previsto.get("tipo_repertorio") == esperado["tipo_repertorio"])

    vitorias = derrotas = empates = 0
    estratos: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for linha in linhas:
        correto_a = _correto(linha["status_a"], linha["previsto_a"], linha["esperado"])
        correto_b = _correto(linha["status_b"], linha["previsto_b"], linha["esperado"])
        idioma = str(json.loads(linha["metadados"])["idioma"])
        if correto_b and not correto_a:
            vitorias += 1
            estratos[idioma][0] += 1
        elif correto_a and not correto_b:
            derrotas += 1
            estratos[idioma][1] += 1
        else:
            empates += 1
            estratos[idioma][2] += 1
    return ComparacaoPareada(
        incumbent_id=incumbent_id,
        desafiante_id=desafiante_id,
        pares=len(linhas),
        vitorias_desafiante=vitorias,
        derrotas_desafiante=derrotas,
        empates=empates,
        por_idioma=tuple(
            (idioma, valores[0], valores[1], valores[2])
            for idioma, valores in sorted(estratos.items())
        ),
    )
