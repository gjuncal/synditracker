"""Botão "Descobrir fontes novas" na tela Início.

Até 2026-08-27 não havia caminho nenhum na UI para a varredura de descoberta: o único
lugar que a mencionava era o painel, dizendo "rode `synditracker sweep`" — mandando o
usuário para o terminal, num app cujo commit fundador se chama "UI web sem terminal".

O motivo de não existir era bom enquanto durou: sem `process --stage sort`, documento de
varredura ficava parado e o botão seria um beco sem saída. A onda 3.2 acabou com isso.

O que estes testes prendem:

- a cadeia de descoberta é **outra** cadeia, não a de rotina com outro nome. Misturar as
  duas seria defeito silencioso: o Tier 0 da rotina usa a peneira Amazon-only e
  reprovaria documento de varredura sem erro visível;
- o orçamento de requisições fica na TELA e é editável — varredura bate em sites de
  terceiros, e valor inválido mantém o anterior em vez de virar zero (zero desligaria a
  varredura em silêncio e pareceria botão quebrado);
- os avisos, inclusive o canário de novidade, sobrevivem ao fim do trabalho. Antes só
  apareciam com o cartão em 'rodando', ou seja, sumiam exatamente quando o usuário iria
  decidir se roda de novo.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.jobs import pipeline
from synditracker.jobs.runner import JobState
from synditracker.review import uiconfig
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "test.db",
        env_path=tmp_path / ".env", openrouter_api_key=None, mediacloud_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.close()
    return TestClient(create_app(settings, codificador_id="humano:teste", codificador_rotulo="T"))


class TestBotaoNaTela:
    def test_inicio_oferece_a_varredura(self, client: TestClient) -> None:
        pagina = client.get("/").text
        assert "Descobrir fontes novas" in pagina
        assert "/trabalho/descobrir" in pagina

    def test_orcamento_aparece_e_e_editavel(self, client: TestClient) -> None:
        """Visível E editável: o número que diz quanto a varredura bate em site de
        terceiro não pode ficar escondido no código."""
        pagina = client.get("/").text
        assert 'name="k_alvos"' in pagina
        assert 'name="orcamento_fetches"' in pagina
        assert "/config/varredura" in pagina
        assert "robots.txt" in pagina  # a tela diz que a coleta é educada

    def test_o_painel_nao_manda_mais_para_o_terminal(self, client: TestClient) -> None:
        """Regressão da lacuna que motivou tudo isto."""
        assert "synditracker sweep" not in client.get("/painel").text


class TestOrcamentoDaVarredura:
    def test_salva_e_reflete_na_tela(self, client: TestClient, settings: Settings) -> None:
        r = client.post(
            "/config/varredura", data={"k_alvos": "12", "orcamento_fetches": "150"},
            follow_redirects=False,
        )
        assert r.status_code == 303
        assert r.headers["location"] == "/"
        config = uiconfig.carregar(settings.ui_config_path)
        assert (config.k_alvos_varredura, config.orcamento_fetches_varredura) == (12, 150)
        # Reflete na tela: os campos vêm preenchidos com o que foi salvo. Asserir o
        # `value` e não a frase — a redação muda, o comportamento não.
        pagina = client.get("/").text
        assert 'id="k-alvos" name="k_alvos" min="1" max="500" value="12"' in pagina
        assert 'id="orc-fetches" name="orcamento_fetches" min="1" max="20000" value="150"' in pagina

    def test_valor_invalido_mantem_o_anterior_em_vez_de_zerar(
        self, client: TestClient, settings: Settings
    ) -> None:
        """Zero desligaria a varredura em silêncio e o usuário acharia que o botão
        quebrou."""
        client.post("/config/varredura", data={"k_alvos": "20", "orcamento_fetches": "200"})
        client.post("/config/varredura", data={"k_alvos": "abc", "orcamento_fetches": ""})
        config = uiconfig.carregar(settings.ui_config_path)
        assert (config.k_alvos_varredura, config.orcamento_fetches_varredura) == (20, 200)

    def test_valores_fora_da_faixa_sao_grampeados(
        self, client: TestClient, settings: Settings
    ) -> None:
        client.post("/config/varredura", data={"k_alvos": "99999", "orcamento_fetches": "0"})
        config = uiconfig.carregar(settings.ui_config_path)
        assert config.k_alvos_varredura == 500
        assert config.orcamento_fetches_varredura == 1

    def test_salvar_orcamento_da_varredura_nao_apaga_as_outras_preferencias(
        self, client: TestClient, settings: Settings
    ) -> None:
        """`_atualizar` usa `dataclasses.replace` justamente para isso — cada rota
        reconstruindo o UIConfig à mão foi como a coleta automática já sumiu uma vez."""
        client.post("/config/orcamento", data={"orcamento_mensal_usd": "7.50"})
        client.post("/config/varredura", data={"k_alvos": "9", "orcamento_fetches": "90"})
        config = uiconfig.carregar(settings.ui_config_path)
        assert config.orcamento_mensal_usd == 7.50
        assert config.k_alvos_varredura == 9


class TestCadeiaDeDescoberta:
    def test_tem_etapas_proprias_e_nao_as_da_rotina(self) -> None:
        """Três etapas, não seis: a varredura não tem 'peneirar' separado (o Tier 0-D
        roda dentro do sweep) nem agrupamento/codificação; o fechamento é explícito."""
        descoberta = [e.chave for e in pipeline.etapas_descoberta()]
        rotina = [e.chave for e in pipeline.etapas_iniciais()]
        assert descoberta == ["varrer", "classificar", "finalizar"]
        assert not set(descoberta) & set(rotina)

    def test_sem_chave_falha_com_codigo_e_nao_trava_o_job(
        self, settings: Settings, tmp_path: Path
    ) -> None:
        """O sweep em si não chama LLM, mas o Sorter chama — sem chave a cadeia tem que
        parar com erro legível, não com stack trace."""
        conn = connect(settings.resolved_db_path)
        apply_migrations(conn)
        conn.close()
        estado = JobState(titulo="t", etapas=pipeline.etapas_descoberta())
        cancelar = threading.Event()
        cancelar.set()  # cancela antes de qualquer rede

        pipeline.rodar_cadeia_descoberta(estado, cancelar, settings)

        assert estado.status in {"cancelado", "erro"}

    def test_dispara_pelo_endpoint_e_devolve_o_cartao(self, client: TestClient) -> None:
        """Sem chave configurada o trabalho morre logo, mas a rota tem que responder o
        fragmento do cartão — é o alvo do hx-swap."""
        r = client.post("/trabalho/descobrir")
        assert r.status_code == 200
        assert 'id="trabalho-area"' in r.text

    def test_app_recupera_run_e_varredura_orfas_ao_iniciar(self, settings: Settings) -> None:
        from synditracker.db import repo

        antigo = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        conn = connect(settings.resolved_db_path)
        apply_migrations(conn)
        run_id = repo.iniciar_run(conn, comando="sweep", iniciado_em=antigo)
        repo.tocar_run(conn, run_id, estagio="sweep", agora=antigo)
        varredura_id = repo.iniciar_varredura(
            conn, run_id=run_id, iniciada_em=antigo, orcamento_fetches=1,
            orcamento_llm=1, orcamento_revisao=1,
        )
        repo.tocar_varredura(conn, varredura_id, estagio="coletando", agora=antigo)
        conn.close()

        create_app(settings, codificador_id="humano:teste", codificador_rotulo="T")

        conn = connect(settings.resolved_db_path)
        run = conn.execute(
            "SELECT status, ultimo_estagio FROM run WHERE id = ?", (run_id,)
        ).fetchone()
        varredura = conn.execute(
            "SELECT estado_execucao, ultimo_estagio FROM varredura WHERE id = ?",
            (varredura_id,),
        ).fetchone()
        conn.close()
        assert tuple(run) == ("interrompido", "sweep")
        assert tuple(varredura) == ("interrompida", "coletando")

    def test_app_repete_finalizador_orfao_em_nova_run(self, settings: Settings) -> None:
        from synditracker.db import repo

        antigo = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
        conn = connect(settings.resolved_db_path)
        apply_migrations(conn)
        varredura_id = repo.iniciar_varredura(
            conn, run_id=None, iniciada_em=antigo, orcamento_fetches=1,
            orcamento_llm=1, orcamento_revisao=1,
        )
        repo.finalizar_varredura(
            conn, varredura_id, status="concluida", concluida_em=antigo
        )
        comando = f"finalize sweep:{varredura_id}"
        run_orfa = repo.iniciar_run(conn, comando=comando, iniciado_em=antigo)
        repo.tocar_run(conn, run_orfa, estagio="finalizador", agora=antigo)
        conn.close()

        create_app(settings, codificador_id="humano:teste", codificador_rotulo="T")

        conn = connect(settings.resolved_db_path)
        varredura = conn.execute(
            "SELECT estado_metricas FROM varredura WHERE id = ?", (varredura_id,)
        ).fetchone()
        runs = conn.execute(
            """SELECT id, status, retry_de_run_id, tentativa FROM run
               WHERE comando = ? ORDER BY id""",
            (comando,),
        ).fetchall()
        conn.close()
        assert varredura["estado_metricas"] == "final"
        assert tuple(runs[0]) == (run_orfa, "interrompido", None, 1)
        assert tuple(runs[1]) == (runs[1]["id"], "concluido", run_orfa, 2)


class TestRoundTripDaConfig:
    """`uiconfig.carregar` enumerava os campos à mão. Acrescentar uma preferência nova
    fazia `salvar` gravá-la e `carregar` devolvê-la como default — para sempre, sem erro
    nenhum. A tela mostrava o valor salvo até a primeira releitura e depois voltava
    sozinha ao padrão. Foi assim que o orçamento da varredura nasceu quebrado."""

    def test_todo_campo_da_dataclass_sobrevive_ao_disco(self, tmp_path: Path) -> None:
        """Genérico de propósito: passa a valer para o PRÓXIMO campo também, que é o
        ponto de derivar de `fields()` em vez de listar à mão."""
        import dataclasses

        original = uiconfig.UIConfig(
            modo_avancado=True, orcamento_mensal_usd=12.5, coleta_automatica=True,
            intervalo_automatico_h=3, orcamento_fetches_varredura=777, k_alvos_varredura=42,
        )
        caminho = tmp_path / "ui_config.json"
        uiconfig.salvar(caminho, original)
        assert uiconfig.carregar(caminho) == original
        # e nenhum campo ficou de fora do arquivo
        gravado = set(json.loads(caminho.read_text(encoding="utf-8")))
        assert gravado == {f.name for f in dataclasses.fields(uiconfig.UIConfig)}

    def test_campo_ausente_no_arquivo_cai_no_default(self, tmp_path: Path) -> None:
        """Config gravada por uma versão anterior do app não pode quebrar a leitura."""
        caminho = tmp_path / "ui_config.json"
        caminho.write_text('{"modo_avancado": true}', encoding="utf-8")
        config = uiconfig.carregar(caminho)
        assert config.modo_avancado is True
        assert config.k_alvos_varredura == uiconfig.UIConfig().k_alvos_varredura

    def test_valor_corrompido_cai_no_default_em_vez_de_zerar(self, tmp_path: Path) -> None:
        """Zero desligaria a coleta automática em silêncio."""
        caminho = tmp_path / "ui_config.json"
        caminho.write_text('{"intervalo_automatico_h": "toda hora"}', encoding="utf-8")
        assert uiconfig.carregar(caminho).intervalo_automatico_h == 6

    def test_json_que_nao_e_objeto_nao_derruba(self, tmp_path: Path) -> None:
        caminho = tmp_path / "ui_config.json"
        caminho.write_text("[1, 2, 3]", encoding="utf-8")
        assert uiconfig.carregar(caminho) == uiconfig.UIConfig()


class TestEstimativaDeCusto:
    """A varredura tem dois orçamentos com naturezas diferentes, e a tela precisa
    distinguir: o teto de REQUISIÇÕES é educação (quanto se bate na porta dos outros),
    o custo em dólar é do Sorter — uma chamada de LLM por documento encontrado.
    Procurar não custa nada; ler custa."""

    def test_mostra_custo_e_documentos_esperados(self, client: TestClient) -> None:
        pagina = client.get("/").text
        assert "a expectativa é encontrar" in pagina
        assert "de leitura" in pagina

    def test_sem_historico_diz_que_e_estimativa_inicial(self, client: TestClient) -> None:
        """Banco novo não tem varredura nenhuma. Chamar isso de 'média medida' seria
        mentira; o texto tem que dizer que ainda é chute."""
        assert "estimativa inicial" in client.get("/").text

    def test_oferece_presets_com_teto_proporcional(self, client: TestClient) -> None:
        """Sugestão sem teto proporcional junto seria armadilha: o usuário escolhe 200
        lugares, o teto continua em 300 e a varredura para no meio."""
        pagina = client.get("/").text
        assert 'data-preset="10,60"' in pagina
        assert 'data-preset="50,300"' in pagina
        assert 'data-preset="200,1200"' in pagina

    def test_avisa_quando_o_teto_vai_cortar_antes(
        self, client: TestClient, settings: Settings
    ) -> None:
        """Medido em 2026-08-28: uma execução pediu 8 alvos com teto 40 e parou em 40/40
        exato — visitou menos do que foi pedido, sem nada na tela dizendo isso."""
        client.post("/config/varredura", data={"k_alvos": "200", "orcamento_fetches": "10"})
        pagina = client.get("/").text
        assert "O teto pode cortar antes" in pagina
        assert "precisaria de" in pagina  # e diz qual teto caberia

    def test_nao_avisa_quando_o_teto_e_folgado(self, client: TestClient) -> None:
        client.post("/config/varredura", data={"k_alvos": "5", "orcamento_fetches": "2000"})
        assert "O teto pode cortar antes" not in client.get("/").text


class TestRendimentoMedido:
    def test_ignora_execucao_sem_fetch(self, migrated_conn: sqlite3.Connection) -> None:
        """`--dry-run` e execução com todos os provedores suspensos por 429 gravam
        `fetches: 0`. Contá-las puxaria o rendimento para baixo e a tela subestimaria o
        custo — erro na direção pior: o usuário planeja com um número e leva outro."""
        from synditracker.db import repo

        for metricas in (
            '{"alvos_processados": 10, "fetches": 0, "novos": 0}',
            '{"alvos_processados": 10, "fetches": 30, "novos": 4}',
        ):
            run_id = repo.iniciar_run(migrated_conn, comando="sweep", iniciado_em="2026-01-01")
            migrated_conn.execute(
                "UPDATE run SET metricas = ? WHERE id = ?", (metricas, run_id)
            )

        r = repo.rendimento_varreduras(migrated_conn)
        assert r is not None
        assert r.execucoes == 1  # só a que tocou a rede
        assert r.fetches_por_alvo == 3.0
        assert r.documentos_por_alvo == 0.4

    def test_sem_historico_devolve_none(self, migrated_conn: sqlite3.Connection) -> None:
        from synditracker.db import repo

        assert repo.rendimento_varreduras(migrated_conn) is None
