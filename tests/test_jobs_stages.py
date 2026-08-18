"""jobs/stages.py — extraído de cli.py para o motor de trabalhos da UI web (plano de
UI sem terminal, fase 3). O que este arquivo testa que test_tier0.py/test_llm_client.py
não cobrem: o callback de progresso é chamado do jeito certo, o cancelamento para o
laço no meio, e o teto de orçamento mensal para uma chamada de LLM antes dela sair.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from synditracker.db import repo
from synditracker.jobs import stages
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    # openrouter_api_key=None explícito — sem isso, uma máquina de dev com
    # OPENROUTER_API_KEY setada globalmente vazaria pro teste "sem chave".
    return Settings(
        config_dir=base.config_dir, db_path=tmp_path / "test.db", openrouter_api_key=None
    )


def _inserir_fonte(conn: sqlite3.Connection, slug: str = "fonte-teste") -> int:
    cursor = conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES (?, 'https://exemplo.org', 'Exemplo', 'pt', 1, 6)",
        (slug,),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _inserir_documento_tier0(
    conn: sqlite3.Connection, fonte_id: int, *, url: str, texto: str
) -> int:
    return repo.inserir_documento(
        conn, fonte_id=fonte_id, url_canonica=url, content_hash=url, titulo="título",
        texto=texto, data_pub=None, idioma="pt", coletado_em=_agora(),
    )


class TestRodarTier0:
    def test_progresso_chamado_uma_vez_por_documento_em_ordem(
        self, migrated_conn: sqlite3.Connection, settings: Settings
    ) -> None:
        fonte_id = _inserir_fonte(migrated_conn)
        for i in range(3):
            _inserir_documento_tier0(
                migrated_conn, fonte_id, url=f"https://exemplo.org/{i}",
                texto="Trabalhadores da Amazon entraram em greve por salários.",
            )

        chamadas: list[tuple[int, int]] = []

        def _progress(atual: int, total: int, detalhe: str) -> None:
            chamadas.append((atual, total))

        resultado = stages.rodar_tier0(migrated_conn, settings, progress=_progress)

        assert resultado.total == 3
        assert resultado.parada is None
        assert chamadas == [(1, 3), (2, 3), (3, 3)]

    def test_cancelamento_para_o_laco_no_meio(
        self, migrated_conn: sqlite3.Connection, settings: Settings
    ) -> None:
        fonte_id = _inserir_fonte(migrated_conn)
        for i in range(5):
            _inserir_documento_tier0(
                migrated_conn, fonte_id, url=f"https://exemplo.org/{i}", texto="texto qualquer"
            )

        cancelar = threading.Event()
        processados = 0

        def _progress(atual: int, total: int, detalhe: str) -> None:
            nonlocal processados
            processados = atual
            if atual == 2:
                cancelar.set()

        resultado = stages.rodar_tier0(migrated_conn, settings, progress=_progress, cancel=cancelar)

        assert resultado.parada == "cancelado"
        assert processados == 2
        # o run fica registrado com status 'cancelado', não silenciosamente perdido
        run = migrated_conn.execute(
            "SELECT status FROM run ORDER BY id DESC LIMIT 1"
        ).fetchone()
        assert run["status"] == "cancelado"

    def test_sem_cancelamento_a_cli_nunca_para_no_meio(
        self, migrated_conn: sqlite3.Connection, settings: Settings
    ) -> None:
        """`SEM_CANCELAMENTO` é o Event default — nunca setado — então o comportamento
        de quem chama do terminal (sem passar `cancel`) é idêntico a antes da extração."""
        fonte_id = _inserir_fonte(migrated_conn)
        _inserir_documento_tier0(migrated_conn, fonte_id, url="https://exemplo.org/1", texto="x")

        resultado = stages.rodar_tier0(migrated_conn, settings)
        assert resultado.parada is None
        assert resultado.total == 1


def _resposta_triagem(*, prompt_tokens: int, completion_tokens: int) -> httpx.Response:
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
                        "function": {
                            "name": "TriagemResultado",
                            "arguments": json.dumps({
                                "e_acao_sindical": True, "confianca": 0.9, "justificativa": "greve",
                            }),
                        },
                    }],
                },
            }],
            "usage": {
                "prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
                "prompt_tokens_details": {"cached_tokens": 0},
            },
        },
    )


class TestRodarTier1:
    def test_sem_chave_levanta_estagio_error_com_codigo_chave_ausente(
        self, migrated_conn: sqlite3.Connection, settings: Settings
    ) -> None:
        assert settings.openrouter_api_key is None
        with pytest.raises(stages.EstagioError) as exc_info:
            stages.rodar_tier1(migrated_conn, settings)
        assert exc_info.value.codigo == "chave_ausente"

    def test_orcamento_zero_para_antes_de_qualquer_chamada(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        fonte_id = _inserir_fonte(migrated_conn)
        doc_id = _inserir_documento_tier0(
            migrated_conn, fonte_id, url="https://exemplo.org/1", texto="Amazon greve"
        )
        migrated_conn.execute(
            "UPDATE documento SET tier0_passou = 1 WHERE id = ?", (doc_id,)
        )
        # nenhuma rota mockada — se o código tentasse chamar o serviço, respx reclamaria
        # de rota não mockada, provando que o teto barrou a chamada antes de sair.
        resultado = stages.rodar_tier1(migrated_conn, settings, orcamento_mensal_usd=0.0)

        assert resultado.parada == "orcamento"
        assert resultado.sucesso == 0
        assert resultado.total == 1

    def test_orcamento_none_desliga_o_teto_e_processa_normalmente(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        fonte_id = _inserir_fonte(migrated_conn)
        doc_id = _inserir_documento_tier0(
            migrated_conn, fonte_id, url="https://exemplo.org/1", texto="Amazon greve"
        )
        migrated_conn.execute("UPDATE documento SET tier0_passou = 1 WHERE id = ?", (doc_id,))

        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta_triagem(prompt_tokens=100, completion_tokens=20)
        )

        resultado = stages.rodar_tier1(migrated_conn, settings, orcamento_mensal_usd=None)

        assert resultado.parada is None
        assert resultado.sucesso == 1
        assert resultado.custo_usd > 0
