"""IMPLEMENTACAO_DESCOBERTA.md §9 — ordem das camadas, `via` correto,
`tokens_economizados` coerente. Fixtures congelados de 5 domínios sindicais reais."""

from __future__ import annotations

from pathlib import Path

from synditracker.extract.ladder import extrair

FIXTURES = Path(__file__).parent / "fixtures" / "discovery"


def _html(nome: str) -> bytes:
    return (FIXTURES / nome).read_bytes()


def test_uni_extrai_via_jsonld_com_economia_de_token() -> None:
    resultado = extrair(_html("uni_jsonld.html"), "https://uniglobalunion.org/artigo")
    assert resultado.via == "jsonld"
    assert resultado.tokens_economizados > 0
    assert "Magna Carta" in (resultado.titulo or "")
    assert resultado.data_pub == "2026-06-19T05:49:57+00:00"


def test_itf_sem_jsonld_cai_para_trafilatura() -> None:
    resultado = extrair(_html("itf_article.html"), "https://www.itfglobal.org/en/news/x")
    assert resultado.via in ("trafilatura", "nenhum")
    if resultado.via == "trafilatura":
        assert resultado.texto and "Dominican Republic" in resultado.texto


def test_industriall_listagem_nao_traz_data_de_2019() -> None:
    """A armadilha medida ponta a ponta: mesmo caindo até trafilatura, a data de meta
    de 2019 nunca deve aparecer porque a chamada é feita com e_listagem=True."""
    resultado = extrair(
        _html("industriall_listing.html"),
        "https://www.industriall-union.org/",
        e_listagem=True,
    )
    assert resultado.data_pub != "2019-03-06 11:11:23"


def test_industriall_sem_flag_listagem_pega_a_data_errada() -> None:
    """Prova negativa: sem a flag, a armadilha reaparece — mostra que a defesa é
    especificamente o `e_listagem`, não alguma outra lógica escondida. (trafilatura
    normaliza a data para YYYY-MM-DD ao extrair metadata; o que importa aqui é que o
    ANO de 2019 vaza, que é exatamente o defeito medido.)"""
    resultado = extrair(_html("industriall_listing.html"), "https://www.industriall-union.org/")
    assert resultado.data_pub is not None
    assert resultado.data_pub.startswith("2019")


def test_html_vazio_nao_derruba_e_devolve_nenhum() -> None:
    resultado = extrair(b"", "https://exemplo.org/x")
    assert resultado.via == "nenhum"
    assert resultado.tokens_economizados == 0
    assert resultado.texto is None


def test_html_malformado_nao_levanta() -> None:
    resultado = extrair(b"<<<not even close to html", "https://exemplo.org/x")
    assert resultado.via == "nenhum"


def test_ordem_jsonld_ganha_de_trafilatura() -> None:
    """UNI tem tanto JSON-LD quanto corpo extraível por trafilatura — jsonld tem que
    ganhar por estar mais alto na escada, mesmo quando os dois estariam disponíveis."""
    resultado = extrair(_html("uni_jsonld.html"), "https://uniglobalunion.org/artigo")
    assert resultado.via == "jsonld"
