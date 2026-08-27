"""Provedor Bing News (RSS) — o segundo provedor de busca, item 3.3 do
MELHORIAS_DESCOBERTA.md.

Escolhido por eliminação verificada, não por preferência: `news.google.com/robots.txt`
PROÍBE `/rss/` (`can_fetch` = False para o nosso UA e para `*`, medido em 2026-08-26),
e `www.bing.com/robots.txt` permite `/news/search`. Um provedor de busca não é exceção
à política de robots do próprio projeto.
"""

from __future__ import annotations

import httpx
import pytest

from synditracker.discover.bing import (
    MAX_ALTERNATIVAS,
    MERCADO,
    BingNews,
    expandir_or,
    url_real,
)
from synditracker.discover.traducao import para_busca_simples as traduzir_consulta

RSS_EXEMPLO = b"""<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:News="https://www.bing.com:News">
<channel><title>sindicato greve</title>
<item>
  <title>Greve dos bancarios fecha agencias</title>
  <link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;aid=&amp;tid=abc&amp;url=https%3a%2f%2fg1.globo.com%2fsp%2fgreve-bancarios%2f&amp;c=123&amp;mkt=pt-br</link>
  <description>Agencias fechadas no interior.</description>
  <pubDate>Tue, 25 Aug 2026 16:59:00 GMT</pubDate>
  <News:Source>G1</News:Source>
</item>
<item>
  <title>Sindicato convoca assembleia</title>
  <link>https://exemplo.org/direto</link>
  <pubDate>Mon, 24 Aug 2026 10:00:00 GMT</pubDate>
</item>
</channel></rss>"""


class TestTraduzirConsulta:
    """A sintaxe do GDELT não é a do Bing. A tradução tem PERDA e ela é declarada —
    fallback que degrada em silêncio é pior que fallback ausente."""

    def test_tira_prefixo_de_frase_e_mantem_as_aspas(self) -> None:
        texto, _ = traduzir_consulta('repeat2:"sindicato" (boicote OR boycott)')
        assert texto == '"sindicato" (boicote OR boycott)'

    def test_tira_near_tambem(self) -> None:
        texto, _ = traduzir_consulta('("Contact Point" OR "Kontaktstelle") near20:"union"')
        assert texto == '("Contact Point" OR "Kontaktstelle") "union"'

    def test_extrai_o_pais_e_remove_do_texto(self) -> None:
        texto, pais = traduzir_consulta('repeat2:"sindicato" sourcecountry:BR')
        assert pais == "BR"
        assert "sourcecountry" not in texto

    def test_descarta_theme_por_nao_haver_equivalente(self) -> None:
        """`theme:` é taxonomia semântica do GDELT. Sem equivalente, a consulta fica mais
        larga — o Tier 0-D e o Sorter filtram depois, e o Bing devolve ~10 itens, então o
        excesso é barato."""
        texto, _ = traduzir_consulta('theme:STRIKE repeat2:"sindicato" sourcecountry:BR')
        assert texto == '"sindicato"'

    def test_descarta_sourcelang_que_vira_mercado(self) -> None:
        texto, _ = traduzir_consulta('repeat2:"sindicato" sourcelang:por')
        assert texto == '"sindicato"'

    def test_consulta_sem_operador_passa_intacta(self) -> None:
        texto, pais = traduzir_consulta("greve geral dos bancarios")
        assert texto == "greve geral dos bancarios"
        assert pais is None


class TestUrlReal:
    def test_extrai_do_redirect_do_bing(self) -> None:
        link = (
            "http://www.bing.com/news/apiclick.aspx?ref=FexRss&tid=abc"
            "&url=https%3a%2f%2fg1.globo.com%2fsp%2fgreve%2f&c=1"
        )
        assert url_real(link) == "https://g1.globo.com/sp/greve/"

    def test_url_direta_passa_intacta(self) -> None:
        assert url_real("https://exemplo.org/noticia") == "https://exemplo.org/noticia"

    def test_redirect_sem_parametro_url_devolve_o_proprio_link(self) -> None:
        link = "http://www.bing.com/news/apiclick.aspx?ref=FexRss&tid=abc"
        assert url_real(link) == link


class TestBuscar:
    def test_parseia_itens_e_resolve_as_urls(self, respx_mock: object) -> None:
        respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(200, content=RSS_EXEMPLO)
        )
        provedor = BingNews()
        r = provedor.buscar('repeat2:"sindicato" greve', idioma="pt")
        provedor.close()

        assert r.status == "ok"
        assert [a.url for a in r.artigos] == [
            "https://g1.globo.com/sp/greve-bancarios/",
            "https://exemplo.org/direto",
        ]
        assert r.artigos[0].titulo == "Greve dos bancarios fecha agencias"
        assert r.artigos[0].idioma == "pt"

    def test_nunca_registra_bing_como_dominio_da_fonte(self, respx_mock: object) -> None:
        """Se a URL do redirect entrasse no banco, `bing.com` viraria o domínio da fonte
        e envenenaria a fronteira e a reputação de domínio."""
        respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(200, content=RSS_EXEMPLO)
        )
        provedor = BingNews()
        r = provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert all("bing.com" not in a.url for a in r.artigos)

    def test_manda_o_mercado_do_idioma(self, respx_mock: object) -> None:
        rota = respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(200, content=RSS_EXEMPLO)
        )
        provedor = BingNews()
        provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert rota.calls.last.request.url.params["mkt"] == "pt-BR"

    def test_idioma_sem_mercado_omite_o_parametro(self, respx_mock: object) -> None:
        rota = respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(200, content=RSS_EXEMPLO)
        )
        provedor = BingNews()
        provedor.buscar("greve", idioma="xx")
        provedor.close()
        assert "mkt" not in rota.calls.last.request.url.params

    def test_429_vira_status_proprio(self, respx_mock: object) -> None:
        respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(429)
        )
        provedor = BingNews()
        r = provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert r.status == "429"

    def test_falha_de_rede_nao_derruba(self, respx_mock: object) -> None:
        from synditracker.discover import bing

        respx_mock.get("https://www.bing.com/news/search").mock(
            side_effect=httpx.ConnectError("sem rede")
        )
        provedor = BingNews()
        r = provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert r.status == "erro"
        assert r.artigos == ()
        assert bing.TENTATIVAS_TRANSPORTE >= 1

    def test_consulta_que_some_na_traducao_e_recusada(self, respx_mock: object) -> None:
        """`theme:X` sozinho não sobra nada — melhor recusar do que mandar consulta vazia
        e receber o noticiário inteiro."""
        provedor = BingNews()
        r = provedor.buscar("theme:STRIKE", idioma="pt")
        provedor.close()
        assert r.status == "erro"


@pytest.mark.parametrize(
    "idioma", ["pt", "es", "en", "fr", "de", "it", "ar", "zh", "hi", "bn", "id"]
)
def test_todo_idioma_do_projeto_tem_mercado(idioma: str) -> None:
    """Mesma disciplina do `IDIOMA_GDELT`: idioma sem mercado degrada em silêncio para
    busca sem região."""
    assert idioma in MERCADO


def test_chines_aponta_para_taiwan_nao_china() -> None:
    """Medido em 2026-08-26: `zh-CN` devolve SEMPRE 0 itens (mercado restrito); `zh-TW`
    devolve 12. O gazetteer tem simplificado e tradicional desde a onda 2.1."""
    assert MERCADO["zh"] == "zh-TW"


# ══════ Expansão de grupo OR (achado ao validar, 2026-08-26) ══════
#
# Medido contra o RSS real:
#     pt-BR  'sindicato greve'              ->  9 resultados
#     pt-BR  'sindicato (greve OR zzqqxx)'  ->  0     <- o OR ZERA a consulta
#     pt-PT / es / fr / de / en, mesma forma com OR -> 6 / 3 / 12 / 10 / 11
#
# O `OR` do Bing News falha justamente em `pt-BR`, a vertical principal do projeto, e
# quase todo template de consultas.yaml usa grupo OR — os braços em português voltariam
# vazios em silêncio. Expandir resolve para todo mercado sem exceção por idioma.


class TestExpandirOr:
    def test_grupo_vira_uma_consulta_por_alternativa(self) -> None:
        assert expandir_or('"sindicato" (greve OR boicote OR paralisação)') == [
            '"sindicato" greve',
            '"sindicato" boicote',
            '"sindicato" paralisação',
        ]

    def test_grupo_no_inicio_tambem(self) -> None:
        assert expandir_or('("A" OR "B") "sindicato"') == ['"A" "sindicato"', '"B" "sindicato"']

    def test_consulta_sem_grupo_passa_intacta(self) -> None:
        assert expandir_or('"sindicato" greve') == ['"sindicato" greve']

    def test_parenteses_sem_or_nao_e_expandido(self) -> None:
        assert expandir_or('"sindicato" (greve)') == ['"sindicato" (greve)']

    def test_respeita_o_teto_de_alternativas(self) -> None:
        muitas = " OR ".join(f"t{i}" for i in range(20))
        assert len(expandir_or(f"x ({muitas})")) == MAX_ALTERNATIVAS


class TestUniaoDasVariantes:
    def _rss(self, *titulos: str) -> bytes:
        itens = "".join(
            f"<item><title>{t}</title><link>https://exemplo.org/{t}</link></item>"
            for t in titulos
        )
        return f'<?xml version="1.0"?><rss version="2.0"><channel>{itens}</channel></rss>'.encode()

    def test_une_e_deduplica_por_url(self, respx_mock: object) -> None:
        rota = respx_mock.get("https://www.bing.com/news/search").mock(
            side_effect=[
                httpx.Response(200, content=self._rss("a", "b")),
                httpx.Response(200, content=self._rss("b", "c")),
            ]
        )
        provedor = BingNews()
        r = provedor.buscar('"x" (um OR dois)', idioma="pt")
        provedor.close()
        assert rota.call_count == 2
        assert sorted(a.url for a in r.artigos) == [
            "https://exemplo.org/a",
            "https://exemplo.org/b",
            "https://exemplo.org/c",
        ]

    def test_429_curto_circuita_as_demais_variantes(self, respx_mock: object) -> None:
        """429 é o servidor pedindo para parar. Continuar batendo nas outras alternativas
        é exatamente o que não se deve fazer."""
        rota = respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(429)
        )
        provedor = BingNews()
        r = provedor.buscar('"x" (um OR dois OR tres)', idioma="pt")
        provedor.close()
        assert r.status == "429"
        assert rota.call_count == 1

    def test_uma_variante_falhando_nao_perde_as_outras(self, respx_mock: object) -> None:
        respx_mock.get("https://www.bing.com/news/search").mock(
            side_effect=[
                httpx.Response(500),
                httpx.Response(200, content=self._rss("ok1")),
            ]
        )
        provedor = BingNews()
        r = provedor.buscar('"x" (um OR dois)', idioma="pt")
        provedor.close()
        assert r.status == "ok"
        assert len(r.artigos) == 1

    def test_todas_falhando_vira_erro(self, respx_mock: object) -> None:
        respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(500)
        )
        provedor = BingNews()
        r = provedor.buscar('"x" (um OR dois)', idioma="pt")
        provedor.close()
        assert r.status == "erro"

    def test_para_ao_atingir_maxrecords(self, respx_mock: object) -> None:
        rota = respx_mock.get("https://www.bing.com/news/search").mock(
            return_value=httpx.Response(200, content=self._rss("a", "b", "c"))
        )
        provedor = BingNews()
        r = provedor.buscar('"x" (um OR dois OR tres)', idioma="pt", maxrecords=2)
        provedor.close()
        assert len(r.artigos) == 2
        assert rota.call_count == 1, "não gasta requisição depois de encher a cota"
