"""Coleta HTTP: robots.txt, rate limit por domínio, retry, GET condicional.

Contrato (IMPLEMENTATION_PLAN.md §5): nunca levanta em erro de rede — sempre retorna
um FetchResult, inclusive em falha. Quem chama decide o que fazer com `status="erro"`.

Duas defesas foram acrescentadas para a coleta desassistida (jobs/agendador.py), onde
ninguém está olhando a saída no momento em que um servidor começa a reclamar:

- `Crawl-delay` do robots.txt sobrepõe o `rate_limit_rps` global quando pede um ritmo
  MAIS lento. Respeitar robots.txt nas regras de Allow/Disallow e ignorar o ritmo que
  o mesmo arquivo pede é meia política — e é a metade que derruba o IP do projeto.
- 429/502/503/504 viram retry com `Retry-After` respeitado. Antes, qualquer status de
  erro devolvia `status="erro"` na hora e o item era perdido naquele run. Esgotado o
  retry, o status é `limite_taxa`, distinto de `erro` de propósito: "o servidor mandou
  esperar" e "a fonte quebrou" pedem reações opostas de quem chama.
"""

from __future__ import annotations

import email.utils
import ipaddress
import socket
import time
import urllib.robotparser as robotparser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import httpx
from tenacity import (
    RetryCallState,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

FetchStatus = Literal["ok", "not_modified", "erro", "robots_bloqueado", "limite_taxa"]

# Todo status que NÃO traz corpo para processar. Existe como constante para que um
# status novo (foi o caso de `limite_taxa`) não precise ser caçado à mão em cada
# `if status in (...)` espalhado pelos tiers — era assim que `limite_taxa` derrubaria
# o Tier 1 no `assert resultado.body is not None`.
STATUS_SEM_CORPO: frozenset[str] = frozenset(
    {"not_modified", "erro", "robots_bloqueado", "limite_taxa"}
)

# 500 fica DE FORA: é erro de aplicação do servidor, repetir não muda nada e só gasta
# a paciência do host. Os quatro daqui são sinais de "estou sobrecarregado / atrás de
# um gateway" — exatamente os que um retry espaçado resolve.
STATUS_RETENTAVEIS = frozenset({429, 502, 503, 504})

# Teto do `Retry-After`: um servidor pode pedir horas de espera, e um coletor que
# obedece literalmente trava o run inteiro num item só. Acima disso, desiste e devolve
# `limite_taxa` — o alvo volta no próximo ciclo do agendador.
ESPERA_MAXIMA_S = 30.0
MAX_REDIRECIONAMENTOS = 5
MAX_CORPO_BYTES = 10 * 1024 * 1024


def validar_url_publica(url: str, *, resolver: Callable[[str], Sequence[str]] | None = None) -> str:
    """Aceita só HTTP(S) público; impede SSRF também em URLs descobertas."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
        raise ValueError("URL exige esquema http(s), host e não aceita credenciais")
    host = parsed.hostname.rstrip(".")
    try:
        ips = [str(ipaddress.ip_address(host))]
    except ValueError:
        try:
            ips = list(resolver(host) if resolver else _resolver(host))
        except OSError as exc:
            raise ValueError(f"host não pôde ser resolvido: {host}") from exc
    if not ips or any(not ipaddress.ip_address(ip).is_global for ip in ips):
        raise ValueError("URL resolve para endereço interno ou não público")
    return url


def _resolver(host: str) -> tuple[str, ...]:
    return tuple(
        {str(item[4][0]) for item in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    )


@dataclass(frozen=True)
class FetchResult:
    status: FetchStatus
    status_code: int | None = None
    body: bytes | None = None
    etag: str | None = None
    last_modified: str | None = None
    erro: str | None = None
    # Cabeçalho `Content-Type` cru. Existe porque quem decodifica precisa saber o que o
    # servidor DECLAROU, e não só adivinhar: ver `tier1_rss._para_feedparser`, onde
    # deixar o sniffer decidir transformava árabe em Latin-2 sem levantar erro nenhum.
    content_type: str | None = None


class _RespostaRetentavel(Exception):
    """Envelope de um status de STATUS_RETENTAVEIS, para que a política de retry do
    tenacity (que só enxerga exceções) trate status HTTP e erro de transporte pelo
    mesmo caminho."""

    def __init__(self, status_code: int, espera_s: float | None) -> None:
        super().__init__(f"HTTP {status_code}")
        self.status_code = status_code
        self.espera_s = espera_s


def parse_retry_after(valor: str | None, *, agora: float | None = None) -> float | None:
    """`Retry-After` vem em duas formas no RFC 9110: segundos ("120") ou data HTTP
    ("Wed, 21 Oct 2026 07:28:00 GMT"). Devolve segundos nas duas, ou None quando o
    header falta ou não parseia — aí o chamador cai no backoff exponencial normal."""
    if not valor:
        return None
    bruto = valor.strip()
    try:
        return max(0.0, float(bruto))
    except ValueError:
        pass
    try:
        alvo = email.utils.parsedate_to_datetime(bruto)
    except (TypeError, ValueError):
        return None
    if alvo is None:
        return None
    return max(0.0, alvo.timestamp() - (agora if agora is not None else time.time()))


def _espera_do_retry(retry_state: RetryCallState) -> float:
    """`Retry-After` do servidor ganha do backoff exponencial — ele sabe quanto falta
    para a janela de rate limit virar; nós só chutaríamos."""
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    if isinstance(exc, _RespostaRetentavel) and exc.espera_s is not None:
        return min(exc.espera_s, ESPERA_MAXIMA_S)
    return float(wait_exponential(multiplier=0.5, max=5)(retry_state))


class DomainRateLimiter:
    """1 requisição por `1/rps` segundos, por domínio. Clock/sleep injetáveis para teste.

    `definir_minimo` deixa um domínio pedir um intervalo MAIOR que o global (via
    Crawl-delay) — nunca menor: o `rate_limit_rps` de sources.yaml é o piso de educação
    do projeto, e um site dizendo "pode vir mais rápido" não desfaz uma escolha nossa.
    """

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
        self._minimo_por_dominio: dict[str, float] = {}

    def definir_minimo(self, domain: str, segundos: float) -> None:
        if segundos > self.intervalo_de(domain):
            self._minimo_por_dominio[domain] = segundos

    def intervalo_de(self, domain: str) -> float:
        return self._minimo_por_dominio.get(domain, self._min_interval)

    def wait(self, domain: str) -> None:
        last = self._last_request.get(domain)
        if last is not None:
            faltam = self.intervalo_de(domain) - (self._clock() - last)
            if faltam > 0:
                self._sleep(faltam)
        self._last_request[domain] = self._clock()


class RobotsCache:
    """robots.txt por origem, com cache em memória (uma instância por run)."""

    def __init__(self, *, user_agent: str, client: httpx.Client) -> None:
        self._user_agent = user_agent
        self._client = client
        self._cache: dict[str, robotparser.RobotFileParser] = {}

    def _parser(self, url: str) -> robotparser.RobotFileParser:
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
        return parser

    def allowed(self, url: str) -> bool:
        return self._parser(url).can_fetch(self._user_agent, url)

    def crawl_delay(self, url: str) -> float | None:
        """Segundos pedidos pelo `Crawl-delay` da origem, ou None quando não há regra.

        Cobre também `Request-rate: N/M` (mesma intenção, sintaxe do padrão estendido):
        N requisições a cada M segundos vira o intervalo M/N.
        """
        parser = self._parser(url)
        bruto = parser.crawl_delay(self._user_agent)
        if bruto is not None:
            try:
                return max(0.0, float(bruto))
            except (TypeError, ValueError):
                return None
        taxa = parser.request_rate(self._user_agent)
        if taxa is not None and taxa.requests > 0:
            return max(0.0, taxa.seconds / taxa.requests)
        return None


class Fetcher:
    """Uma instância por `run`. Fechar com `close()` ou usar como context manager."""

    def __init__(
        self,
        *,
        user_agent: str,
        respeitar_robots: bool = True,
        rate_limit_rps: float = 1.0,
        client: httpx.Client | None = None,
        resolver: Callable[[str], Sequence[str]] | None = None,
        max_body_bytes: int = MAX_CORPO_BYTES,
    ) -> None:
        self._user_agent = user_agent
        self._respeitar_robots = respeitar_robots
        self._client = client or httpx.Client(follow_redirects=False, timeout=15.0)
        self._limiter = DomainRateLimiter(rate_limit_rps)
        self._robots = RobotsCache(user_agent=user_agent, client=self._client)
        self._resolver = resolver
        self._max_body_bytes = max_body_bytes

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> Fetcher:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def fetch(
        self, url: str, *, etag: str | None = None, last_modified: str | None = None
    ) -> FetchResult:
        headers = {"User-Agent": self._user_agent}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified

        for _ in range(MAX_REDIRECIONAMENTOS + 1):
            try:
                validar_url_publica(url, resolver=self._resolver)
            except ValueError as exc:
                return FetchResult(status="erro", erro=str(exc))
            if self._respeitar_robots:
                if not self._robots.allowed(url):
                    return FetchResult(status="robots_bloqueado", erro=f"robots.txt bloqueia {url}")
                atraso = self._robots.crawl_delay(url)
                if atraso is not None:
                    self._limiter.definir_minimo(urlsplit(url).netloc, atraso)

            self._limiter.wait(urlsplit(url).netloc)
            try:
                response = self._get_com_retry(url, headers)
            except _RespostaRetentavel as exc:
                return FetchResult(
                    status="limite_taxa",
                    status_code=exc.status_code,
                    erro=f"HTTP {exc.status_code} depois do retry — servidor pediu para esperar",
                )
            except httpx.HTTPError as exc:
                return FetchResult(status="erro", erro=str(exc))

            if response.status_code in {301, 302, 303, 307, 308}:
                destino = response.headers.get("location")
                if not destino:
                    return FetchResult(
                        status="erro",
                        status_code=response.status_code,
                        erro="redirect sem Location",
                    )
                url = str(response.url.join(destino))
                headers.pop("If-None-Match", None)
                headers.pop("If-Modified-Since", None)
                continue
            break
        else:
            return FetchResult(status="erro", erro="muitos redirecionamentos")

        if response.status_code == 304:
            return FetchResult(status="not_modified", status_code=304)
        if response.is_error:
            return FetchResult(
                status="erro", status_code=response.status_code, erro=f"HTTP {response.status_code}"
            )

        tamanho = response.headers.get("content-length")
        if tamanho and tamanho.isdigit() and int(tamanho) > self._max_body_bytes:
            return FetchResult(
                status="erro", status_code=response.status_code, erro="corpo excede limite"
            )
        if len(response.content) > self._max_body_bytes:
            return FetchResult(
                status="erro", status_code=response.status_code, erro="corpo excede limite"
            )

        return FetchResult(
            status="ok",
            status_code=response.status_code,
            body=response.content,
            etag=response.headers.get("etag"),
            last_modified=response.headers.get("last-modified"),
            content_type=response.headers.get("content-type"),
        )

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=_espera_do_retry,
        retry=retry_if_exception_type((httpx.TransportError, _RespostaRetentavel)),
    )
    def _get_com_retry(self, url: str, headers: dict[str, str]) -> httpx.Response:
        response = self._client.get(url, headers=headers)
        if response.status_code in STATUS_RETENTAVEIS:
            raise _RespostaRetentavel(
                response.status_code, parse_retry_after(response.headers.get("retry-after"))
            )
        return response
