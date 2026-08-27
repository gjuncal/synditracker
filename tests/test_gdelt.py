"""IMPLEMENTACAO_DESCOBERTA.md §9 — o caso mais importante: 429 nunca vira retry, vira
status="429" para quem chama decidir o backoff. Comportamento observado ao vivo contra
o endpoint real do GDELT nesta sessão (2026-08-05/06), reproduzido aqui via respx."""

from __future__ import annotations

import httpx
import pytest

from synditracker.discover import gdelt
from synditracker.discover.gdelt import IDIOMA_GDELT, GdeltDoc, sourcelang_para


def test_busca_ok_parseia_artigos(respx_mock: object) -> None:
    respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(
            200,
            json={
                "articles": [
                    {
                        "url": "https://exemplo.org/greve",
                        "title": "Greve geral",
                        "language": "Portuguese",
                        "sourcecountry": "Brazil",
                        "seendate": "20260805T120000Z",
                    }
                ]
            },
        )
    )
    g = GdeltDoc()
    resultado = g.buscar('"greve" near20:"sindicato"', idioma="portuguese")
    g.close()

    assert resultado.status == "ok"
    assert len(resultado.artigos) == 1
    assert resultado.artigos[0].url == "https://exemplo.org/greve"
    assert resultado.artigos[0].pais_fonte == "Brazil"


def test_429_nao_faz_retry_e_devolve_status_429(respx_mock: object) -> None:
    rota = respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(429, text="Please limit requests to one every 5 seconds")
    )
    g = GdeltDoc()
    resultado = g.buscar('"greve"')
    g.close()

    assert resultado.status == "429"
    assert rota.call_count == 1  # nenhum retry automático


def test_outro_erro_http_vira_status_erro(respx_mock: object) -> None:
    respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(500)
    )
    g = GdeltDoc()
    resultado = g.buscar('"greve"')
    g.close()
    assert resultado.status == "erro"


def test_resposta_vazia_ou_nao_json_nao_derruba(respx_mock: object) -> None:
    """Achado ao vivo nesta sessão: o GDELT ocasionalmente devolve corpo vazio mesmo
    com status 200 — não pode virar exceção não tratada."""
    respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(200, content=b"")
    )
    g = GdeltDoc()
    resultado = g.buscar('"greve"')
    g.close()
    assert resultado.status == "erro"
    assert resultado.erro is not None


def test_falha_de_rede_nao_derruba(respx_mock: object) -> None:
    respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        side_effect=httpx.ConnectError("falhou")
    )
    g = GdeltDoc()
    resultado = g.buscar('"greve"')
    g.close()
    assert resultado.status == "erro"


def test_artigo_sem_url_e_descartado(respx_mock: object) -> None:
    respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(200, json={"articles": [{"title": "sem url"}]})
    )
    g = GdeltDoc()
    resultado = g.buscar('"greve"')
    g.close()
    assert resultado.status == "ok"
    assert resultado.artigos == ()


# ═══════ sourcelang: código de 3 letras (fechado ao vivo em 2026-08-26) ═══════
#
# O projeto mandava o ISO 639-1 de 2 letras que usa em toda a config. Medido contra a
# API real: `sourcelang:es` é RECUSADO com "Invalid/Unsupported Language." e derruba a
# consulta inteira — devolve texto no lugar de JSON. `sourcelang:spa` devolve 60 artigos,
# todos em espanhol. Como `buscar` sempre anexava o código de 2 letras, a modalidade de
# Consulta da varredura nunca funcionou; ninguém viu porque `sweep` nunca rodou.


class TestSourcelang:
    def test_traduz_iso_639_1_para_tres_letras(self) -> None:
        assert sourcelang_para("pt") == "por"
        assert sourcelang_para("es") == "spa"
        assert sourcelang_para("zh") == "zho"
        assert sourcelang_para("ar") == "ara"

    def test_variante_t_e_nao_a_b(self) -> None:
        """ISO 639-2 tem duas variantes divergentes justo nos idiomas que usamos, e o
        GDELT aceita só a /T: `ger` foi recusado ao vivo, `deu` aceito."""
        assert sourcelang_para("de") == "deu"
        assert sourcelang_para("fr") == "fra"
        assert sourcelang_para("zh") == "zho"

    def test_normaliza_entrada(self) -> None:
        assert sourcelang_para("PT") == "por"
        assert sourcelang_para(" pt ") == "por"

    def test_idioma_desconhecido_devolve_none(self) -> None:
        assert sourcelang_para("xx") is None
        assert sourcelang_para(None) is None
        assert sourcelang_para("") is None

    def test_todo_codigo_tem_tres_letras(self) -> None:
        for iso1, codigo in IDIOMA_GDELT.items():
            assert len(codigo) == 3, f"{iso1} -> {codigo}"
            assert codigo.isalpha() and codigo.islower(), f"{iso1} -> {codigo}"


def test_buscar_envia_tres_letras_nao_duas(respx_mock: object) -> None:
    rota = respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(200, json={"articles": []})
    )
    g = GdeltDoc()
    g.buscar("greve", idioma="pt")
    g.close()
    enviado = rota.calls.last.request.url.params["query"]
    assert "sourcelang:por" in enviado
    assert "sourcelang:pt" not in enviado


def test_buscar_omite_o_filtro_quando_nao_sabe_traduzir(respx_mock: object) -> None:
    """Consulta sem filtro devolve demais; consulta com código inválido não devolve nada
    E queima o braço. Entre recall sujo e recall zero, o certo é o sujo."""
    rota = respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
        return_value=httpx.Response(200, json={"articles": []})
    )
    g = GdeltDoc()
    g.buscar("greve", idioma="xx")
    g.close()
    assert "sourcelang" not in rota.calls.last.request.url.params["query"]


def test_todo_idioma_da_config_tem_traducao() -> None:
    """O guarda que faz a suíte gritar em vez da varredura: idioma novo em
    consultas.yaml ou no gazetteer sem entrada no mapa é erro de config."""
    from synditracker.discover.queries import load_consultas
    from synditracker.filter.gazetteer import load_gazetteer_descoberta
    from synditracker.settings import get_settings

    settings = get_settings()
    idiomas = {i for t in load_consultas(settings.consultas_path).templates for i in t.idiomas}
    gaz = load_gazetteer_descoberta(settings.gazetteer_descoberta_path)
    idiomas |= set(gaz.termos_genericos) | set(gaz.verbos_acao)

    sem_traducao = sorted(i for i in idiomas if sourcelang_para(i) is None)
    assert sem_traducao == [], f"idiomas sem código GDELT: {sem_traducao}"


def test_nenhum_template_usa_parenteses_fora_de_lista_or() -> None:
    """Lint de sintaxe do GDELT: "Parentheses may only be used around OR'd statements."
    `(theme:STRIKE)` — um termo só entre parênteses — derrubava a consulta inteira, e o
    template `greve_total` (6 idiomas, o da rotação de país) falhava 100% das vezes.
    Verificado ao vivo: com parênteses é recusado, sem parênteses responde."""
    import re

    from synditracker.discover.queries import load_consultas
    from synditracker.settings import get_settings

    ruins: list[tuple[str, str]] = []
    for template in load_consultas(get_settings().consultas_path).templates:
        for grupo in re.findall(r"\(([^()]*)\)", template.padrao):
            if " OR " not in grupo:
                ruins.append((template.categoria, grupo.strip()))
    assert ruins == [], f"parênteses sem OR (GDELT recusa a consulta): {ruins}"


class TestRetryDeTransporte:
    """`fetch.py` sempre retentou erro de transporte; o cliente do GDELT era o único
    caminho de rede do projeto sem essa política. Medido em 2026-08-26: a conexão a este
    host oscila de 0,2 s a 15,2 s e às vezes estoura de vez — sem retry, um soluço queima
    o braço da fronteira e vira "erro", indistinguível de fonte fora do ar."""

    def test_retenta_erro_de_transporte_e_devolve_o_resultado(
        self, respx_mock: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gdelt, "ESPERA_ENTRE_TENTATIVAS_S", 0.0)
        rota = respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
            side_effect=[
                httpx.ConnectTimeout("handshake"),
                httpx.Response(200, json={"articles": [{"url": "https://x.invalid/a"}]}),
            ]
        )
        g = GdeltDoc()
        r = g.buscar("greve")
        g.close()
        assert r.status == "ok"
        assert len(r.artigos) == 1
        assert rota.call_count == 2

    def test_desiste_depois_do_teto_sem_levantar(
        self, respx_mock: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(gdelt, "ESPERA_ENTRE_TENTATIVAS_S", 0.0)
        rota = respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
            side_effect=httpx.ConnectTimeout("handshake")
        )
        g = GdeltDoc()
        r = g.buscar("greve")
        g.close()
        assert r.status == "erro"
        assert rota.call_count == gdelt.TENTATIVAS_TRANSPORTE

    def test_429_continua_sem_retry(self, respx_mock: object) -> None:
        """A regra do PRECOLETA.md §11 não pode ter sido afrouxada pelo retry novo: 429
        é o servidor pedindo para parar, e insistir é o comportamento errado."""
        rota = respx_mock.get("https://api.gdeltproject.org/api/v2/doc/doc").mock(
            return_value=httpx.Response(429)
        )
        g = GdeltDoc()
        r = g.buscar("greve")
        g.close()
        assert r.status == "429"
        assert rota.call_count == 1
