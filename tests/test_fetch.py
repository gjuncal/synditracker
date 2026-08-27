from __future__ import annotations

import httpx
import pytest

from synditracker.ingest.fetch import (
    DomainRateLimiter,
    Fetcher,
    RobotsCache,
    parse_retry_after,
)


class TestDomainRateLimiter:
    def test_espaca_requisicoes_do_mesmo_dominio(self) -> None:
        tempo = [0.0]
        sleeps: list[float] = []

        def _sleep(segundos: float) -> None:
            sleeps.append(segundos)
            tempo[0] += segundos

        limiter = DomainRateLimiter(1.0, clock=lambda: tempo[0], sleep=_sleep)
        limiter.wait("exemplo.org")
        tempo[0] += 0.2
        limiter.wait("exemplo.org")
        assert sleeps == pytest.approx([0.8])

    def test_nao_espera_dominios_diferentes(self) -> None:
        tempo = [0.0]
        sleeps: list[float] = []
        limiter = DomainRateLimiter(1.0, clock=lambda: tempo[0], sleep=lambda s: sleeps.append(s))
        limiter.wait("a.org")
        limiter.wait("b.org")
        assert sleeps == []

    def test_nao_espera_se_intervalo_ja_passou(self) -> None:
        tempo = [0.0]
        sleeps: list[float] = []
        limiter = DomainRateLimiter(1.0, clock=lambda: tempo[0], sleep=lambda s: sleeps.append(s))
        limiter.wait("exemplo.org")
        tempo[0] += 5.0
        limiter.wait("exemplo.org")
        assert sleeps == []


class TestRobotsCache:
    def test_bloqueia_caminho_em_disallow(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /privado/\n")
        )
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        assert cache.allowed("https://exemplo.org/publico") is True
        assert cache.allowed("https://exemplo.org/privado/x") is False
        client.close()

    def test_sem_robots_txt_permite_tudo(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        assert cache.allowed("https://exemplo.org/qualquer") is True
        client.close()

    def test_falha_de_rede_ao_buscar_robots_nao_bloqueia(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(side_effect=httpx.ConnectError("x"))
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        assert cache.allowed("https://exemplo.org/qualquer") is True
        client.close()

    def test_so_busca_uma_vez_por_origem(self, respx_mock: object) -> None:
        rota = respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        cache.allowed("https://exemplo.org/a")
        cache.allowed("https://exemplo.org/b")
        assert rota.call_count == 1
        client.close()


class TestFetcher:
    def test_fetch_ok(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        respx_mock.get("https://exemplo.org/pagina").mock(
            return_value=httpx.Response(200, content=b"<html></html>", headers={"etag": '"abc"'})
        )
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/pagina")
        assert r.status == "ok"
        assert r.status_code == 200
        assert r.etag == '"abc"'
        assert r.body == b"<html></html>"

    def test_fetch_not_modified(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        respx_mock.get("https://exemplo.org/pagina").mock(return_value=httpx.Response(304))
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/pagina", etag='"abc"')
        assert r.status == "not_modified"

    def test_fetch_erro_http(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        respx_mock.get("https://exemplo.org/pagina").mock(return_value=httpx.Response(500))
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/pagina")
        assert r.status == "erro"
        assert r.status_code == 500

    def test_fetch_respeita_robots_bloqueado(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nDisallow: /privado/\n")
        )
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/privado/pagina")
        assert r.status == "robots_bloqueado"

    def test_fetch_erro_de_rede_nunca_levanta(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        respx_mock.get("https://exemplo.org/pagina").mock(side_effect=httpx.ConnectError("falhou"))
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/pagina")
        assert r.status == "erro"
        assert r.erro is not None

    def test_envia_headers_condicionais(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        rota = respx_mock.get("https://exemplo.org/pagina").mock(return_value=httpx.Response(304))
        with Fetcher(user_agent="teste") as fetcher:
            fetcher.fetch("https://exemplo.org/pagina", etag='"v1"', last_modified="ontem")
        enviado = rota.calls.last.request
        assert enviado.headers["If-None-Match"] == '"v1"'
        assert enviado.headers["If-Modified-Since"] == "ontem"


class TestDefinirMinimo:
    """`definir_minimo` é como o Crawl-delay entra no ritmo. Só pode aumentar: o
    `rate_limit_rps` de sources.yaml é o piso de educação do projeto, e um site que
    diz "pode vir mais rápido" não desfaz uma escolha nossa."""

    def test_aumenta_o_intervalo_do_dominio(self) -> None:
        limiter = DomainRateLimiter(1.0)
        limiter.definir_minimo("lento.org", 10.0)
        assert limiter.intervalo_de("lento.org") == 10.0
        assert limiter.intervalo_de("outro.org") == 1.0

    def test_nunca_diminui_abaixo_do_global(self) -> None:
        limiter = DomainRateLimiter(1.0)
        limiter.definir_minimo("apressado.org", 0.1)
        assert limiter.intervalo_de("apressado.org") == 1.0

    def test_espera_de_fato_o_intervalo_maior(self) -> None:
        tempo = [0.0]
        sleeps: list[float] = []
        limiter = DomainRateLimiter(1.0, clock=lambda: tempo[0], sleep=sleeps.append)
        limiter.definir_minimo("lento.org", 5.0)
        limiter.wait("lento.org")
        tempo[0] += 1.0
        limiter.wait("lento.org")
        assert sleeps == pytest.approx([4.0])


class TestParseRetryAfter:
    def test_segundos(self) -> None:
        assert parse_retry_after("120") == 120.0

    def test_data_http(self) -> None:
        agora = 1_756_004_800.0  # 2025-08-24T03:06:40Z, um minuto antes do header
        assert parse_retry_after("Sun, 24 Aug 2025 03:07:40 GMT", agora=agora) == 60.0

    def test_data_no_passado_nao_devolve_negativo(self) -> None:
        assert parse_retry_after("Mon, 24 Aug 2020 03:06:40 GMT", agora=1_756_004_800.0) == 0.0

    def test_ausente_ou_ilegivel(self) -> None:
        assert parse_retry_after(None) is None
        assert parse_retry_after("") is None
        assert parse_retry_after("logo ali") is None


class TestBackoff:
    """429/502/503/504 eram tratados como qualquer erro: `status="erro"` na hora e o
    item perdido naquele run. Numa coleta desassistida isso é a diferença entre
    esperar dois segundos e perder o ciclo inteiro de uma fonte."""

    def test_429_com_retry_after_tenta_de_novo_e_devolve_o_conteudo(
        self, respx_mock: object
    ) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        rota = respx_mock.get("https://exemplo.org/pagina").mock(
            side_effect=[
                httpx.Response(429, headers={"retry-after": "0"}),
                httpx.Response(200, content=b"<html>ok</html>"),
            ]
        )
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/pagina")
        assert r.status == "ok"
        assert r.body == b"<html>ok</html>"
        assert rota.call_count == 2

    def test_429_persistente_vira_limite_taxa_e_nao_erro(self, respx_mock: object) -> None:
        """Status próprio de propósito: "o servidor mandou esperar" e "a fonte
        quebrou" pedem reações opostas de quem chama."""
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        rota = respx_mock.get("https://exemplo.org/pagina").mock(
            return_value=httpx.Response(429, headers={"retry-after": "0"})
        )
        with Fetcher(user_agent="teste") as fetcher:
            r = fetcher.fetch("https://exemplo.org/pagina")
        assert r.status == "limite_taxa"
        assert r.status_code == 429
        assert rota.call_count == 3  # stop_after_attempt(3)

    def test_503_tambem_e_retentavel(self, respx_mock: object) -> None:
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        rota = respx_mock.get("https://exemplo.org/pagina").mock(
            side_effect=[
                httpx.Response(503, headers={"retry-after": "0"}),
                httpx.Response(200, content=b"ok"),
            ]
        )
        with Fetcher(user_agent="teste") as fetcher:
            assert fetcher.fetch("https://exemplo.org/pagina").status == "ok"
        assert rota.call_count == 2

    def test_500_nao_e_retentavel(self, respx_mock: object) -> None:
        """500 é erro de aplicação do servidor: repetir não muda o resultado e só
        gasta a paciência do host."""
        respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
        rota = respx_mock.get("https://exemplo.org/pagina").mock(return_value=httpx.Response(500))
        with Fetcher(user_agent="teste") as fetcher:
            assert fetcher.fetch("https://exemplo.org/pagina").status == "erro"
        assert rota.call_count == 1


class TestCrawlDelay:
    def test_crawl_delay_do_robots_vira_intervalo_do_dominio(self, respx_mock: object) -> None:
        respx_mock.get("https://lento.org/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 7\n")
        )
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        assert cache.crawl_delay("https://lento.org/x") == 7.0
        client.close()

    def test_request_rate_vira_intervalo_equivalente(self, respx_mock: object) -> None:
        respx_mock.get("https://lento.org/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nRequest-rate: 1/10\n")
        )
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        assert cache.crawl_delay("https://lento.org/x") == 10.0
        client.close()

    def test_sem_regra_de_ritmo_devolve_none(self, respx_mock: object) -> None:
        respx_mock.get("https://normal.org/robots.txt").mock(return_value=httpx.Response(404))
        client = httpx.Client()
        cache = RobotsCache(user_agent="teste", client=client)
        assert cache.crawl_delay("https://normal.org/x") is None
        client.close()

    def test_fetcher_aplica_o_crawl_delay_ao_limitador(self, respx_mock: object) -> None:
        """O elo que importa: ler o Crawl-delay e não usá-lo seria decoração."""
        respx_mock.get("https://lento.org/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 9\n")
        )
        respx_mock.get("https://lento.org/pagina").mock(
            return_value=httpx.Response(200, content=b"x")
        )
        with Fetcher(user_agent="teste") as fetcher:
            fetcher.fetch("https://lento.org/pagina")
            assert fetcher._limiter.intervalo_de("lento.org") == 9.0

    def test_robots_desligado_nao_consulta_crawl_delay(self, respx_mock: object) -> None:
        """`respeitar_robots=False` já significa não consultar robots.txt — puxar o
        Crawl-delay mesmo assim faria a requisição que a config mandou não fazer."""
        rota_robots = respx_mock.get("https://lento.org/robots.txt").mock(
            return_value=httpx.Response(200, text="User-agent: *\nCrawl-delay: 9\n")
        )
        respx_mock.get("https://lento.org/pagina").mock(
            return_value=httpx.Response(200, content=b"x")
        )
        with Fetcher(user_agent="teste", respeitar_robots=False) as fetcher:
            fetcher.fetch("https://lento.org/pagina")
        assert rota_robots.call_count == 0
