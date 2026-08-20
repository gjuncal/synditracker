from __future__ import annotations

import httpx
import pytest

from synditracker.ingest.fetch import DomainRateLimiter, Fetcher, RobotsCache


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
