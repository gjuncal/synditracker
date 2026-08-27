"""Campo do Media Cloud na tela de Configuração.

Por que existe: a cascata de descoberta é `gdelt -> mediacloud -> bing`, e sem chave o
Media Cloud simplesmente não entra. Até aqui a única forma de configurá-la era editar
`.env` à mão — num app cuja premissa é não precisar de terminal.

O que estes testes protegem, além do óbvio:

- a tela mostra a cascata REAL (`provedores_padrao`), não uma cópia da regra. Duas
  cópias divergiriam em silêncio: a tela diria "mediacloud" e a varredura não o usaria;
- `429` não é apresentado como erro de chave. O Media Cloud limita a ~2 consultas por
  minuto, e chamar isso de "chave recusada" manda o usuário procurar problema onde não
  há;
- a chave nunca é ecoada em claro na página.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from starlette.testclient import TestClient

from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.discover.mediacloud import BASE_URL
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings

RESPOSTA_OK = {
    "stories": [
        {
            "id": 1,
            "url": "https://g1.globo.com/greve",
            "title": "Metroviários aprovam greve",
            "language": "pt",
            "publish_date": "2026-08-20",
        }
    ],
    "pagination_token": None,
}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "test.db",
        env_path=tmp_path / ".env",
        openrouter_api_key=None, mediacloud_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.close()
    return TestClient(create_app(settings, codificador_id="humano:teste", codificador_rotulo="T"))


class TestCascataNaTela:
    def test_sem_chave_mostra_dois_provedores_e_explica_o_que_falta(
        self, client: TestClient
    ) -> None:
        pagina = client.get("/config").text
        assert "gdelt → bing" in pagina
        assert "gdelt → mediacloud → bing" not in pagina
        assert "search.mediacloud.org" in pagina  # diz onde pegar a chave que falta

    def test_com_chave_o_mediacloud_aparece_no_meio(
        self, client: TestClient, settings: Settings
    ) -> None:
        settings.mediacloud_api_key = "chave-de-teste"
        assert "gdelt → mediacloud → bing" in client.get("/config").text

    def test_a_cascata_da_tela_e_a_mesma_da_varredura(self, settings: Settings) -> None:
        """Guarda contra a cópia da regra: se `provedores_padrao` mudar de ordem ou de
        critério, a tela tem que mudar junto."""
        from synditracker.discover.sweep import provedores_padrao
        from synditracker.review.routes.config import _cascata_de_busca

        settings.mediacloud_api_key = "k"
        provedores = provedores_padrao(settings.mediacloud_api_key)
        try:
            esperado = [p.nome for p in provedores]
        finally:
            for p in provedores:
                fechar = getattr(p, "close", None)
                if callable(fechar):
                    fechar()
        assert _cascata_de_busca(settings) == esperado


class TestSalvar:
    def test_grava_no_env_e_entra_na_cascata_na_mesma_execucao(
        self, client: TestClient, settings: Settings
    ) -> None:
        r = client.post(
            "/config/chave-busca", data={"chave_busca": "mc-abcdef123456"},
            follow_redirects=False,
        )
        assert r.status_code == 303
        assert "SYNDITRACKER_MEDIACLOUD_API_KEY=mc-abcdef123456" in settings.env_path.read_text(
            encoding="utf-8"
        )
        # Efetivo já nesta execução — sem reiniciar o app.
        assert settings.mediacloud_api_key == "mc-abcdef123456"
        assert "gdelt → mediacloud → bing" in client.get("/config").text

    def test_campo_vazio_remove_a_chave_e_a_cascata_encolhe(
        self, client: TestClient, settings: Settings
    ) -> None:
        client.post("/config/chave-busca", data={"chave_busca": "mc-1234567890"})
        client.post("/config/chave-busca", data={"chave_busca": "  "})
        assert settings.mediacloud_api_key is None
        assert "gdelt → bing" in client.get("/config").text

    def test_a_chave_nunca_aparece_em_claro_na_pagina(
        self, client: TestClient, settings: Settings
    ) -> None:
        client.post("/config/chave-busca", data={"chave_busca": "mc-segredo-inteiro-9f3a"})
        pagina = client.get("/config").text
        assert "mc-segredo-inteiro-9f3a" not in pagina
        assert "9f3a" in pagina  # só o sufixo, como na chave do serviço de leitura


class TestTestarBusca:
    def test_consulta_real_bem_sucedida_reporta_o_que_voltou(
        self, client: TestClient, respx_mock: object
    ) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA_OK))
        r = client.post("/config/testar-busca", data={"chave_busca": "k"})
        assert r.status_code == 200
        assert "Conectado" in r.text
        assert "Metroviários aprovam greve" in r.text

    def test_usa_a_chave_colada_antes_de_salvar(
        self, client: TestClient, respx_mock: object
    ) -> None:
        """Testar antes de salvar é o ponto: a validação ao vivo de 2026-08-27 achou
        quatro defeitos de parâmetro que só apareceram contra a API real."""
        rota = respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA_OK))
        client.post("/config/testar-busca", data={"chave_busca": "colada-agora"})
        assert rota.calls.last.request.headers["Authorization"] == "Token colada-agora"

    def test_sem_chave_nenhuma_pede_a_chave_sem_tocar_a_rede(
        self, client: TestClient, respx_mock: object
    ) -> None:
        r = client.post("/config/testar-busca", data={"chave_busca": ""})
        assert "Cole a chave" in r.text

    def test_429_nao_e_apresentado_como_problema_de_chave(
        self, client: TestClient, respx_mock: object
    ) -> None:
        """~2 consultas por minuto é o limite documentado. Dizer 'chave recusada' aqui
        manda o usuário trocar uma chave que está certa."""
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(429))
        r = client.post("/config/testar-busca", data={"chave_busca": "k"})
        assert "duas por" in r.text
        assert "não é problema da chave" in r.text

    def test_erro_da_api_mostra_a_nota_que_a_api_devolveu(
        self, client: TestClient, respx_mock: object
    ) -> None:
        """Descartar a `note` do corpo foi o defeito que tornou os outros quatro caros
        (§4e). A tela mostra o detalhe pelo mesmo motivo."""
        respx_mock.get(BASE_URL).mock(
            return_value=httpx.Response(422, json={"status": "error", "note": "Missing 'q'"})
        )
        r = client.post("/config/testar-busca", data={"chave_busca": "k"})
        # Escapado pelo Jinja — a nota vem da API, ou seja, é texto de terceiro chegando
        # na página. Asserir a forma escapada é o que prende o autoescape ligado.
        assert "Missing &#39;q&#39;" in r.text

    def test_chave_recusada_diz_isso(self, client: TestClient, respx_mock: object) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(401))
        r = client.post("/config/testar-busca", data={"chave_busca": "k"})
        assert "chave" in r.text.lower()
