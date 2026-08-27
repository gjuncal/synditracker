"""Provedor de busca Bing News (RSS) — o SEGUNDO provedor, item 3.3 do
MELHORIAS_DESCOBERTA.md.

Por que existe: o GDELT era ponto único de falha, e a falha dele não é rara. Medido em
2026-08-26 — handshake TLS de 23-52 s naquele host, `WinError 10060` intermitente, e um
rate limit agressivo que devolve 429 mesmo com 8 s de espaçamento. Com um provedor só,
qualquer um desses é zero descoberta no ciclo.

**Por que Bing e não Google News.** O Google News também publica RSS keyless e seria o
candidato óbvio, mas `news.google.com/robots.txt` **proíbe** o caminho `/rss/`
(`can_fetch` = False para o nosso user-agent e para `*`, verificado em 2026-08-26). O
projeto declara `respeitar_robots: true` e isso vale para provedor de busca como vale
para qualquer fonte. `www.bing.com/robots.txt` permite `/news/search` (`can_fetch` =
True, sem `Crawl-delay`), então é o candidato que sobra sem violar a própria política.

**O que este provedor NÃO faz tão bem quanto o GDELT**, declarado porque é fallback e
fallback degradado em silêncio é pior que fallback ausente:

- `theme:` do GDELT (taxonomia semântica própria) não tem equivalente e é DESCARTADO na
  tradução — a consulta correspondente fica mais larga. O Tier 0-D e o Sorter filtram
  depois, e o custo do excesso é limitado porque o Bing devolve ~10 itens por consulta.
- `timespan` não é suportado pelo RSS do Bing; a janela é a que o Bing decidir.
- `maxrecords` idem — o feed traz o que traz (7 a 12 itens nas medições).
- `sourcecountry:` vira o parâmetro `mkt`, que é mercado (país+idioma), não país da
  fonte. É aproximação, não equivalência.
"""

from __future__ import annotations

import re
import time
from urllib.parse import parse_qs, urlsplit

import feedparser
import httpx

from synditracker.discover.gdelt import (
    ESPERA_ENTRE_TENTATIVAS_S,
    TENTATIVAS_TRANSPORTE,
    ArtigoBusca,
    ResultadoBusca,
)
from synditracker.discover.traducao import para_busca_simples

BASE_URL = "https://www.bing.com/news/search"
TIMEOUT_S = 30.0

# ISO 639-1 -> mercado do Bing. Verificado ao vivo em 2026-08-26, um por um: `zh-CN`
# devolve SEMPRE 0 itens (mercado restrito), enquanto `zh-TW` devolve 12 — daí o chinês
# apontar para Taiwan. O gazetteer traz simplificado E tradicional (罢工 e 罷工) desde a
# onda 2.1, então o Tier 0-D casa o que vier.
MERCADO: dict[str, str] = {
    "ar": "ar-SA",  # verificado: n=7
    "bn": "bn-BD",  # verificado: n=1
    "de": "de-DE",  # verificado: n=8
    "en": "en-US",  # verificado: n=8
    "es": "es-ES",  # verificado: n=10
    "fr": "fr-FR",  # verificado: n=11
    "hi": "hi-IN",  # verificado: n=6
    "id": "id-ID",  # verificado: n=10
    "it": "it-IT",  # verificado: n=7
    "pt": "pt-BR",  # verificado: n=10
    "zh": "zh-TW",  # verificado: n=12 (zh-CN devolve 0)
}

# Teto de alternativas expandidas por grupo `OR`. Segura o custo quando um template
# cresce: um braço vira no máximo este número de requisições ao Bing.
MAX_ALTERNATIVAS = 6

_GRUPO_OR = re.compile(r"\(([^()]*\sOR\s[^()]*)\)")


def expandir_or(consulta: str) -> list[str]:
    """Um grupo `(a OR b OR c)` vira TRÊS consultas, em vez de uma com `OR`.

    Não é preferência de estilo — é correção. Medido em 2026-08-26 contra o RSS real:

        pt-BR   'sindicato greve'                ->  9 resultados
        pt-BR   'sindicato (greve OR zzqqxx)'    ->  0     <- o OR zera a consulta
        pt-PT   'sindicato (greve OR boicote)'   ->  6
        es/fr/de/en  mesma consulta com OR       ->  3 / 12 / 10 / 11

    Ou seja: o `OR` do Bing News funciona em quase todo mercado e falha justamente em
    `pt-BR` — a vertical principal deste projeto. Como quase todo template de
    `consultas.yaml` usa grupo `OR`, os braços em português voltariam vazios em silêncio.

    Expandir resolve para TODO mercado sem precisar de exceção por idioma, e é
    semanticamente exato: `X (a OR b)` é a união de `X a` e `X b`. Custa N requisições
    por braço, o que é aceitável — o Bing responde em ~0,4 s.

    Só o PRIMEIRO grupo é expandido. Nenhum template de `consultas.yaml` tem dois, e
    produto cartesiano entre grupos explodiria o número de requisições.
    """
    achado = _GRUPO_OR.search(consulta)
    if not achado:
        return [consulta]
    alternativas = [
        parte.strip() for parte in re.split(r"\sOR\s", achado.group(1)) if parte.strip()
    ][:MAX_ALTERNATIVAS]
    if not alternativas:
        return [consulta]
    inicio, fim = achado.span()
    return [
        _ESPACOS_EXTRA.sub(" ", f"{consulta[:inicio]}{alt}{consulta[fim:]}").strip()
        for alt in alternativas
    ]


_ESPACOS_EXTRA = re.compile(r"\s{2,}")


def url_real(link: str) -> str:
    """O `<link>` do RSS do Bing é um redirect `apiclick.aspx` com a URL verdadeira no
    parâmetro `url=`. Extrair dali evita uma requisição por item só para resolver o
    redirect — e evita registrar `bing.com` como domínio da fonte, que envenenaria a
    fronteira e a reputação de domínio."""
    partes = urlsplit(link)
    if "bing.com" not in (partes.hostname or ""):
        return link
    alvo = parse_qs(partes.query).get("url")
    return alvo[0] if alvo and alvo[0] else link


class BingNews:
    nome = "bing"

    def __init__(self, *, client: httpx.Client | None = None, timeout: float = TIMEOUT_S) -> None:
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=True)
        self._client_proprio = client is None

    def close(self) -> None:
        if self._client_proprio:
            self._client.close()

    def buscar(
        self,
        consulta: str,
        *,
        idioma: str | None = None,
        maxrecords: int = 75,
        timespan: str = "7d",
    ) -> ResultadoBusca:
        del timespan  # o RSS do Bing não expõe janela temporal — ver docstring do módulo
        texto, _pais = para_busca_simples(consulta)
        if not texto:
            return ResultadoBusca(status="erro", erro="consulta vazia depois da tradução")

        mercado = MERCADO.get((idioma or "").strip().lower())
        # Uma requisição por alternativa do grupo `OR` — ver `expandir_or` para a medição
        # que obrigou a isso. União dos resultados, deduplicada por URL.
        encontrados: dict[str, ArtigoBusca] = {}
        algum_ok = False
        ultimo_erro: str | None = None

        for variante in expandir_or(texto):
            if len(encontrados) >= maxrecords:
                break
            params = {"q": variante, "format": "RSS"}
            if mercado:
                params["mkt"] = mercado

            try:
                resp = self._get_com_retry(params)
            except httpx.HTTPError as exc:
                ultimo_erro = str(exc)
                continue

            if resp.status_code == 429:
                # Curto-circuito: 429 é o servidor pedindo para parar, e continuar
                # batendo nas outras alternativas é exatamente o que não se deve fazer.
                return ResultadoBusca(status="429", erro="rate limit do Bing")
            if resp.is_error:
                ultimo_erro = f"HTTP {resp.status_code}"
                continue

            algum_ok = True
            for entrada in feedparser.parse(resp.content).entries:
                link = entrada.get("link")
                if not link:
                    continue
                url = url_real(str(link))
                if url in encontrados:
                    continue
                encontrados[url] = ArtigoBusca(
                    url=url,
                    titulo=entrada.get("title"),
                    idioma=idioma,
                    pais_fonte=None,  # o Bing dá o veículo (`News:Source`), não o país
                    publicado_em=entrada.get("published"),
                )

        if not algum_ok:
            return ResultadoBusca(status="erro", erro=ultimo_erro or "nenhuma variante respondeu")
        return ResultadoBusca(status="ok", artigos=tuple(encontrados.values())[:maxrecords])

    def _get_com_retry(self, params: dict[str, str]) -> httpx.Response:
        """Mesma política de `gdelt.GdeltDoc._get_com_retry`: retenta erro de transporte,
        nunca 429."""
        ultimo: httpx.HTTPError | None = None
        for tentativa in range(TENTATIVAS_TRANSPORTE):
            try:
                return self._client.get(BASE_URL, params=params)
            except httpx.TransportError as exc:
                ultimo = exc
                if tentativa + 1 < TENTATIVAS_TRANSPORTE:
                    time.sleep(ESPERA_ENTRE_TENTATIVAS_S * (tentativa + 1))
        assert ultimo is not None
        raise ultimo
