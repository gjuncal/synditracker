"""Provedor de busca GDELT DOC 2.0 — modalidade Consulta. IMPLEMENTACAO_DESCOBERTA.md §5.6.

Verificado ao vivo em 2026-08-05 (PRECOLETA.md §3.1): responde JSON sem chave, e
`sourcelang:` funciona de verdade (multilíngue). Dois achados viram requisito aqui:

1. **Janela rolante de 3 meses** no DOC API — serve varredura semanal, NÃO serve
   backfill histórico (`JANELA_MAX_DIAS` documenta o teto, não impõe — quem chama
   decide `timespan`).
2. **Rate limit real, não documentado** — HTTP 429 recebido ao vivo nesta sessão.
   `buscar()` NUNCA faz retry em 429: devolve `status="429"` e quem chama
   (discover/sweep.py) decide o backoff. Bater mais forte é o comportamento errado.
   Erro de TRANSPORTE é caso distinto e tem retry — ver `_get_com_retry`.

Reverificação de 2026-08-26 corrigiu dois erros que tornavam este módulo inútil na
prática, e que passaram despercebidos porque `sweep` nunca rodou em produção:

3. **`sourcelang:` exige código de 3 letras.** O projeto mandava o ISO 639-1 de 2 letras
   que usa em toda a config; a API RECUSA com "Invalid/Unsupported Language." e derruba
   a consulta inteira. Ver `IDIOMA_GDELT`.
4. **Parêntese só é válido em volta de lista com OR.** `(theme:STRIKE)` é recusado com
   "Parentheses may only be used around OR'd statements." — era a sintaxe do template
   `greve_total` em consultas.yaml, o de maior cobertura de idioma.

GDELT já está no DESIGN.md §2 como "não reinventar" (CAMEO 143 = conduct strike or
boycott). `ProvedorBusca` existe para que um segundo provedor (busca paga) possa entrar
depois sem mudar quem chama.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

BASE_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
JANELA_MAX_DIAS = 90
MAXRECORDS_TETO = 250

# Timeout de CONEXÃO separado do de leitura, e generoso, porque o handshake TLS deste
# host é lento de um jeito que o timeout único de 20 s anterior não tolerava: medido em
# 2026-08-26, três conexões HTTPS a `api.gdeltproject.org` levaram 51,7 s, 36,1 s e
# 23,6 s — enquanto `https://www.gdeltproject.org/` respondia em 0,5 s e o mesmo
# endpoint em HTTP puro em 0,7 s. Ou seja: não é a rede em geral nem o servidor em
# geral, é o handshake deste host específico.
#
# Com 20 s todo braço de consulta morria com `status="erro"` e
# "_ssl.c:993: The handshake operation timed out" — indistinguível de fonte fora do ar.
#
# NÃO trocamos para HTTP (que é rápido): a consulta seguiria em claro, e a decisão de
# abrir mão de TLS é do usuário, não desta correção. Varredura é trabalho em lote —
# esperar o handshake custa menos que perder o braço.
TIMEOUT_CONEXAO_S = 75.0
TIMEOUT_LEITURA_S = 30.0

# Retry de transporte (nunca de 429 — ver `_get_com_retry`). Espera linear e curta: o
# objetivo é atravessar um soluço de conexão, não insistir com um servidor que reclamou.
TENTATIVAS_TRANSPORTE = 3
ESPERA_ENTRE_TENTATIVAS_S = 2.0

# ISO 639-1 (o que TODA a config do projeto usa — `documento.idioma`, `fonte.idioma`,
# `consultas.yaml`, o gazetteer) -> o código de 3 letras que o `sourcelang:` do GDELT
# exige. A doc do DOC 2.0 diz: "Search for 'sourcelang:spanish' ... You can also specify
# its three-character language code" — duas letras não aparece.
#
# Isto NÃO é detalhe de estilo: medido ao vivo em 2026-08-26, o código de 2 letras que o
# projeto vinha mandando é RECUSADO com "Invalid/Unsupported Language." e derruba a
# consulta inteira, devolvendo texto no lugar de JSON. Como `buscar` sempre anexava
# `sourcelang:<2 letras>`, a modalidade de Consulta da varredura NUNCA funcionou — e
# ninguém viu porque `sweep` nunca chegou a rodar em produção.
#
# Cada linha abaixo foi verificada contra a API real, não copiada de uma tabela ISO. A
# variante importa: `ger` (639-2/B para alemão) é RECUSADO, `deu` (639-2/T) é aceito.
IDIOMA_GDELT: dict[str, str] = {
    "ar": "ara",  # verificado: n=20, todos Arabic
    "bn": "ben",  # verificado: n=20, todos Bengali
    "de": "deu",  # verificado aceito; `ger` recusado como Invalid/Unsupported
    "en": "eng",  # verificado: n=20, todos English
    "es": "spa",  # verificado: n=20, todos Spanish
    "fr": "fra",  # verificado: n=20, todos French
    "hi": "hin",  # verificado: n=20, todos Hindi
    "id": "ind",  # verificado: n=5, todos Indonesian
    "it": "ita",  # verificado: n=20, todos Italian
    "pt": "por",  # verificado: n=20, todos Portuguese
    "zh": "zho",  # verificado: n=20, todos Chinese
}


def sourcelang_para(idioma: str | None) -> str | None:
    """Código de `sourcelang:` para um ISO 639-1, ou None quando não há mapeamento.

    None faz quem chama OMITIR o filtro de idioma. É deliberado: consulta sem filtro
    devolve demais, consulta com código inválido não devolve nada e ainda queima o braço
    — e a diferença entre as duas é a diferença entre recall sujo e recall zero. Um
    idioma sem mapeamento é erro de config, e é a suíte que tem que gritar (ver
    `tests/test_gdelt.py`), não a varredura em execução.
    """
    if not idioma:
        return None
    return IDIOMA_GDELT.get(idioma.strip().lower())


@dataclass(frozen=True)
class ArtigoBusca:
    url: str
    titulo: str | None
    idioma: str | None
    pais_fonte: str | None
    publicado_em: str | None


@dataclass(frozen=True)
class ResultadoBusca:
    status: str  # "ok" | "429" | "erro"
    artigos: tuple[ArtigoBusca, ...] = ()
    erro: str | None = None


class ProvedorBusca(Protocol):
    @property
    def nome(self) -> str: ...

    def buscar(
        self,
        consulta: str,
        *,
        idioma: str | None = None,
        maxrecords: int = 75,
        timespan: str = "7d",
    ) -> ResultadoBusca: ...


class GdeltDoc:
    nome = "gdelt"

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        timeout: float = TIMEOUT_LEITURA_S,
        timeout_conexao: float = TIMEOUT_CONEXAO_S,
    ) -> None:
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(
                connect=timeout_conexao, read=timeout, write=timeout, pool=timeout
            )
        )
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
        codigo = sourcelang_para(idioma)
        query = f"{consulta} sourcelang:{codigo}" if codigo else consulta
        params = {
            "query": query,
            "mode": "artlist",
            "maxrecords": str(min(maxrecords, MAXRECORDS_TETO)),
            "format": "json",
            "timespan": timespan,
        }
        try:
            resp = self._get_com_retry(params)
        except httpx.HTTPError as exc:
            return ResultadoBusca(status="erro", erro=str(exc))

        if resp.status_code == 429:
            return ResultadoBusca(status="429", erro="rate limit do GDELT (não documentado)")
        if resp.is_error:
            return ResultadoBusca(status="erro", erro=f"HTTP {resp.status_code}")

        try:
            dado = json.loads(resp.content)
        except (json.JSONDecodeError, ValueError) as exc:
            return ResultadoBusca(status="erro", erro=f"resposta não é JSON válido: {exc}")

        artigos = tuple(
            ArtigoBusca(
                url=str(item["url"]),
                titulo=item.get("title"),
                idioma=item.get("language"),
                pais_fonte=item.get("sourcecountry"),
                publicado_em=item.get("seendate"),
            )
            for item in dado.get("articles", [])
            if isinstance(item, dict) and item.get("url")
        )
        return ResultadoBusca(status="ok", artigos=artigos)

    def _get_com_retry(self, params: dict[str, str]) -> httpx.Response:
        """Retry SÓ em erro de transporte, nunca em 429.

        A distinção é a regra do PRECOLETA.md §11: 429 significa "o servidor pediu para
        você parar", e insistir é o comportamento errado — quem trata isso é o backoff
        da fronteira, um nível acima. Erro de transporte é outra coisa: a conexão nem
        chegou a acontecer.

        Que essa distinção importa aqui foi medido em 2026-08-26: a conectividade TCP a
        este host oscila de 0,2 s a 15,2 s e às vezes estoura de vez (WinError 10060 aos
        21 s, o limite do próprio SO, antes de qualquer timeout nosso). Sem retry, um
        soluço de rede queima o braço da fronteira e a varredura registra "erro" —
        indistinguível de fonte fora do ar. `ingest/fetch.py` já aplica exatamente esta
        política; o cliente do GDELT era o único caminho de rede do projeto sem ela.
        """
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
