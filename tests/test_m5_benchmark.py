from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from synditracker.eval.benchmark import (
    BenchmarkError,
    ChamadaBenchmark,
    OrcamentoBenchmark,
    comparar_execucoes,
    executar_benchmark,
    gerar_relatorio_versionado,
    resumir_execucao,
)
from synditracker.eval.harness import GoldEvento
from synditracker.eval.matrix import CandidatoLLM, MatrizLLM, carregar_matriz
from synditracker.eval.protocol import CorpusCarregado, carregar_corpus
from synditracker.llm.client import LLMTimeout
from synditracker.llm.schemas import TriagemResultado

RAIZ = Path(__file__).parents[1]


def _corpus(tmp_path: Path, *, congelado: bool = True) -> CorpusCarregado:
    itens: list[dict[str, object]] = []
    for id_, idioma, positivo in (("positivo", "pt", True), ("negativo", "es", False)):
        (tmp_path / f"{id_}.json").write_text(
            json.dumps(
                {
                    "id": id_,
                    "documento_texto": f"Texto do caso {id_}.",
                    "documento_idioma": idioma,
                    "fonte_url": f"https://example.org/{id_}",
                    "fonte_publisher": "Fixture",
                    "tier1_esperado": positivo,
                }
            ),
            encoding="utf-8",
        )
        itens.append(
            {
                "id": id_,
                "arquivo": f"{id_}.json",
                "particao": "teste",
                "familia_documental_id": f"familia-{id_}",
                "evento_id": f"evento-{id_}" if positivo else None,
                "idioma": idioma,
                "tipo_fonte": "sindical_pequena",
                "origem_rotulo": "adjudicado",
                "texto_origem": "pipeline_bruto",
                "evidencia_suficiente": True,
                "positivo": positivo,
                "revisores": ["a", "b"],
                "adjudicacao_id": f"adj-{id_}",
            }
        )
    manifesto = tmp_path / "manifesto.yaml"
    manifesto.write_text(
        yaml.safe_dump(
            {
                "nome": "comparacao-fixture",
                "versao": "1",
                "criado_em": "2026-09-06T10:00:00Z",
                "congelado_em": "2026-09-06T11:00:00Z" if congelado else None,
                "dupla_codificacao_probabilistica": True,
                "notas": "fixture",
                "itens": itens,
            }
        ),
        encoding="utf-8",
    )
    return carregar_corpus(manifesto)


def _arquivos_config(tmp_path: Path) -> tuple[Path, Path]:
    prompt = tmp_path / "tier1.jinja"
    codebook = tmp_path / "codebook.yaml"
    prompt.write_text("{{ texto }}", encoding="utf-8")
    codebook.write_text("versao: '1'", encoding="utf-8")
    return prompt, codebook


def _chamada(
    documento: GoldEvento,
    candidato: CandidatoLLM,
    previsto: bool,
    *,
    latencia_ms: int = 100,
) -> ChamadaBenchmark:
    return ChamadaBenchmark(
        dado=TriagemResultado(
            e_acao_sindical=previsto,
            confianca=0.9,
            justificativa=documento.id,
        ),
        provider_upstream="DeepInfra",
        modelo_resposta=candidato.modelo,
        finish_reason="tool_calls",
        tentativas=1,
        saida_hash=f"hash-{candidato.id}-{documento.id}",
        tokens_in=100,
        tokens_cache_read=20,
        tokens_out=10,
        latencia_ms=latencia_ms,
        custo_faturado_usd=0.001,
    )


def _executar(
    conn: sqlite3.Connection,
    tmp_path: Path,
    corpus: CorpusCarregado,
    matriz: MatrizLLM,
    candidato: CandidatoLLM,
    invocar: object,
) -> int:
    prompt, codebook = _arquivos_config(tmp_path)
    resultado = executar_benchmark(
        conn,
        corpus=corpus,
        matriz=matriz,
        candidato=candidato,
        tarefa="tier1",
        modo="comparacao",
        particao="teste",
        repeticao=1,
        orcamento=OrcamentoBenchmark(max_documentos=10, max_custo_usd=1),
        prompt_path=prompt,
        schema=TriagemResultado,
        codebook_path=codebook,
        codebook_versao="1",
        invocar=invocar,  # type: ignore[arg-type]
        agora=lambda: "2026-09-06T12:00:00Z",
    )
    return resultado.execucao_id


def test_runner_persiste_metricas_e_compara_mesmos_itens(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    corpus = _corpus(tmp_path)
    matriz = carregar_matriz(RAIZ / "config" / "sindical" / "benchmark_llms.yaml")
    incumbent = matriz.candidato("incumbent-v4-flash")
    desafiante = matriz.candidato("desafiante-glm-flash")

    id_incumbent = _executar(
        migrated_conn,
        tmp_path,
        corpus,
        matriz,
        incumbent,
        lambda doc, candidato, _tarefa: _chamada(doc, candidato, False),
    )
    id_desafiante = _executar(
        migrated_conn,
        tmp_path,
        corpus,
        matriz,
        desafiante,
        lambda doc, candidato, _tarefa: _chamada(doc, candidato, True, latencia_ms=200),
    )

    resumo = resumir_execucao(migrated_conn, id_desafiante)
    comparacao = comparar_execucoes(migrated_conn, id_incumbent, id_desafiante)
    relatorio = gerar_relatorio_versionado(
        migrated_conn,
        (id_incumbent, id_desafiante),
        gerado_em="2026-09-06T13:00:00Z",
        comparacao=(id_incumbent, id_desafiante),
    )

    assert resumo.respostas_validas == 2
    assert resumo.precisao == pytest.approx(0.5)
    assert resumo.recall == pytest.approx(1)
    assert resumo.f1 == pytest.approx(2 / 3)
    assert resumo.brier == pytest.approx(0.41)
    assert resumo.ece == pytest.approx(0.4)
    assert resumo.p95_ms == 200
    assert resumo.custo_total_usd == pytest.approx(0.002)
    assert resumo.custo_por_documento_usd == pytest.approx(0.001)
    assert comparacao.pares == 2
    assert (comparacao.vitorias_desafiante, comparacao.derrotas_desafiante) == (1, 1)
    assert comparacao.por_idioma == (("es", 0, 1, 0), ("pt", 1, 0, 0))
    assert relatorio["formato"] == "synditracker.m5.benchmark"
    assert len(relatorio["execucoes"]) == 2  # type: ignore[arg-type]
    assert relatorio["comparacao_pareada"]["pares"] == 2  # type: ignore[index]
    assert migrated_conn.execute("SELECT COUNT(*) FROM evento").fetchone()[0] == 0


def test_runner_registra_timeout_e_continua_lote(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    corpus = _corpus(tmp_path)
    matriz = carregar_matriz(RAIZ / "config" / "sindical" / "benchmark_llms.yaml")
    candidato = matriz.candidato("incumbent-v4-flash")

    def invocar(doc: GoldEvento, cand: CandidatoLLM, _tarefa: str) -> ChamadaBenchmark:
        if doc.id == "positivo":
            raise LLMTimeout("tempo esgotado")
        return _chamada(doc, cand, False)

    execucao_id = _executar(migrated_conn, tmp_path, corpus, matriz, candidato, invocar)

    status = migrated_conn.execute(
        "SELECT status, motivo_termino FROM execucao_avaliacao WHERE id = ?",
        (execucao_id,),
    ).fetchone()
    respostas = migrated_conn.execute(
        "SELECT status FROM resposta_avaliacao WHERE execucao_id = ? ORDER BY id",
        (execucao_id,),
    ).fetchall()
    assert tuple(linha["status"] for linha in respostas) == ("timeout", "ok")
    assert status["status"] == "concluida"
    assert status["motivo_termino"] == "itens_esgotados"


def test_fallback_nao_recebe_credito_de_qualidade_mas_schema_e_contado(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    corpus = _corpus(tmp_path)
    matriz = carregar_matriz(RAIZ / "config" / "sindical" / "benchmark_llms.yaml")
    candidato = matriz.candidato("incumbent-v4-flash")

    def invocar(doc: GoldEvento, cand: CandidatoLLM, _tarefa: str) -> ChamadaBenchmark:
        chamada = _chamada(doc, cand, doc.tier1_esperado)
        return ChamadaBenchmark(**{**chamada.__dict__, "provider_upstream": "upstream-inesperado"})

    execucao_id = _executar(migrated_conn, tmp_path, corpus, matriz, candidato, invocar)
    resumo = resumir_execucao(migrated_conn, execucao_id)

    assert resumo.respostas_validas == 0
    assert resumo.schema_valido == pytest.approx(1)
    assert resumo.recall == pytest.approx(0)
    assert resumo.brier is None
    assert (
        migrated_conn.execute(
            "SELECT SUM(fallback_usado) FROM resposta_avaliacao WHERE execucao_id = ?",
            (execucao_id,),
        ).fetchone()[0]
        == 2
    )


def test_comparacao_recusa_corpus_nao_congelado(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    corpus = _corpus(tmp_path, congelado=False)
    matriz = carregar_matriz(RAIZ / "config" / "sindical" / "benchmark_llms.yaml")
    candidato = matriz.candidato("incumbent-v4-flash")
    prompt, codebook = _arquivos_config(tmp_path)

    with pytest.raises(BenchmarkError, match="corpus congelado"):
        executar_benchmark(
            migrated_conn,
            corpus=corpus,
            matriz=matriz,
            candidato=candidato,
            tarefa="tier1",
            modo="comparacao",
            particao="teste",
            repeticao=1,
            orcamento=OrcamentoBenchmark(2, 1),
            prompt_path=prompt,
            schema=TriagemResultado,
            codebook_path=codebook,
            codebook_versao="1",
            invocar=lambda doc, cand, _tarefa: _chamada(doc, cand, True),
            agora=lambda: "2026-09-06T12:00:00Z",
        )
