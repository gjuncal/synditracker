"""Coleta HTTP: robots.txt, rate limit por domínio, retry, GET condicional.

Contrato (IMPLEMENTATION_PLAN.md §5): nunca levanta em erro de rede — sempre retorna
um FetchResult, inclusive em falha. Quem chama decide o que fazer com `status="erro"`.
"""

from __future__ import annotations

import time
import urllib.robotparser as robotparser
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

FetchStatus = Literal["ok", "not_modified", "erro", "robots_bloqueado"]


@dataclass(frozen=True)
class FetchResult:
    status: FetchStatus
    status_code: int | None = None
    body: bytes | None = None
    etag: str | None = None
    last_modified: str | None = None
    erro: str | None = None


class DomainRateLimiter:
    """1 requisição por `1/rps` segundos, por domínio. Clock/sleep injetáveis para teste."""

    def __init__(
        self,
        rps: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._min_interval = (1.0 / rps) if rps > 0 else 0.0
        self._clock = clock
        self._sleep = sleep
        self._last_request: dict[str, float] = {}

    def wait(self, domain: str) -> None:
        last = self._last_request.get(domain)
        if last is not None:
            faltam = self._min_interval - (self._clock() - last)
            if faltam > 0:
                self._sleep(faltam)
        self._last_request[domain] = self._clock()


class RobotsCache:
    """robots.txt por origem, com cache em memória (uma instância por run)."""

    def __init__(self, *, user_agent: str, client: httpx.Client) -> None:
        self._user_agent = user_agent
        self._client = client
        self._cache: dict[str, robotparser.RobotFileParser] = {}

    def allowed(self, url: str) -> bool:
        parsed = urlsplit(url)
        origem = f"{parsed.scheme}://{parsed.netloc}"
        parser = self._cache.get(origem)
        if parser is None:
            parser = robotparser.RobotFileParser()
            linhas: list[str] = []
            try:
                resp = self._client.get(f"{origem}/robots.txt", timeout=10)
                # Sem robots.txt (4xx/5xx) = convenção "tudo permitido": ruleset vazio.
                if resp.status_code < 400:
                    linhas = resp.text.splitlines()
            except httpx.HTTPError:
                pass  # robots.txt inacessível não deve bloquear a coleta
            # `parse()` (mesmo com lista vazia) é o que marca o parser como "carregado" —
            # via `RobotFileParser.modified()`, que seta `last_checked`. Sem essa chamada,
            # `can_fetch()` bloqueia tudo por padrão (proteção contra checar antes de ler).
            parser.parse(linhas)
            self._cache[origem] = parser
        return parser.can_fetch(self._user_agent, url)


class Fetcher:
    """Uma instância por `run`. Fechar com `close()` ou usar como context manager."""

    def __init__(
        self,
        *,
        user_agent: str,
        respeitar_robots: bool = True,
        rate_limit_rps: float = 1.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._user_agent = user_agent
        self._respeitar_robots = respeitar_robots
        self._client = client or httpx.Client(follow_redirects=True, timeout=15.0)
        self._limiter = DomainRateLimiter(rate_limit_rps)
        self._robots = RobotsCache(user_agent=user_agent, client=self._client)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Fetcher:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def fetch(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> FetchResult:
        if self._respeitar_robots and not self._robots.allowed(url):
            return FetchResult(status="robots_bloqueado", erro=f"robots.txt bloqueia {url}")

        headers = {"User-Agent": self._user_agent}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        self._limiter.wait(urlsplit(url).netloc)
        try:
            response = self._get_com_retry(url, headers)
        except httpx.HTTPError as exc:
            return FetchResult(status="erro", erro=str(exc))

        if response.status_code == 304:
            return FetchResult(status="not_modified", status_code=304)
        if response.is_error:
            return FetchResult(
                status="erro", status_code=response.status_code, erro=f"HTTP {response.status_code}"
            )

        return FetchResult(
            status="ok",
            status_code=response.status_code,
            body=response.content,
            etag=response.headers.get("etag"),
            last_modified=response.headers.get("last-modified"),
        )

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, max=5),
        retry=retry_if_exception_type(httpx.TransportError),
    )
    def _get_com_retry(self, url: str, headers: dict[str, str]) -> httpx.Response:
        return self._client.get(url, headers=headers)
