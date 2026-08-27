"""Provedor Media Cloud — o terceiro da cascata, item 3.3 do MELHORIAS_DESCOBERTA.md.

Os testes usam HTTP mockado, mas os NOMES DE PARÂMETRO que eles verificam vieram da API
real (2026-08-27), não da assinatura do cliente Python — que é onde estava o erro. A
primeira versão deste módulo usava `query`/`start_date`/`limit`, os nomes amigáveis do
cliente, e a API devolveu 422/400 em cada um deles até sobrar `q`/`start`/`end`/`cs`.

`test_manda_os_parametros_curtos_que_a_api_exige` é o guarda dessa lição: ele falha se
algum nome "óbvio" do cliente voltar ao código.
"""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from synditracker.discover.mediacloud import (
    BASE_URL,
    COLECOES_PADRAO,
    COLECOES_POR_IDIOMA,
    MediaCloud,
    janela_para_datas,
)

RESPOSTA = {
    "stories": [
        {
            "id": 1,
            "url": "https://g1.globo.com/greve-bancarios",
            "title": "Greve dos bancarios",
            "language": "pt",
            "media_name": "G1",
            "publish_date": "2026-08-20",
        },
        {
            "id": 2,
            "url": "https://elpais.com/huelga",
            "title": "Huelga general",
            "language": "es",
            "media_name": "El Pais",
            "publish_date": "2026-08-21",
        },
        {"id": 3, "title": "sem url", "language": "pt"},
    ],
    "pagination_token": None,
}


class TestDisponibilidade:
    def test_sem_chave_nao_esta_disponivel(self) -> None:
        """A cascata não deve nem incluir o provedor — braço gasto para levar 401 é braço
        perdido."""
        assert MediaCloud(None).disponivel() is False
        assert MediaCloud("").disponivel() is False
        assert MediaCloud("   ").disponivel() is False

    def test_com_chave_esta_disponivel(self) -> None:
        assert MediaCloud("abc123").disponivel() is True

    def test_buscar_sem_chave_falha_sem_tocar_a_rede(self, respx_mock: object) -> None:
        r = MediaCloud(None).buscar("greve")
        assert r.status == "erro"
        assert "chave" in (r.erro or "")


class TestJanelaParaDatas:
    def test_converte_dias(self) -> None:
        inicio, fim = janela_para_datas("7d", hoje=date(2026, 8, 26))
        assert (inicio, fim) == ("2026-08-19", "2026-08-26")

    def test_converte_horas_para_dias(self) -> None:
        inicio, fim = janela_para_datas("48h", hoje=date(2026, 8, 26))
        assert (inicio, fim) == ("2026-08-24", "2026-08-26")

    def test_formato_desconhecido_cai_no_padrao_sem_levantar(self) -> None:
        """Provedor de busca que explode por causa de um parâmetro é pior que provedor
        que busca a janela padrão."""
        inicio, fim = janela_para_datas("semana passada", hoje=date(2026, 8, 26))
        assert (inicio, fim) == ("2026-08-19", "2026-08-26")

    def test_vazio_tambem_cai_no_padrao(self) -> None:
        assert janela_para_datas("", hoje=date(2026, 8, 26))[0] == "2026-08-19"


class TestBuscar:
    def test_manda_a_chave_no_cabecalho_authorization(self, respx_mock: object) -> None:
        rota = respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("segredo123")
        provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert rota.calls.last.request.headers["Authorization"] == "Token segredo123"

    def test_traduz_a_consulta_do_gdelt(self, respx_mock: object) -> None:
        rota = respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        provedor.buscar('theme:STRIKE repeat2:"sindicato" sourcecountry:BR', idioma="pt")
        provedor.close()
        assert rota.calls.last.request.url.params["q"] == '"sindicato"'

    def test_manda_os_parametros_curtos_que_a_api_exige(self, respx_mock: object) -> None:
        """Os nomes são CURTOS, não os do cliente Python. Cada um custou uma rodada de
        422 contra a API real em 2026-08-27: `query` -> `Missing 'q'`,
        `start_date` -> `Missing 'start'`, `page_size`/`limit` ->
        `400 unknown keyword args`. Este teste é o que impede a regressão para os nomes
        "óbvios" do cliente."""
        rota = respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        provedor.buscar("greve", idioma="pt", timespan="30d")
        provedor.close()
        params = rota.calls.last.request.url.params
        assert params["q"] and params["start"] and params["end"] and params["cs"]
        for proibido in ("query", "start_date", "end_date", "collection_ids", "limit", "page_size"):
            assert proibido not in params, f"nome do cliente Python vazou: {proibido}"

    def test_manda_colecoes_do_idioma(self, respx_mock: object) -> None:
        """A API RECUSA busca sem escopo (`422 Must have at least one of 'ss' or 'cs'`).
        Não existe "varrer o índice inteiro" — a coleção é parte da consulta."""
        rota = respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        provedor.buscar("greve", idioma="pt")
        provedor.close()
        enviadas = {int(x) for x in rota.calls.last.request.url.params["cs"].split(",")}
        assert enviadas == set(COLECOES_POR_IDIOMA["pt"])

    def test_idioma_sem_colecao_usa_o_padrao(self, respx_mock: object) -> None:
        rota = respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        provedor.buscar("greve", idioma="xx")
        provedor.close()
        enviadas = {int(x) for x in rota.calls.last.request.url.params["cs"].split(",")}
        assert enviadas == set(COLECOES_PADRAO)

    def test_erro_carrega_a_nota_da_api(self, respx_mock: object) -> None:
        """Descartar a `note` do corpo transformava erro de parâmetro em mistério — foi o
        que custou duas rodadas de diagnóstico."""
        respx_mock.get(BASE_URL).mock(
            return_value=httpx.Response(422, json={"status": "error", "note": "Missing 'q'"})
        )
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert r.status == "erro"
        assert "Missing 'q'" in (r.erro or "")

    def test_descarta_item_sem_url(self, respx_mock: object) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert all(a.url for a in r.artigos)
        assert len(r.artigos) == 2

    def test_filtra_idioma_no_cliente(self, respx_mock: object) -> None:
        """Filtro no CLIENTE de propósito: não há documentação confirmando que o
        `story-list` aceita `language:` na query, e a lição do `sourcelang:` de 2 letras
        do GDELT é que operador não suportado DERRUBA a consulta em vez de ser ignorado."""
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert [a.url for a in r.artigos] == ["https://g1.globo.com/greve-bancarios"]

    def test_sem_idioma_devolve_tudo(self, respx_mock: object) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=RESPOSTA))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert len(r.artigos) == 2

    def test_resposta_sem_campo_de_idioma_nao_e_filtrada_a_zero(
        self, respx_mock: object
    ) -> None:
        """Se a API não trouxer `language`, devolver vazio seria inventar um filtro que
        não existe."""
        sem_idioma = {"stories": [{"url": "https://x.invalid/a", "title": "t"}]}
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, json=sem_idioma))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve", idioma="pt")
        provedor.close()
        assert len(r.artigos) == 1

    @pytest.mark.parametrize(("codigo", "esperado"), [(401, "erro"), (403, "erro"), (429, "429")])
    def test_status_de_erro_viram_status_proprios(
        self, respx_mock: object, codigo: int, esperado: str
    ) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(codigo))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert r.status == esperado

    def test_chave_recusada_diz_isso_na_mensagem(self, respx_mock: object) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(401))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert "chave" in (r.erro or "")

    def test_falha_de_rede_nao_derruba(self, respx_mock: object) -> None:
        respx_mock.get(BASE_URL).mock(side_effect=httpx.ConnectError("sem rede"))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert r.status == "erro"
        assert r.artigos == ()

    def test_resposta_nao_json_nao_derruba(self, respx_mock: object) -> None:
        respx_mock.get(BASE_URL).mock(return_value=httpx.Response(200, content=b"<html>"))
        provedor = MediaCloud("k")
        r = provedor.buscar("greve")
        provedor.close()
        assert r.status == "erro"


class TestCascataPadrao:
    def test_sem_chave_a_cascata_tem_dois_provedores(self) -> None:
        from synditracker.discover.sweep import provedores_padrao

        provedores = provedores_padrao(None)
        nomes = [p.nome for p in provedores]
        for p in provedores:
            fechar = getattr(p, "close", None)
            if callable(fechar):
                fechar()
        assert nomes == ["gdelt", "bing"]

    def test_com_chave_o_mediacloud_entra_no_meio(self) -> None:
        """Ordem tem razão: GDELT primeiro pela semântica rica e pela cauda longa,
        Media Cloud no meio pela curadoria, Bing por último porque é endpoint não
        documentado de uma empresa que aposentou suas APIs de busca."""
        from synditracker.discover.sweep import provedores_padrao

        provedores = provedores_padrao("chave")
        nomes = [p.nome for p in provedores]
        for p in provedores:
            fechar = getattr(p, "close", None)
            if callable(fechar):
                fechar()
        assert nomes == ["gdelt", "mediacloud", "bing"]
