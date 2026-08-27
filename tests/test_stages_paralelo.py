"""Paralelismo nos estágios de LLM — item 3.4 do MELHORIAS_DESCOBERTA.md.

O que estes testes protegem é a *fronteira* do paralelismo, não a velocidade:

- só a chamada de LLM roda concorrente; banco, embeddings e resolução de entidade
  continuam serializados **na ordem original**. Isso não é preferência de estilo — o
  pós-processamento do Tier 2 é dependente de ordem: cada evento novo entra no
  `NumpyVectorStore` e muda o que o `propor_vinculo` do documento seguinte enxerga.
  Persistir fora de ordem mudaria silenciosamente o resultado da clusterização, e
  nenhum teste de contagem pegaria isso;
- cancelamento e teto de orçamento passam a ser checados por LOTE, então o teto pode
  ser ultrapassado por no máximo um lote — nunca por mais que isso;
- exceção que não é falha de item (`LLMError`/`PromptError`) precisa continuar subindo.
  `chamar_em_paralelo` captura `Exception` para não perder o lote inteiro por causa de
  um documento, e sem o re-raise no chamador isso viraria um engolidor de bugs.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pydantic
import pytest

from synditracker.db import repo
from synditracker.jobs import stages
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
        config_dir=base.config_dir, db_path=tmp_path / "test.db", openrouter_api_key=None
    )


class TestLotes:
    def test_fatia_em_blocos_do_tamanho_pedido(self) -> None:
        assert [list(x) for x in stages.lotes([1, 2, 3, 4, 5], 2)] == [[1, 2], [3, 4], [5]]

    def test_tamanho_maior_que_a_lista_devolve_um_lote_so(self) -> None:
        assert [list(x) for x in stages.lotes([1, 2], 10)] == [[1, 2]]

    def test_lista_vazia_nao_rende_nada(self) -> None:
        assert list(stages.lotes([], 3)) == []

    @pytest.mark.parametrize("tamanho", [0, -1])
    def test_tamanho_invalido_vira_um_por_lote_em_vez_de_travar(self, tamanho: int) -> None:
        """`range(0, n, 0)` levanta ValueError e passo negativo não renderia nada.
        Degradar para serial é o comportamento seguro."""
        assert [list(x) for x in stages.lotes([1, 2, 3], tamanho)] == [[1], [2], [3]]

    def test_a_uniao_dos_lotes_e_a_lista_original_na_ordem(self) -> None:
        itens = list(range(37))
        recomposto = [x for lote in stages.lotes(itens, 5) for x in lote]
        assert recomposto == itens


class TestChamarEmParalelo:
    def test_preserva_a_ordem_original_mesmo_com_tempos_invertidos(self) -> None:
        """O primeiro item é o MAIS LENTO de propósito: se a função devolvesse por ordem
        de conclusão (`as_completed`), este teste falharia."""

        def _lento(n: int) -> int:
            time.sleep(0.05 if n == 0 else 0.0)
            return n * 10

        r = stages.chamar_em_paralelo(list(range(6)), _lento, grau=6)
        assert [valor for valor, _ in r] == [0, 10, 20, 30, 40, 50]

    def test_erro_de_um_item_nao_derruba_os_outros(self) -> None:
        def _talvez(n: int) -> int:
            if n == 1:
                raise ValueError("estourou")
            return n

        r = stages.chamar_em_paralelo([0, 1, 2], _talvez, grau=3)
        assert [valor for valor, _ in r] == [0, None, 2]
        assert isinstance(r[1][1], ValueError)
        assert r[0][1] is None
        assert r[2][1] is None

    def test_grau_um_roda_no_thread_do_chamador_sem_pool(self) -> None:
        """Concorrência desligada tem que ser bit-a-bit o caminho antigo — inclusive sem
        pagar o custo de criar um pool."""
        atual = threading.get_ident()
        r = stages.chamar_em_paralelo([1, 2, 3], lambda _: threading.get_ident(), grau=1)
        assert [valor for valor, _ in r] == [atual, atual, atual]

    def test_item_unico_tambem_evita_o_pool(self) -> None:
        atual = threading.get_ident()
        r = stages.chamar_em_paralelo([1], lambda _: threading.get_ident(), grau=8)
        assert r[0][0] == atual

    def test_grau_maior_que_um_realmente_usa_threads_distintos(self) -> None:
        """Prova de que o paralelismo existe de fato. A barreira força as 4 chamadas a
        estarem vivas ao mesmo tempo: se rodassem em série, `barreira.wait` estouraria o
        timeout e viraria erro capturado em vez de resultado."""
        barreira = threading.Barrier(4, timeout=5.0)

        def _espera_todos(_: int) -> int:
            barreira.wait()
            return threading.get_ident()

        r = stages.chamar_em_paralelo([1, 2, 3, 4], _espera_todos, grau=4)
        assert all(erro is None for _, erro in r), [str(e) for _, e in r if e]
        assert len({valor for valor, _ in r}) == 4


def _inserir_fonte(conn: sqlite3.Connection, slug: str = "fonte-teste") -> int:
    cursor = conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES (?, 'https://exemplo.org', 'Exemplo', 'pt', 1, 6)",
        (slug,),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def _documentos_para_tier1(conn: sqlite3.Connection, quantos: int) -> list[int]:
    fonte_id = _inserir_fonte(conn)
    ids: list[int] = []
    for n in range(quantos):
        doc_id = repo.inserir_documento(
            conn, fonte_id=fonte_id, url_canonica=f"https://exemplo.org/{n}",
            content_hash=f"h{n}", titulo=f"doc {n}", texto="Amazon greve", data_pub=None,
            idioma="pt", coletado_em=_agora(),
        )
        conn.execute("UPDATE documento SET tier0_passou = 1 WHERE id = ?", (doc_id,))
        ids.append(doc_id)
    return ids


def _resposta_triagem(*, prompt_tokens: int = 100, completion_tokens: int = 20) -> httpx.Response:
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
                                "e_acao_sindical": True, "confianca": 0.9,
                                "justificativa": "greve",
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


class TestTier1EmParalelo:
    def test_persiste_todos_os_documentos_do_lote(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        monkeypatch.setattr(settings, "concorrencia_llm", 4)
        ids = _documentos_para_tier1(migrated_conn, 7)
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta_triagem()
        )

        resultado = stages.rodar_tier1(migrated_conn, settings)

        assert (resultado.total, resultado.sucesso, resultado.falha) == (7, 7, 0)
        marcados = migrated_conn.execute(
            "SELECT COUNT(*) FROM documento WHERE tier1_relevante IS NOT NULL"
        ).fetchone()[0]
        assert marcados == len(ids)

    def test_progresso_avanca_uma_vez_por_documento_sem_pular_nem_repetir(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """O contador `i` deixou de ser o do `enumerate` e passou a ser incrementado à
        mão dentro do lote — é exatamente o tipo de coisa que sai errada em silêncio e
        deixa a barra de progresso da UI travada ou estourando o total."""
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        monkeypatch.setattr(settings, "concorrencia_llm", 3)
        _documentos_para_tier1(migrated_conn, 7)
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta_triagem()
        )

        por_documento: list[int] = []

        def _progress(atual: int, total: int, detalhe: str) -> None:
            assert total == 7
            assert 0 <= atual <= total
            if detalhe.startswith("doc "):
                por_documento.append(atual)

        stages.rodar_tier1(migrated_conn, settings, progress=_progress)

        assert por_documento == [1, 2, 3, 4, 5, 6, 7]

    def test_teto_de_orcamento_estoura_por_no_maximo_um_lote(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Com checagem por lote, o teto para no lote SEGUINTE àquele que o alcançou.
        9 documentos, lote de 3, custo que já estoura o teto no lote 1 => no máximo 3
        chamadas, nunca as 9. O paralelismo não pode virar cheque em branco."""
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        monkeypatch.setattr(settings, "concorrencia_llm", 3)
        _documentos_para_tier1(migrated_conn, 9)
        rota = respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta_triagem(prompt_tokens=1_000_000, completion_tokens=1_000_000)
        )

        resultado = stages.rodar_tier1(migrated_conn, settings, orcamento_mensal_usd=0.01)

        assert resultado.parada == "orcamento"
        assert rota.call_count == 3
        assert resultado.sucesso == 3

    def test_cancelamento_para_no_fim_do_lote_corrente(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        monkeypatch.setattr(settings, "concorrencia_llm", 2)
        _documentos_para_tier1(migrated_conn, 8)
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta_triagem()
        )
        cancelar = threading.Event()

        def _progress(atual: int, total: int, detalhe: str) -> None:
            if atual >= 2:
                cancelar.set()

        resultado = stages.rodar_tier1(
            migrated_conn, settings, progress=_progress, cancel=cancelar
        )

        assert resultado.parada == "cancelado"
        # Para no lote 1: o cancelamento é visto na CHECAGEM do lote 2, nunca no
        # meio de um lote já disparado — chamada em voo é dinheiro já gasto.
        assert resultado.sucesso == 2

    def test_falha_de_um_documento_nao_leva_o_lote_junto(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        monkeypatch.setattr(settings, "concorrencia_llm", 4)
        _documentos_para_tier1(migrated_conn, 4)
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            side_effect=[
                _resposta_triagem(),
                httpx.Response(400, json={"error": {"message": "consulta invalida"}}),
                _resposta_triagem(),
                _resposta_triagem(),
            ]
        )

        resultado = stages.rodar_tier1(migrated_conn, settings)

        assert resultado.total == 4
        assert resultado.sucesso + resultado.falha == 4
        assert resultado.falha >= 1

    def test_erro_que_nao_e_falha_de_item_continua_subindo(
        self, migrated_conn: sqlite3.Connection, settings: Settings,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Sem o re-raise, `chamar_em_paralelo` viraria engolidor de bugs: qualquer
        `TypeError`/`AttributeError` dentro do estágio contaria como 'documento falhou'
        e a execução seguiria em silêncio."""
        monkeypatch.setattr(settings, "openrouter_api_key", "chave-de-teste")
        monkeypatch.setattr(settings, "concorrencia_llm", 2)
        _documentos_para_tier1(migrated_conn, 4)

        def _explode(*args: object, **kwargs: object) -> object:
            raise RuntimeError("bug de verdade")

        monkeypatch.setattr(stages, "extract", _explode)

        with pytest.raises(RuntimeError, match="bug de verdade"):
            stages.rodar_tier1(migrated_conn, settings)


class TestConcorrenciaLLM:
    def test_padrao_vem_ligado(self) -> None:
        assert get_settings().concorrencia_llm >= 1

    @pytest.mark.parametrize("valor", [0, -1, 17])
    def test_valores_fora_da_faixa_sao_recusados_na_configuracao(
        self, tmp_path: Path, valor: int
    ) -> None:
        """Recusar na configuração é melhor que degradar em silêncio: grau 0 seria
        serial disfarçado, e grau alto demais vira 429 do provedor."""
        with pytest.raises(pydantic.ValidationError):
            Settings(db_path=tmp_path / "x.db", concorrencia_llm=valor)
