"""IMPLEMENTACAO_DESCOBERTA.md §9 — o caso mais importante: 429 nunca vira retry, vira
status="429" para quem chama decidir o backoff. Comportamento observado ao vivo contra
o endpoint real do GDELT nesta sessão (2026-08-05/06), reproduzido aqui via respx."""

from __future__ import annotations

import httpx

from synditracker.discover.gdelt import GdeltDoc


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
