"""Rotas novas do plano de UI web sem terminal: Início, assistente de primeira
execução, Configuração, Ajuda, e o formulário de adicionar fonte. Cobre a
navegação/renderização e os efeitos colaterais (grava .env, grava ui_config.json,
grava fonte no banco) — não cobre o botão "Buscar novidades" em si (isso dispara
jobs/pipeline.py de verdade, contra a rede; deliberadamente fora deste arquivo, ver
test_jobs_stages.py/test_jobs_runner.py para a lógica que ele orquestra).
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    # env_path isolado em tmp_path — sem isso, test_salvar_chave_* gravaria por cima
    # do .env real do repositório (descoberto rodando a suíte antes deste fixture
    # existir; ver o comentário em Settings.env_path).
    # openrouter_api_key=None explícito — sem isso, uma máquina de dev com
    # OPENROUTER_API_KEY setada globalmente vazaria pro teste "sem chave".
    return Settings(
        # data_dir em tmp_path: `ui_config_path`/`raw_data_dir` derivam dele, e sem
        # isolar o teste escreve no data/ real do repositório (era o caso — o
        # ui_config.json de quem roda a suíte era sobrescrito por
        # test_config_*). Com a coleta automática isso passou a ter dente:
        # `create_app` lê essa preferência e subiria uma thread de agendador por
        # app montado se a máquina do dev estivesse com a coleta ligada.
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "test.db",
        env_path=tmp_path / ".env",
        # mediacloud_api_key=None pelo mesmo motivo do openrouter acima: a chave é lida
        # também de MEDIACLOUD_API_KEY (sem prefixo), e a máquina do usuário tem uma.
        openrouter_api_key=None,
        mediacloud_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.close()
    app = create_app(settings, codificador_id="humano:teste", codificador_rotulo="Teste")
    return TestClient(app)


def test_inicio_mostra_semaforo_de_atencao_sem_chave(client: TestClient) -> None:
    r = client.get("/")
    assert r.status_code == 200
    assert "Falta um passo para buscar" in r.text
    assert "Buscar novidades" in r.text


def test_inicio_com_chave_e_fonte_mostra_tudo_pronto(
    client: TestClient, settings: Settings
) -> None:
    settings.openrouter_api_key = "chave-de-teste"
    r = client.get("/")
    assert r.status_code == 200
    assert "Tudo pronto para buscar" in r.text


@pytest.mark.parametrize("passo", [1, 2, 3])
def test_wizard_cada_passo_renderiza(client: TestClient, passo: int) -> None:
    r = client.get(f"/comecar/{passo}")
    assert r.status_code == 200
    assert f"PASSO {passo} DE 3" in r.text


def test_wizard_passo_invalido_404(client: TestClient) -> None:
    r = client.get("/comecar/4")
    assert r.status_code == 404


def test_wizard_raiz_redireciona_para_passo_1(client: TestClient) -> None:
    r = client.get("/comecar", follow_redirects=False)
    assert r.status_code == 307
    assert r.headers["location"] == "/comecar/1"


def _resposta_conexao_ok() -> httpx.Response:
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
                        "function": {"name": "ConexaoTeste", "arguments": json.dumps({"ok": True})},
                    }],
                },
            }],
            "usage": {
                "prompt_tokens": 30, "completion_tokens": 5, "total_tokens": 35,
                "prompt_tokens_details": {"cached_tokens": 0},
            },
        },
    )


def test_testar_chave_sucesso_nao_grava_nada_ainda(
    client: TestClient, respx_mock: object
) -> None:
    respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=_resposta_conexao_ok()
    )
    r = client.post("/comecar/testar-chave", data={"chave": "sk-teste-123"})
    assert r.status_code == 200
    assert "Conectado" in r.text


def test_testar_chave_falha_mostra_mensagem_amigavel(
    client: TestClient, respx_mock: object
) -> None:
    respx_mock.post("https://openrouter.ai/api/v1/chat/completions").mock(
        return_value=httpx.Response(
            401, json={"error": {"message": "Authentication Fails", "type": "authentication_error"}}
        )
    )
    r = client.post("/comecar/testar-chave", data={"chave": "sk-invalida"})
    assert r.status_code == 200
    assert "não aceitou a chave" in r.text


def test_testar_chave_vazia_nao_toca_rede(client: TestClient, respx_mock: object) -> None:
    # nenhuma rota mockada — se tentasse a rede, respx levantaria erro de rota
    r = client.post("/comecar/testar-chave", data={"chave": "  "})
    assert r.status_code == 200
    assert "Cole a chave antes de testar" in r.text


def test_salvar_chave_grava_no_env_e_redireciona(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    r = client.post(
        "/comecar/salvar-chave", data={"chave": "sk-nova-chave"}, follow_redirects=False
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/comecar/3"
    assert settings.env_path.read_text(encoding="utf-8").strip() == (
        "SYNDITRACKER_OPENROUTER_API_KEY=sk-nova-chave"
    )


def test_salvar_chave_proximo_fora_do_allowlist_cai_no_default(client: TestClient) -> None:
    r = client.post(
        "/comecar/salvar-chave",
        data={"chave": "sk-x", "proximo": "https://evil.example/roubar"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/comecar/3"


def test_salvar_chave_proximo_config_permitido(client: TestClient) -> None:
    r = client.post(
        "/comecar/salvar-chave", data={"chave": "sk-x", "proximo": "/config"},
        follow_redirects=False,
    )
    assert r.headers["location"] == "/config"


def test_config_home_mostra_chave_mascarada(client: TestClient, settings: Settings) -> None:
    settings.openrouter_api_key = "sk-1234567890abcdef"
    r = client.get("/config")
    assert r.status_code == 200
    assert "cdef" in r.text
    assert "1234567890" not in r.text  # a chave inteira nunca aparece na tela


def test_config_orcamento_salva_e_reflete_no_ui_config(
    client: TestClient, settings: Settings
) -> None:
    r = client.post(
        "/config/orcamento", data={"orcamento_mensal_usd": "5.50"}, follow_redirects=False
    )
    assert r.status_code == 303

    from synditracker.review import uiconfig
    config = uiconfig.carregar(settings.ui_config_path)
    assert config.orcamento_mensal_usd == pytest.approx(5.50)


def test_config_orcamento_vazio_remove_o_teto(client: TestClient, settings: Settings) -> None:
    client.post("/config/orcamento", data={"orcamento_mensal_usd": "5.00"})
    client.post("/config/orcamento", data={"orcamento_mensal_usd": ""})

    from synditracker.review import uiconfig
    assert uiconfig.carregar(settings.ui_config_path).orcamento_mensal_usd is None


def test_config_coleta_automatica_liga_e_sobe_o_agendador(
    client: TestClient, settings: Settings
) -> None:
    from synditracker.review import uiconfig

    r = client.post(
        "/config/coleta-automatica",
        data={"ligado": "on", "intervalo_h": "4"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    config = uiconfig.carregar(settings.ui_config_path)
    assert config.coleta_automatica is True
    assert config.intervalo_automatico_h == 4
    assert client.app.state.agendador.esta_ativo() is True  # type: ignore[attr-defined]

    # A tela tem que dizer QUANDO — "ligada" sem próxima execução é a UI pedindo fé.
    pagina = client.get("/config").text
    assert "Ligada" in pagina
    assert "próxima verificação" in pagina

    client.post("/config/coleta-automatica", data={"ligado": "", "intervalo_h": "4"})
    assert uiconfig.carregar(settings.ui_config_path).coleta_automatica is False


def test_config_coleta_automatica_comeca_desligada(client: TestClient) -> None:
    """Subir o app nunca pode começar a gastar rede e LLM sozinho."""
    assert client.app.state.agendador.esta_ativo() is False  # type: ignore[attr-defined]
    assert "Coleta automática" in client.get("/config").text


def test_config_intervalo_absurdo_e_prendido_nos_limites(
    client: TestClient, settings: Settings
) -> None:
    from synditracker.review import uiconfig

    client.post("/config/coleta-automatica", data={"ligado": "on", "intervalo_h": "0"})
    assert uiconfig.carregar(settings.ui_config_path).intervalo_automatico_h == 1


def test_salvar_orcamento_nao_apaga_a_coleta_automatica(
    client: TestClient, settings: Settings
) -> None:
    """Cada rota de Configuração gravava o `UIConfig` inteiro à mão, listando só os
    campos que conhecia — então salvar o orçamento zerava a preferência que a outra
    rota tinha acabado de gravar. Agora tudo passa por `dataclasses.replace`."""
    from synditracker.review import uiconfig

    client.post("/config/coleta-automatica", data={"ligado": "on", "intervalo_h": "8"})
    client.post("/config/orcamento", data={"orcamento_mensal_usd": "3.00"})

    config = uiconfig.carregar(settings.ui_config_path)
    assert config.coleta_automatica is True
    assert config.intervalo_automatico_h == 8
    assert config.orcamento_mensal_usd == pytest.approx(3.00)


def test_modo_avancado_liga_e_aparece_nas_telas(client: TestClient) -> None:
    client.post("/config/modo-avancado", data={"ligado": "on"})
    r = client.get("/config")
    assert 'checked' in r.text

    r2 = client.get("/")
    assert "Ver saúde detalhada das fontes" in r2.text


def test_ajuda_renderiza(client: TestClient) -> None:
    r = client.get("/ajuda")
    assert r.status_code == 200
    assert "Power Resources Approach" in r.text


def test_fontes_testar_url_invalida(client: TestClient, respx_mock: object) -> None:
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/nao-e-feed").mock(
        return_value=httpx.Response(200, text="<html><body>não é um feed</body></html>")
    )
    r = client.post("/fontes/testar", data={"url": "https://exemplo.org/nao-e-feed"})
    assert r.status_code == 200
    assert "não parece ser um feed" in r.text


def test_fontes_testar_feed_valido_mostra_titulos(client: TestClient, respx_mock: object) -> None:
    feed_xml = """<?xml version="1.0"?>
    <rss version="2.0"><channel>
      <item><title>Greve na fábrica X</title><link>https://exemplo.org/1</link></item>
      <item><title>Boicote à empresa Y</title><link>https://exemplo.org/2</link></item>
    </channel></rss>"""
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/feed.xml").mock(
        return_value=httpx.Response(200, text=feed_xml)
    )
    r = client.post("/fontes/testar", data={"url": "https://exemplo.org/feed.xml"})
    assert r.status_code == 200
    assert "Greve na fábrica X" in r.text
    assert "2 itens encontrados." in r.text


def test_fontes_adicionar_grava_no_banco(client: TestClient) -> None:
    r = client.post(
        "/fontes/adicionar",
        data={
            "slug": "Uni Europa", "url": "https://exemplo.org/feed.xml",
            "publisher": "UNI Europa", "idioma": "en", "cadencia_h": "6",
        },
        follow_redirects=False,
    )
    assert r.status_code == 303
    r2 = client.get("/fontes")
    assert "uni-europa" in r2.text  # normalizado: minúsculo, espaço vira hífen
