"""Páginas em encoding legado (não-UTF-8) — o defeito medido em 2026-08-26.

`extract/ladder.py` decodificava com `utf-8` fixo antes de chamar o trafilatura. Numa
página real declarando `windows-1256`, isso deixava 81 dos 4.493 caracteres árabes e
59,9% do texto virava U+FFFD — antes de qualquer filtro ver o documento. O regex do
Tier 0-D não casava nada, a detecção de idioma respondia `zh` com confiança 1,00, e o
documento era reprovado sem erro visível.

Encoding legado não é caso de borda no escopo deste projeto: windows-1256 (árabe),
GB2312/Big5 (chinês), windows-1251 (cirílico), Shift-JIS (japonês) e EUC-KR (coreano)
seguem comuns fora da imprensa ocidental — que é exatamente onde a descoberta global
precisa enxergar.

A fixture é sintética e mínima (601 bytes, gerada com `.encode("windows-1256")`), mas
reproduz a condição exata: charset declarado no `<meta>`, bytes que NÃO são UTF-8
válido.
"""

from __future__ import annotations

from pathlib import Path

from synditracker.extract.ladder import extrair
from synditracker.extract.lang import detectar, fracao_corrompida
from synditracker.extract.text import extrair as extrair_trafilatura
from synditracker.filter.gazetteer import load_gazetteer_descoberta
from synditracker.filter.tier0 import CompiledGazetteer

FIXTURE = Path(__file__).parent / "fixtures" / "discovery" / "arabe_windows1256.html"
URL = "https://exemplo.invalid/noticia-arabe"
CONFIG = Path(__file__).parent.parent / "config" / "sindical"


def _arabes(texto: str | None) -> int:
    return sum(1 for c in (texto or "") if 0x600 <= ord(c) <= 0x6FF)


def test_fixture_nao_e_utf8_valido() -> None:
    """Guarda da própria fixture: se alguém regravá-la como UTF-8, os testes abaixo
    passariam por acidente e deixariam de proteger contra a regressão."""
    bruto = FIXTURE.read_bytes()
    try:
        bruto.decode("utf-8")
    except UnicodeDecodeError:
        return
    raise AssertionError("fixture regravada em UTF-8 — não reproduz mais o defeito")


class TestEscada:
    def test_extrai_texto_arabe_de_verdade(self) -> None:
        resultado = extrair(FIXTURE.read_bytes(), URL, e_listagem=False)
        assert resultado.texto
        assert _arabes(resultado.texto) > 300, "texto árabe deve sobreviver à extração"
        assert "�" not in resultado.texto

    def test_titulo_tambem_sobrevive(self) -> None:
        """`extract_metadata` sofria do mesmo problema — o título virava mojibake, e
        título errado não é cosmético: vai no prompt dos Tiers 1 e 2."""
        resultado = extrair(FIXTURE.read_bytes(), URL, e_listagem=False)
        assert resultado.titulo
        assert _arabes(resultado.titulo) > 5

    def test_o_decode_fixo_seria_o_defeito(self) -> None:
        """Prende a diferença: é isto que o código fazia antes, e o resultado é lixo."""
        bruto = FIXTURE.read_bytes()
        errado = extrair_trafilatura(bruto.decode("utf-8", errors="replace"), URL)
        certo = extrair_trafilatura(bruto, URL)
        assert _arabes(certo.texto) > 300
        assert _arabes(errado.texto) < 20
        assert fracao_corrompida(errado.texto or "") > 0.3


class TestGuardaDeIdioma:
    def test_texto_corrompido_nao_recebe_idioma(self) -> None:
        """O guarda de confiança não protegia: o classificador respondia `zh` para
        árabe corrompido com confiança 1,00. Confiança alta sobre lixo é o pior caso."""
        bruto = FIXTURE.read_bytes()
        corrompido = extrair_trafilatura(bruto.decode("utf-8", errors="replace"), URL).texto or ""
        assert fracao_corrompida(corrompido) > 0.05
        assert detectar(corrompido).idioma is None

    def test_texto_integro_recebe_o_idioma_certo(self) -> None:
        texto = extrair(FIXTURE.read_bytes(), URL, e_listagem=False).texto or ""
        assert detectar(texto).idioma == "ar"

    def test_fracao_corrompida_e_zero_em_texto_sadio(self) -> None:
        assert fracao_corrompida("O sindicato convocou greve geral.") == 0.0
        assert fracao_corrompida("") == 0.0


class TestNaoRegridePaginaUtf8:
    def test_utf8_continua_igual(self) -> None:
        """A correção tem que ser ganho puro. Verificado nas 34 páginas reais do corpus
        de 2026-08-26 (34 iguais ou melhores, zero regressões); aqui, o degrau JSON-LD
        de uma página UTF-8 do próprio repositório."""
        utf8 = (Path(__file__).parent / "fixtures" / "discovery" / "uni_jsonld.html").read_bytes()
        resultado = extrair(utf8, "https://uniglobalunion.org/exemplo", e_listagem=False)
        assert resultado.texto
        assert "�" not in resultado.texto


class TestTier0DAgoraEnxerga:
    def test_arabe_integro_passa_o_filtro(self) -> None:
        """As TRÊS correções em cadeia, no mesmo documento: encoding (onda 1.1) entrega
        texto em vez de mojibake, fronteira por escrita (onda 1.5) faz o termo árabe
        casar apesar do artigo grudado, e os verbos (onda 2.1) fecham a conjunção.

        Cada uma sozinha deixava o documento reprovado — a validação 2×2 do
        MELHORIAS_DESCOBERTA.md §1.3 mostra isso. Este é o teste que prende o resultado
        das três juntas."""
        texto = extrair(FIXTURE.read_bytes(), URL, e_listagem=False).texto
        tier0d = CompiledGazetteer(
            load_gazetteer_descoberta(CONFIG / "gazetteer_descoberta.yaml"), modo="descoberta"
        )
        veredito = tier0d.passa(texto, None)
        assert veredito.passou
        assert veredito.termos_generico, "lado ator/tema da conjunção"
        assert veredito.termos_verbo, "lado ação da conjunção"
        assert set(veredito.termos_generico) - set(veredito.termos_verbo), (
            "os dois lados têm que vir de termos distintos, não de uma palavra só"
        )

    def test_o_mojibake_seria_reprovado(self) -> None:
        """Contrafactual: o mesmo documento, decodificado do jeito antigo, não casa
        nada. É o que tornava o defeito invisível — reprovação silenciosa."""
        bruto = FIXTURE.read_bytes()
        corrompido = extrair_trafilatura(bruto.decode("utf-8", errors="replace"), URL).texto
        tier0d = CompiledGazetteer(
            load_gazetteer_descoberta(CONFIG / "gazetteer_descoberta.yaml"), modo="descoberta"
        )
        veredito = tier0d.passa(corrompido, None)
        assert not veredito.passou
        assert veredito.termos_generico == ()
