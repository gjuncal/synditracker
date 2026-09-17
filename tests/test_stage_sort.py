"""`process --stage sort` — onda 3.2 do MELHORIAS_DESCOBERTA.md.

É o estágio que faltava para a descoberta ir a algum lugar. Antes dele, `sweep` gravava
documento com `varredura_id` e `tier0_passou IS NULL`, e **nenhum estágio lia** — ficavam
parados de propósito (o Tier 0 é a peneira Amazon-only e os reprovaria em silêncio), mas
parados.

O portão que travava esta onda dizia: "o Sorter classificou 65% de tudo como `outro`, e
`rotear` dá a `outro` precedência máxima — ligar isso mandaria dois terços da descoberta
para a fila humana". Medido em 2026-08-27 contra os 30 documentos do gold, que são ação
sindical inequívoca: **`outro` = 0 de 26**, com acerto de categoria de 88,5% (acima do
próprio Tier 2). O 65% era propriedade da amostra de varredura CRUA, onde boa parte dos
documentos legitimamente não é ação sindical — e o defeito real era `rotear` ignorar
`e_acao_sindical`, tratando ruído e novidade genuína como a mesma coisa.

O que estes testes prendem:

- documento que NÃO é ação sindical não vira evento e não chega a fila nenhuma;
- documento de ROTINA nunca entra nesta fila (e vice-versa) — as duas filas particionam
  sem sobreposição e sem buraco;
- o canário de `outro` existe e mede sobre a base certa.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from synditracker.coding.codebook import load_codebook
from synditracker.db import repo
from synditracker.jobs import stages
from synditracker.llm.router import load_tiers, resolver_tier
from synditracker.settings import Settings, get_settings
from synditracker.sort.classifier import versao_prompt
from synditracker.sort.router import rotear


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "test.db",
        env_path=tmp_path / ".env", openrouter_api_key=None, mediacloud_api_key=None,
    )


def _fonte(conn: sqlite3.Connection) -> int:
    cur = conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('f', 'https://e.org', 'E', 'pt', 1, 6)"
    )
    assert cur.lastrowid is not None
    return cur.lastrowid


def _varredura(conn: sqlite3.Connection) -> int:
    return repo.iniciar_varredura(
        conn, run_id=None, iniciada_em=_agora(), orcamento_fetches=10,
        orcamento_llm=0, orcamento_revisao=0,
    )


def _documento(
    conn: sqlite3.Connection, fonte_id: int, n: int, *, varredura_id: int | None
) -> int:
    return repo.inserir_documento(
        conn, fonte_id=fonte_id, url_canonica=f"https://e.org/{n}", content_hash=f"h{n}",
        titulo=f"doc {n}", texto="Trabalhadores entraram em greve na fábrica.",
        data_pub=None, idioma="pt", coletado_em=_agora(), varredura_id=varredura_id,
    )


def _salvar_calibracao_aprovada(
    conn: sqlite3.Connection, settings: Settings
) -> None:
    tier4 = resolver_tier(load_tiers(settings.tiers_path), 4)
    codebook = load_codebook(settings.codebook_path)
    prompt = versao_prompt(
        codebook=codebook, prompts_dir=settings.prompts_dir, prompt_nome=tier4.prompt
    )
    repo.salvar_calibracao_versionada(
        conn, alvo=stages.ALVO_CALIBRACAO_REPERTORIO, dataset_versao="teste",
        modelo_versao=f"{tier4.provider}/{tier4.model}", prompt_versao=prompt,
        schema_versao=stages.SCHEMA_CALIBRACAO_REPERTORIO,
        codebook_versao=codebook.versao, xs=[0.0, 1.0], ys=[0.0, 0.4],
        n_treino=200, n_validacao=50, brier_bruto=0.2, brier_calibrado=0.1,
        ece_bruto=0.2, ece_calibrado=0.1, aprovada=True,
        criada_em="2026-08-27T00:00:00Z",
    )


def _resposta(
    *, e_acao: bool = True, repertorio: str = "greve_total", descricao: str | None = None
) -> httpx.Response:
    argumentos: dict[str, object] = {
        "e_acao_sindical": e_acao,
        "confianca": 0.9,
        "repertorio": repertorio,
        "repertorio_confianca": 0.8,
        "alvo": {"tipo": "empresa", "nome": "Fábrica X"},
        "atores": [{"nome": "Sindicato dos Metalúrgicos", "nivel": "local"}],
        "paises": ["BR"],
        "spans_evidencia": [{"texto": "entraram em greve"}],
    }
    if descricao is not None:
        argumentos["descricao_do_tipo"] = descricao
    return httpx.Response(
        200,
        json={
            "id": "x", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{
                "index": 0, "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant", "content": None,
                    "tool_calls": [{
                        "id": "c1", "type": "function",
                        "function": {
                            "name": "AcaoClassificada",
                            "arguments": json.dumps(argumentos),
                        },
                    }],
                },
            }],
            "usage": {
                "prompt_tokens": 100, "completion_tokens": 30, "total_tokens": 130,
                "prompt_tokens_details": {"cached_tokens": 0},
            },
        },
    )


class TestFilaDoSorter:
    def test_so_pega_documento_de_varredura(self, migrated_conn: sqlite3.Connection) -> None:
        """As duas filas particionam: rotina vai para o Tier 0 (peneira Amazon),
        varredura vem para o Sorter (taxonomia global). Sem essa partição, um dos dois
        lados processa o documento com o filtro errado — foi o defeito (c) da onda 1."""
        fonte_id = _fonte(migrated_conn)
        varredura_id = _varredura(migrated_conn)
        rotina = _documento(migrated_conn, fonte_id, 1, varredura_id=None)
        descoberta = _documento(migrated_conn, fonte_id, 2, varredura_id=varredura_id)

        ids_sort = [d.id for d in repo.documentos_pendentes_sort(migrated_conn)]
        ids_tier0 = [d.id for d in repo.documentos_pendentes_tier0(migrated_conn)]

        assert ids_sort == [descoberta]
        assert ids_tier0 == [rotina]
        assert not set(ids_sort) & set(ids_tier0)

    def test_documento_ja_classificado_sai_da_fila(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        fonte_id = _fonte(migrated_conn)
        doc_id = _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        repo.marcar_sort(migrated_conn, doc_id, e_acao_sindical=True, confianca=0.9)
        assert repo.documentos_pendentes_sort(migrated_conn) == []


class TestRodarSort:
    def test_acao_sindical_vira_evento_com_rota_gravada(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """`rota`, `confianca_crua` e `confianca_calibrada` existem em `evento` desde o
        M2.7 e, até esta onda, **nenhum código jamais escreveu nelas**."""
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        r = stages.rodar_sort(migrated_conn, settings)

        assert (r.total, r.acao_sindical, r.descartados, r.falha) == (1, 1, 0, 0)
        evento = migrated_conn.execute(
            "SELECT tipo_repertorio, rota, confianca_crua, confianca_calibrada FROM evento"
        ).fetchone()
        assert evento["tipo_repertorio"] == "greve_total"
        assert evento["rota"] in {"humano", "proposto", "novidade", "incerto"}
        assert evento["confianca_crua"] == 0.8

    def test_falha_na_persistencia_reverte_documento_evento_e_auditoria(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        documento_id = _documento(
            migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn)
        )
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        def _falhar(*args: object, **kwargs: object) -> int:
            raise sqlite3.OperationalError("falha injetada depois do evento")

        monkeypatch.setattr(repo, "inserir_codificacao", _falhar)

        with pytest.raises(sqlite3.OperationalError, match="falha injetada"):
            stages.rodar_sort(migrated_conn, settings)

        documento = migrated_conn.execute(
            """SELECT tier0_passou, tier1_relevante, evento_id,
                      sort_reivindicado_por_run_id
               FROM documento WHERE id = ?""",
            (documento_id,),
        ).fetchone()
        assert tuple(documento) == (None, None, None, None)
        assert migrated_conn.execute("SELECT COUNT(*) FROM evento").fetchone()[0] == 0
        assert migrated_conn.execute("SELECT COUNT(*) FROM llm_call").fetchone()[0] == 0


    def test_reivindicacao_do_sorter_impede_duas_runs_na_mesma_unidade(
        self, migrated_conn: sqlite3.Connection,
    ) -> None:
        fonte_id = _fonte(migrated_conn)
        documento_id = _documento(
            migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn)
        )
        agora = datetime.now(UTC).isoformat()
        run_1 = repo.iniciar_run(migrated_conn, "sort concorrente 1", agora)
        run_2 = repo.iniciar_run(migrated_conn, "sort concorrente 2", agora)

        assert repo.reivindicar_documento_sort(
            migrated_conn, documento_id, run_id=run_1, agora=agora, ttl_segundos=3600
        )
        assert not repo.reivindicar_documento_sort(
            migrated_conn, documento_id, run_id=run_2, agora=agora, ttl_segundos=3600
        )
        assert not repo.marcar_sort_reivindicado(
            migrated_conn, documento_id, run_id=run_2,
            e_acao_sindical=True, confianca=0.8,
        )
        assert repo.marcar_sort_reivindicado(
            migrated_conn, documento_id, run_id=run_1,
            e_acao_sindical=True, confianca=0.8,
        )

    def test_nao_e_acao_sindical_nao_vira_evento_nem_fila(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """O coração da correção do portão. Antes, `rotear` só olhava `repertorio` — um
        documento que não é ação sindical mas veio como `outro` ia para a fila humana,
        que é o recurso escasso do projeto."""
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta(e_acao=False, repertorio="outro", descricao="jogo de futebol")
        )

        r = stages.rodar_sort(migrated_conn, settings)

        assert (r.acao_sindical, r.descartados) == (0, 1)
        assert r.por_rota == {"descartado": 1}
        assert migrated_conn.execute("SELECT COUNT(*) FROM evento").fetchone()[0] == 0
        # E o documento fica marcado, não volta para a fila na próxima execução.
        assert repo.documentos_pendentes_sort(migrated_conn) == []

    def test_grava_codificacao_camada_a_com_span(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        stages.rodar_sort(migrated_conn, settings)

        cod = migrated_conn.execute(
            "SELECT camada, valor FROM codificacao WHERE camada = 'A'"
        ).fetchone()
        assert (cod["camada"], cod["valor"]) == ("A", "greve_total")
        spans = migrated_conn.execute("SELECT citacao FROM codificacao_span").fetchall()
        assert [s["citacao"] for s in spans] == ["entraram em greve"]

    def test_sem_chave_levanta_com_codigo(
        self, migrated_conn: sqlite3.Connection, settings: Settings
    ) -> None:
        with pytest.raises(stages.EstagioError) as exc:
            stages.rodar_sort(migrated_conn, settings)
        assert exc.value.codigo == "chave_ausente"

    def test_orcamento_zero_para_antes_de_qualquer_chamada(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        # nenhuma rota mockada: se saísse chamada, respx reclamaria
        r = stages.rodar_sort(migrated_conn, settings, orcamento_mensal_usd=0.0)
        assert r.parada == "orcamento"
        assert r.acao_sindical == 0


class TestCanario:
    def test_taxa_outro_mede_sobre_acao_sindical_e_nao_sobre_o_total(self) -> None:
        """Denominador é o que É ação sindical. Usar o total diluiria o sinal justamente
        quando a varredura trouxesse muito ruído — que é quando o canário precisa
        gritar."""
        r = stages.ResultadoSort(
            total=10, acao_sindical=4, descartados=6, falha=0, custo_usd=0.0,
            por_rota={"novidade": 2, "proposto": 2, "descartado": 6},
        )
        assert r.taxa_outro == 0.5  # 2 de 4, não 2 de 10

    def test_sem_acao_sindical_nenhuma_a_taxa_e_none(self) -> None:
        """Zero por cento afirmaria que o Sorter reconheceu tudo; `None` diz que não
        houve o que medir."""
        r = stages.ResultadoSort(
            total=5, acao_sindical=0, descartados=5, falha=0, custo_usd=0.0,
            por_rota={"descartado": 5},
        )
        assert r.taxa_outro is None

    def test_nao_dispara_com_amostra_pequena_por_mais_alta_que_a_taxa_esteja(self) -> None:
        """Medido na primeira varredura disparada pela UI: 1 documento era ação sindical
        e caiu em `outro` — "100%", alarme assustador sobre uma amostra de UM. Canário
        que grita com n=1 é canário que o usuário aprende a ignorar, e aí não serve
        quando a taxa subir de verdade."""
        r = stages.ResultadoSort(
            total=5, acao_sindical=1, descartados=4, falha=0, custo_usd=0.0,
            por_rota={"novidade": 1, "descartado": 4},
        )
        assert r.taxa_outro == 1.0  # a taxa continua sendo calculada e exibida
        assert r.canario_disparou is False  # o ALARME é que não dispara

    def test_dispara_quando_a_amostra_basta(self) -> None:
        r = stages.ResultadoSort(
            total=10, acao_sindical=8, descartados=2, falha=0, custo_usd=0.0,
            por_rota={"novidade": 4, "proposto": 4, "descartado": 2},
        )
        assert r.taxa_outro == 0.5
        assert r.canario_disparou is True

    def test_amostra_grande_com_taxa_baixa_nao_dispara(self) -> None:
        r = stages.ResultadoSort(
            total=20, acao_sindical=20, descartados=0, falha=0, custo_usd=0.0,
            por_rota={"novidade": 1, "proposto": 19},
        )
        assert r.canario_disparou is False

    def test_limiar_fica_entre_o_medido_e_o_do_portao(self) -> None:
        """0,25 não é número mágico: acima da taxa medida contra o gold (0/26 = 0%,
        4/30 = 13% contando as chamadas que falharam) e bem abaixo dos 65% que travaram
        a onda."""
        assert 0.13 < stages.LIMIAR_CANARIO_OUTRO < 0.65


class TestRoteador:
    def test_nao_e_acao_sindical_curto_circuita_tudo(self) -> None:
        rota = rotear(
            e_acao_sindical=False, repertorio="outro", confianca_calibrada=0.95,
            e_vertical_foco=True, entidade_nova=True, orcamento_revisao_restante=100,
        )
        assert rota.destino == "descartado"

    def test_outro_com_acao_sindical_continua_indo_para_novidade(self) -> None:
        """A correção não pode apagar a novidade genuína — é onde mora o valor analítico
        do escopo global (PRECOLETA.md §6.4)."""
        rota = rotear(
            e_acao_sindical=True, repertorio="outro", confianca_calibrada=0.9,
            e_vertical_foco=False, entidade_nova=False, orcamento_revisao_restante=10,
        )
        assert rota.destino == "novidade"


class TestAlvoPolimorfico:
    """Metade da ação sindical do mundo não tem empresa nomeada — greve setorial, queixa
    contra um Estado. Guardar só `empresa` desfaria na prática a decisão travada nº 7
    alterada ("descoberta é global"). `evento.alvo_id` existe desde o M2.7 e, até esta
    onda, ninguém escrevia nele."""

    def _rodar_com_alvo(
        self, conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch, alvo: dict[str, object],
    ) -> sqlite3.Row:
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(conn)
        _documento(conn, fonte_id, 1, varredura_id=_varredura(conn))
        resposta = _resposta()
        corpo = resposta.json()
        funcao = corpo["choices"][0]["message"]["tool_calls"][0]["function"]
        argumentos = json.loads(funcao["arguments"])
        argumentos["alvo"] = alvo
        funcao["arguments"] = json.dumps(argumentos)
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=httpx.Response(200, json=corpo)
        )
        stages.rodar_sort(conn, settings)
        row = conn.execute(
            "SELECT a.tipo, a.setor, a.pais FROM evento e JOIN alvo a ON a.id = e.alvo_id"
        ).fetchone()
        assert row is not None, "evento.alvo_id ficou NULL"
        return row

    def test_setor_vira_alvo_de_setor(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        row = self._rodar_com_alvo(
            migrated_conn, settings, respx_mock, monkeypatch,
            {"tipo": "setor", "nome": "transporte rodoviário"},
        )
        assert (row["tipo"], row["setor"]) == ("setor", "transporte rodoviário")

    def test_estado_vira_alvo_de_estado(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        row = self._rodar_com_alvo(
            migrated_conn, settings, respx_mock, monkeypatch,
            {"tipo": "estado", "pais": "BR"},
        )
        assert (row["tipo"], row["pais"]) == ("estado", "BR")

    def test_tipo_declarado_sem_o_campo_obrigatorio_cai_em_nenhum(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """O `CHECK` da tabela recusa `tipo='setor'` sem `setor`, e `resolver_alvo`
        estoura antes num assert. LLM que declara o tipo e esquece o campo é falha de
        extração comum — derrubar o estágio por isso trocaria um dado faltante por
        nenhum dado."""
        row = self._rodar_com_alvo(
            migrated_conn, settings, respx_mock, monkeypatch, {"tipo": "setor"}
        )
        assert row["tipo"] == "nenhum"


class TestInstrumentoECalibracao:
    """Passos 0 e 2 do laço de aprendizado, vistos de dentro do estágio que os consome."""

    def test_llm_call_registra_o_hash_do_instrumento_e_nao_o_nome_do_arquivo(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Antes, `prompt_versao` era `"sorter.jinja"` — constante enquanto o prompt
        mudava por baixo (as categorias do codebook entram no prefixo). O `eval` então
        comparava números produzidos por réguas diferentes sem nada apontar a troca."""
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        stages.rodar_sort(migrated_conn, settings)

        gravada = migrated_conn.execute("SELECT prompt_versao FROM llm_call").fetchone()[0]
        assert gravada != "sorter.jinja"
        assert gravada.startswith("sorter.jinja@")
        codebook = load_codebook(settings.codebook_path)
        assert gravada == versao_prompt(
            codebook=codebook, prompts_dir=settings.prompts_dir, prompt_nome="sorter.jinja"
        )

    def test_sem_calibracao_treinada_mantem_o_teto_conservador(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Qualquer banco que nunca rodou `synditracker calibrar` se comporta exatamente
        como antes deste passo."""
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        stages.rodar_sort(migrated_conn, settings)

        evento = migrated_conn.execute(
            "SELECT confianca_crua, confianca_calibrada FROM evento"
        ).fetchone()
        # 0,8 está abaixo do teto de 0,85, então passa intacta — é o comportamento antigo.
        assert evento["confianca_crua"] == 0.8
        assert evento["confianca_calibrada"] == pytest.approx(0.8)

    def test_calibracao_treinada_muda_a_confianca_e_a_rota(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """O ponto do passo 2: a ratificação humana passa a mexer no ROTEAMENTO, que é
        o que gasta o recurso escasso do projeto (decisão travada nº 8).

        A isotônica abaixo diz "quando o modelo se diz 80% confiante, ele acerta 32% das
        vezes" — evidência que só existe porque alguém ratificou. Com ela, o evento cai
        abaixo do limiar baixo e vai para revisão em vez de `proposto`."""
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        _salvar_calibracao_aprovada(migrated_conn, settings)
        fonte_id = _fonte(migrated_conn)
        _documento(migrated_conn, fonte_id, 1, varredura_id=_varredura(migrated_conn))
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        stages.rodar_sort(migrated_conn, settings)

        evento = migrated_conn.execute(
            "SELECT confianca_crua, confianca_calibrada, rota FROM evento"
        ).fetchone()
        assert evento["confianca_crua"] == 0.8
        assert evento["confianca_calibrada"] == pytest.approx(0.32)
        assert evento["rota"] == "humano"

    def test_calibracao_carregada_uma_vez_vale_para_o_lote_inteiro(
        self, migrated_conn: sqlite3.Connection, settings: Settings, respx_mock: object,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Uma calibração que mudasse no meio da execução tornaria as rotas da primeira
        metade incomparáveis com as da segunda, sem nada no banco registrando a troca."""
        monkeypatch.setattr(settings, "openrouter_api_key", "k")
        _salvar_calibracao_aprovada(migrated_conn, settings)
        fonte_id = _fonte(migrated_conn)
        varredura_id = _varredura(migrated_conn)
        for n in (1, 2, 3):
            _documento(migrated_conn, fonte_id, n, varredura_id=varredura_id)
        respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=_resposta()
        )

        stages.rodar_sort(migrated_conn, settings)

        calibradas = [
            row["confianca_calibrada"]
            for row in migrated_conn.execute("SELECT confianca_calibrada FROM evento")
        ]
        assert calibradas == [pytest.approx(0.32)] * 3
