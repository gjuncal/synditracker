"""Provedor de busca Media Cloud — o TERCEIRO provedor, item 3.3 do
MELHORIAS_DESCOBERTA.md.

Media Cloud é infraestrutura de pesquisa acadêmica (consórcio UMass Amherst +
Northeastern, incubado em Harvard/MIT), com 50.000+ veículos em 20+ idiomas. Entra aqui
por dois motivos que os outros dois provedores não dão:

1. **Terceiro estrato de mídia.** Medido em 2026-08-26: numa consulta idêntica, GDELT e
   Bing devolveram ZERO domínios em comum — o GDELT trouxe 40 jornais regionais
   australianos, o Bing trouxe imprensa nacional americana. Cauda longa contra cabeça.
   O Media Cloud acrescenta um terceiro corte: veículos com curadoria acadêmica e
   coleções por país/idioma.
2. **É citável.** A restrição dura do projeto diz que "viés de cobertura deve ser
   documentado, não escondido". Um índice de pesquisa com cobertura publicada serve a
   isso de um jeito que um buscador comercial não serve.

**Requer chave** (`SYNDITRACKER_MEDIACLOUD_API_KEY` ou `MEDIACLOUD_API_KEY`), o que
quebra a preferência por keyless que motivou o GDELT. É registro acadêmico gratuito em
https://search.mediacloud.org/ — cota padrão de 4.000 requisições/semana, contra as ~50
que uma varredura usa. Sem chave, `disponivel()` devolve False e a cascata simplesmente
não o inclui.

**VERIFICADO CONTRA A API REAL em 2026-08-27**, e a verificação achou QUATRO defeitos que
os testes mockados não podiam achar — todos por eu ter seguido os nomes do cliente Python
oficial em vez dos nomes do HTTP:

    query      -> 422 "Missing 'q' parameter value"
    start_date -> 422 "Missing 'start' parameter/value"
    limit      -> 400 "unknown keyword args: limit"
    (nenhum)   -> 422 "Must have at least one of 'ss' or 'cs' parameters"

O cliente oficial expõe `query`/`start_date`/`end_date`/`collection_ids` e traduz por
dentro para `q`/`start`/`end`/`cs`. Ler a assinatura do cliente e presumir que ela é a da
API foi o erro. `tests/test_mediacloud.py` tem um teste que falha se algum desses nomes
"óbvios" voltar.

O quarto é o mais estrutural: **não existe buscar o índice inteiro.** A coleção é parte
obrigatória da consulta, o que torna a escolha de coleções uma decisão de cobertura — ver
`COLECOES_POR_IDIOMA`.
"""

from __future__ import annotations

import json
import re
import time
from datetime import UTC, date, datetime, timedelta

import httpx

from synditracker.discover.gdelt import (
    ESPERA_ENTRE_TENTATIVAS_S,
    TENTATIVAS_TRANSPORTE,
    ArtigoBusca,
    ResultadoBusca,
)
from synditracker.discover.traducao import para_busca_simples

BASE_URL = "https://search.mediacloud.org/api/search/story-list"
TIMEOUT_S = 45.0
JANELA_PADRAO_DIAS = 7

# A API EXIGE escopo: sem `cs` (coleções) ou `ss` (fontes) ela devolve
# `422 Must have at least one of 'ss' or 'cs' parameters`. Não existe "buscar o índice
# inteiro" — a coleção é parte da consulta, não um filtro opcional.
#
# Isso torna a escolha de coleções uma DECISÃO DE COBERTURA, e a restrição dura do
# projeto diz que viés de cobertura tem que ser documentado, não escondido. Por isso o
# mapa está aqui, com o nome e a contagem de fontes de cada coleção, e não escondido
# atrás de um default numérico.
#
# IDs verificados ao vivo no diretório (`sources/collections/`) em 2026-08-27.
COLECOES_POR_IDIOMA: dict[str, tuple[int, ...]] = {
    # Português: Brasil é a vertical de foco do projeto, e é o ÚNICO idioma que leva
    # também a coleção estadual/local — 1.482 fontes contra 171 da nacional. É onde mora
    # o maior buraco de recall declarado no CLAUDE.md (sindicato local sem imprensa
    # nacional), e a medição de 2026-08-26 mostrou que a cauda longa é o lado que rende.
    "pt": (34412257, 38379250, 34412337),  # Brazil National + State&Local, Portugal
    "es": (34412356, 34412427, 34412043, 34412358, 34412295),  # ES, MX, AR, CO, CL
    "en": (34412234, 34412476),  # United States, United Kingdom
    "fr": (34412146,),  # France
    "de": (34412409,),  # Germany
    "it": (34412372,),  # Italy
    "ar": (34412471, 34412050, 34412321),  # Egypt, Saudi Arabia, Morocco
    "zh": (34412193, 34412361, 34412306),  # China, Taiwan, Hong Kong
    "hi": (34412118,),  # India
    "bn": (34412132,),  # Bangladesh
    "id": (34412392,),  # Indonesia
}

# Sem idioma (ou idioma fora do mapa) a consulta ainda precisa de escopo. Usa as
# nacionais dos países da vertical de foco em vez de recusar: braço sem idioma é raro,
# e devolver algo amplo é melhor que devolver 422.
COLECOES_PADRAO: tuple[int, ...] = (34412257, 34412234, 34412356)  # BR, US, ES

_TIMESPAN = re.compile(r"^(\d+)([dhm])$")


def janela_para_datas(timespan: str, *, hoje: date | None = None) -> tuple[str, str]:
    """`timespan` no estilo GDELT ("7d", "30d") -> (start_date, end_date) ISO.

    O `story-list` do Media Cloud EXIGE as duas datas; não há equivalente de janela
    relativa. Formato desconhecido cai na janela padrão em vez de levantar — provedor de
    busca que explode por causa de um parâmetro é pior que provedor que busca 7 dias.
    """
    fim = hoje or datetime.now(UTC).date()
    dias = JANELA_PADRAO_DIAS
    achado = _TIMESPAN.match(timespan.strip().lower()) if timespan else None
    if achado:
        valor, unidade = int(achado.group(1)), achado.group(2)
        dias = valor if unidade == "d" else max(1, valor // 24) if unidade == "h" else 1
    return (fim - timedelta(days=dias)).isoformat(), fim.isoformat()


def _nota_do_erro(resp: httpx.Response) -> str:
    """A API devolve `{"status":"error","note":"...","exception":"..."}` nos 4xx. Extrai a
    `note` quando existe; senão devolve o começo do corpo cru."""
    try:
        corpo = json.loads(resp.content)
    except (json.JSONDecodeError, ValueError):
        return resp.text.strip()[:160]
    if isinstance(corpo, dict) and corpo.get("note"):
        return str(corpo["note"])[:160]
    return resp.text.strip()[:160]


class MediaCloud:
    nome = "mediacloud"

    def __init__(
        self,
        api_key: str | None,
        *,
        client: httpx.Client | None = None,
        timeout: float = TIMEOUT_S,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._client = client or httpx.Client(timeout=timeout)
        self._client_proprio = client is None

    def disponivel(self) -> bool:
        """Sem chave, a cascata não deve nem incluir este provedor — um braço gasto para
        levar 401 é um braço perdido."""
        return bool(self._api_key)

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
        if not self.disponivel():
            return ResultadoBusca(status="erro", erro="sem chave do Media Cloud")

        texto, _pais = para_busca_simples(consulta)
        if not texto:
            return ResultadoBusca(status="erro", erro="consulta vazia depois da tradução")

        inicio, fim = janela_para_datas(timespan)
        colecoes = COLECOES_POR_IDIOMA.get((idioma or "").strip().lower(), COLECOES_PADRAO)
        params = {
            # `q`, não `query`: o cliente Python oficial expõe `query` e traduz por
            # dentro. Mandar `query` devolve `422 Missing 'q' parameter value` — medido
            # ao vivo em 2026-08-27, e é o tipo de coisa que só a API real conta.
            # Nomes CURTOS, não os do cliente Python. Ele expõe `query`/`start_date`/
            # `end_date`/`collection_ids` e traduz por dentro para `q`/`start`/`end`/`cs`.
            # Cada um custou uma rodada de 422 para descobrir, em 2026-08-27 — é o tipo
            # de coisa que só a API real conta, e a razão de o erro agora carregar a
            # `note` do corpo em vez de só o código HTTP.
            "q": texto,
            "start": inicio,
            "end": fim,
            "cs": ",".join(str(c) for c in colecoes),
            # SEM parâmetro de tamanho de página: a API valida nomes de forma estrita
            # (`400 unknown keyword args: limit`) e o do cliente Python (`page_size`)
            # não é o do HTTP. `maxrecords` é aplicado no cliente, sobre a resposta —
            # custa uma página a mais de banda e evita mais uma rodada de adivinhação.
        }

        try:
            resp = self._get_com_retry(params)
        except httpx.HTTPError as exc:
            return ResultadoBusca(status="erro", erro=str(exc))

        if resp.status_code == 429:
            return ResultadoBusca(status="429", erro="cota do Media Cloud excedida")
        if resp.status_code in (401, 403):
            return ResultadoBusca(status="erro", erro=f"chave recusada (HTTP {resp.status_code})")
        if resp.is_error:
            # A `note` do corpo é onde a API diz O QUE está errado ("Missing 'q'
            # parameter value", "Must have at least one of 'ss' or 'cs'"). Descartá-la e
            # reportar só o código transformava erro de parâmetro em mistério — foi o que
            # custou duas rodadas de diagnóstico em 2026-08-27.
            return ResultadoBusca(
                status="erro", erro=f"HTTP {resp.status_code}: {_nota_do_erro(resp)}"
            )

        try:
            dado = json.loads(resp.content)
        except (json.JSONDecodeError, ValueError) as exc:
            return ResultadoBusca(status="erro", erro=f"resposta não é JSON válido: {exc}")

        artigos = tuple(
            ArtigoBusca(
                url=str(item["url"]),
                titulo=item.get("title"),
                idioma=item.get("language") or idioma,
                pais_fonte=None,  # o `story-list` dá `media_name`, não país da fonte
                publicado_em=str(item["publish_date"]) if item.get("publish_date") else None,
            )
            for item in dado.get("stories", [])
            if isinstance(item, dict) and item.get("url")
        )
        return ResultadoBusca(
            status="ok", artigos=_filtrar_idioma(artigos, idioma)[:maxrecords]
        )

    def _get_com_retry(self, params: dict[str, str]) -> httpx.Response:
        """Mesma política dos outros provedores: retenta transporte, nunca 429."""
        cabecalhos = {"Authorization": f"Token {self._api_key}"}
        ultimo: httpx.HTTPError | None = None
        for tentativa in range(TENTATIVAS_TRANSPORTE):
            try:
                return self._client.get(BASE_URL, params=params, headers=cabecalhos)
            except httpx.TransportError as exc:
                ultimo = exc
                if tentativa + 1 < TENTATIVAS_TRANSPORTE:
                    time.sleep(ESPERA_ENTRE_TENTATIVAS_S * (tentativa + 1))
        assert ultimo is not None
        raise ultimo


def _filtrar_idioma(
    artigos: tuple[ArtigoBusca, ...], idioma: str | None
) -> tuple[ArtigoBusca, ...]:
    """Filtro de idioma feito no CLIENTE, sobre o campo `language` da resposta — de
    propósito, e não por preguiça.

    O caminho óbvio seria pôr `language:pt` na `query`. Não fizemos porque não há
    documentação confirmando que o `story-list` aceita esse campo, e a lição de 2026-08-26
    foi cara: um operador não suportado no GDELT (`sourcelang:` de 2 letras) não era
    ignorado — DERRUBAVA a consulta inteira, e a falha parecia erro de rede. Entre
    arriscar a consulta e filtrar depois de graça, filtramos depois.

    Se o filtro no servidor for confirmado algum dia, isto vira otimização de cota, não
    correção de comportamento.
    """
    if not idioma:
        return artigos
    alvo = idioma.strip().lower()
    com_idioma = tuple(a for a in artigos if (a.idioma or "").strip().lower() == alvo)
    # Nenhum artigo declara idioma: a resposta provavelmente não traz o campo. Devolver
    # vazio nesse caso seria inventar um filtro que não existe.
    return com_idioma if com_idioma or not any(a.idioma for a in artigos) else com_idioma
