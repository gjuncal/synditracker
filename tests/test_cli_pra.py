"""Ponta a ponta de `process --stage pra_b`/`pra_c`: chama as funções que o comando do
CLI de fato executa, com o OpenRouter mockado via respx (nenhum teste gasta chave real —
mesma disciplina de tests/test_tier1_rss.py). Verifica que as linhas de `codificacao`
aparecem exatamente como a UI de revisão as lê (repo.codificacoes_de_evento/campanha) —
é o teste que faltava acima de test_pra_schemas.py/test_repo_pra.py, que cobrem as
camadas de baixo mas não a integração real do comando."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from synditracker.cli import _process_pra_b, _process_pra_c
from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.settings import get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def db_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    caminho = tmp_path / "pra.db"
    monkeypatch.setenv("SYNDITRACKER_DB_PATH", str(caminho))
    monkeypatch.setenv("SYNDITRACKER_OPENROUTER_API_KEY", "chave-de-teste")
    conn = connect(caminho)
    apply_migrations(conn)
    conn.close()
    return caminho


def _resposta_tool_call(nome: str, argumentos: dict[str, object]) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "id": "x", "object": "chat.completion", "created": 1, "model": "deepseek-v4-flash",
            "choices": [{
                "index": 0, "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{
                        "id": "call_1", "type": "function",
                        "function": {"name": nome, "arguments": json.dumps(argumentos)},
                    }],
                },
            }],
            "usage": {"prompt_tokens": 2500, "completion_tokens": 120, "total_tokens": 2620,
                       "prompt_tokens_details": {"cached_tokens": 2000}},
        },
    )


def test_process_pra_b_insere_codificacao_visivel_na_ui(
    respx_mock: object, db_path: Path
) -> None:
    conn = connect(db_path)
    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('t', 'http://x', 'T', 'pt', 1, 24)"
    )
    fonte_id = conn.execute("SELECT id FROM fonte").fetchone()["id"]
    evento_id = repo.inserir_evento(
        conn, tipo_repertorio="greve_total", data_inicio="2026-08-01", data_fim="2026-08-01",
        escala=None, criado_em=_agora(), criado_por="teste",
    )
    conn.execute("UPDATE evento SET status_verificacao = 'proposto' WHERE id = ?", (evento_id,))
    doc_id = repo.inserir_documento(
        conn, fonte_id=fonte_id, url_canonica="http://x/1", content_hash="h1", titulo="t",
        texto="Trabalhadores entraram em greve geral por reajuste salarial.",
        data_pub="2026-08-01", idioma="pt", coletado_em=_agora(),
    )
    repo.vincular_documento_evento(conn, doc_id, evento_id)
    repo.adicionar_evento_local(conn, evento_id, pais="BR")
    conn.commit()
    conn.close()

    respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=_resposta_tool_call(
            "CodificacaoCamadaBComCodebook",
            {
                "estado": "avaliado",
                "justificativa_estado": "o texto descreve o uso do recurso",
                "recursos": [{
                    "recurso": "estrutural", "modo": "mobiliza",
                    "subdimensao": "workplace_bargaining", "justificativa": "greve geral",
                    "span_evidencia": {"inicio": 0, "fim": 10, "texto": "Trabalhad"},
                }],
                "confianca": 0.88,
            },
        )
    )

    _process_pra_b(None)

    conn = connect(db_path)
    codificacoes = repo.codificacoes_de_evento(conn, evento_id, camada="B")
    assert len(codificacoes) == 1
    assert codificacoes[0].valor == "estrutural"
    assert codificacoes[0].modo == "mobiliza"
    assert codificacoes[0].subdimensao == "workplace_bargaining"
    assert codificacoes[0].codificador_id.startswith("pipeline:openrouter/")
    assert codificacoes[0].codificador_tipo == "llm"
    assert codificacoes[0].justificativa_modelo == "greve geral"
    assert len(codificacoes[0].spans) == 1
    assert repo.eventos_pendentes_camada_b(conn) == []
    conn.close()


def test_process_pra_c_persiste_estados_e_evidencia_por_capacidade(
    respx_mock: object, db_path: Path
) -> None:
    conn = connect(db_path)
    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('t', 'http://x', 'T', 'pt', 1, 24)"
    )
    fonte_id = conn.execute("SELECT id FROM fonte").fetchone()["id"]
    eventos = []
    documentos = []
    for i, pais in enumerate(("BR", "DE")):
        ev = repo.inserir_evento(
            conn, tipo_repertorio="greve_total", data_inicio="2026-08-01", data_fim="2026-08-01",
            escala=None, criado_em=_agora(), criado_por="teste",
        )
        conn.execute("UPDATE evento SET status_verificacao = 'ratificado' WHERE id = ?", (ev,))
        doc_id = repo.inserir_documento(
            conn, fonte_id=fonte_id, url_canonica=f"http://x/{i}", content_hash=f"h{i}",
            titulo="t", texto=f"Greve em {pais}.", data_pub="2026-08-01", idioma="pt",
            coletado_em=_agora(),
        )
        repo.vincular_documento_evento(conn, doc_id, ev)
        repo.adicionar_evento_local(conn, ev, pais=pais)
        eventos.append(ev)
        documentos.append(doc_id)

    campanha_id = repo.inserir_campanha(
        conn, nome="Empresa X — campanha", corpo_coordenador_id=None,
        evidencia_coordenacao="2 eventos, mesmo ator em ambos — coordenação real.",
    )
    for ev in eventos:
        repo.vincular_campanha_evento(conn, campanha_id, ev)
    conn.commit()
    conn.close()

    from synditracker.coding.codebook import load_codebook

    codebook = load_codebook(get_settings().codebook_path)
    respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=_resposta_tool_call(
            "CodificacaoCamadaCComCodebook",
            {
                "capacidades": [
                    {
                        "capacidade": c,
                        "estado": "presente" if c == "articulacao" else "nao_avaliavel",
                        "justificativa": "x",
                        "spans_evidencia": (
                            [{"documento_id": documentos[0], "texto": "Greve em BR."}]
                            if c == "articulacao" else []
                        ),
                    }
                    for c in codebook.valores_camada_c()
                ],
                "confianca": 0.75,
            },
        )
    )

    _process_pra_c(None)

    conn = connect(db_path)
    codificacoes = repo.codificacoes_de_campanha(conn, campanha_id, camada="C")
    assert len(codificacoes) == len(codebook.valores_camada_c())
    presentes = [c for c in codificacoes if c.estado == "presente"]
    assert [c.valor for c in presentes] == ["articulacao"]
    assert presentes[0].codificador_tipo == "llm"
    assert presentes[0].spans[0].documento_id == documentos[0]
    assert repo.campanhas_pendentes_camada_c(conn) == []
    conn.close()


def test_process_pra_b_sem_chave_nao_toca_rede(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SYNDITRACKER_DB_PATH", str(tmp_path / "sem_chave.db"))
    monkeypatch.delenv("SYNDITRACKER_OPENROUTER_API_KEY", raising=False)
    # Alias sem prefixo (settings.py) — precisa cair também, senão uma máquina de dev
    # com OPENROUTER_API_KEY setada globalmente vaza pra este teste de isolamento.
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    conn = connect(tmp_path / "sem_chave.db")
    apply_migrations(conn)
    conn.close()

    import typer

    with pytest.raises(typer.Exit):
        _process_pra_b(None)
