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


def test_parece_listagem_industriall_busca_dez_artigos_sem_time() -> None:
    """Regressão da primeira varredura real (2026-08-27).

    A página de busca do IndustriALL tem 10 `<article>` e ZERO `<time datetime>` — a
    data é texto puro ("27 August, 2026"). A heurística antiga exigia `<time>` em 70%
    dos artigos, disse "não é listagem", e a varredura tratou a página inteira como UM
    artigo: o trafilatura concatenou 10 notícias e o Sorter produziu **um** evento com
    países `AM,DE,TR` — três ações sem relação nenhuma fundidas numa só. Decisão travada
    nº 2 (`Evento ≠ Documento`) violada de dentro para fora.

    Cada `<article>` aqui está DENTRO de um `<a>`, não o contém — por isso a detecção
    olha o ancestral imediato, além do descendente e do título próprio."""
    doc = _doc("industriall_search_listing.html")
    assert len(doc.xpath("//article")) == 10
    assert doc.xpath("//time[@datetime]") == []
    assert parece_listagem(doc) is True


def test_pagina_de_artigo_unico_nao_vira_listagem() -> None:
    """Contra-prova: relaxar a heurística não pode transformar artigo em listagem. Um
    `<article>` só, por mais links que tenha no corpo, continua sendo um artigo."""
    doc = lxml_html.fromstring(
        b"<html><body><article><h1>Greve na fabrica</h1>"
        b"<p>Texto com <a href='/a'>um</a> e <a href='/b'>dois</a> links.</p>"
        b"</article></body></html>"
    )
    assert parece_listagem(doc) is False


def test_tres_secoes_sem_titulo_nem_link_nao_e_listagem() -> None:
    """`<article>` usado como divisão de um texto corrido — sem título próprio e sem
    link — não é item de lista."""
    doc = lxml_html.fromstring(
        b"<html><body>"
        b"<article><p>parte um</p></article>"
        b"<article><p>parte dois</p></article>"
        b"<article><p>parte tres</p></article>"
        b"</body></html>"
    )
    assert parece_listagem(doc) is False
