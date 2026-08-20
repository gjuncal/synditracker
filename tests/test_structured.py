"""IMPLEMENTACAO_DESCOBERTA.md §9 — contra os 5 fixtures congelados desta sessão
(tests/fixtures/discovery/), medidos ao vivo em 2026-08-05 antes de virar fixture."""

from __future__ import annotations

from pathlib import Path

from lxml import html as lxml_html

from synditracker.extract.structured import de_jsonld, de_meta, parece_listagem

FIXTURES = Path(__file__).parent / "fixtures" / "discovery"


def _doc(nome: str) -> lxml_html.HtmlElement:
    return lxml_html.fromstring((FIXTURES / nome).read_bytes())


def test_uni_resolve_por_jsonld() -> None:
    resultado = de_jsonld(_doc("uni_jsonld.html"))
    assert resultado is not None
    assert resultado.via == "jsonld"
    assert "Magna Carta" in resultado.titulo
    assert resultado.data_pub == "2026-06-19T05:49:57+00:00"
    assert resultado.texto and "NBHWC-UNI" in resultado.texto
    assert resultado.autor == "UNI Global Union"


def test_itf_sem_jsonld() -> None:
    assert de_jsonld(_doc("itf_article.html")) is None


def test_industriall_sem_jsonld() -> None:
    assert de_jsonld(_doc("industriall_listing.html")) is None


def test_verdi_sem_jsonld() -> None:
    assert de_jsonld(_doc("verdi_listing.html")) is None


def test_industriall_nao_aceita_data_de_meta_em_listagem() -> None:
    """A armadilha medida: article:published_time = 2019 na home (data do site, não do
    artigo). e_listagem=True tem que blindar isso."""
    resultado = de_meta(_doc("industriall_listing.html"), e_listagem=True)
    assert resultado is not None
    assert resultado.data_pub is None
    assert resultado.titulo == "Start page EN - industriall-union"


def test_industriall_aceitaria_data_errada_se_nao_marcado_como_listagem() -> None:
    """Prova de que a blindagem é o `e_listagem`, não outra coisa — mesma página, sem a
    flag, traria a data de 2019."""
    resultado = de_meta(_doc("industriall_listing.html"), e_listagem=False)
    assert resultado is not None
    assert resultado.data_pub == "2019-03-06 11:11:23"


def test_uni_meta_traz_data_quando_nao_e_listagem() -> None:
    resultado = de_meta(_doc("uni_jsonld.html"), e_listagem=False)
    assert resultado is not None
    assert resultado.data_pub == "2026-06-19T05:49:57+00:00"


def test_parece_listagem_verdi_10_artigos() -> None:
    assert parece_listagem(_doc("verdi_listing.html")) is True


def test_parece_listagem_itf_com_relacionados_tambem_detecta() -> None:
    """ITF tem 4 <article> (1 principal + 3 relacionados no rodapé) com time — a
    heurística de proporção não distingue isso de uma listagem de verdade; é uma
    limitação conhecida e aceitável (ladder cai para trafilatura de qualquer forma)."""
    assert parece_listagem(_doc("itf_article.html")) is True


def test_parece_listagem_industriall_home_sem_estrutura() -> None:
    assert parece_listagem(_doc("industriall_listing.html")) is False
