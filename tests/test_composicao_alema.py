"""Composição de palavras no alemão — §6c do MELHORIAS_DESCOBERTA.md.

O problema: `Warnstreik` (greve de advertência) é a forma DOMINANTE de ação industrial
na Alemanha, e `\\bstreik\\b` não casa dentro dela — não há fronteira de palavra antes de
"streik" em "Warnstreik". O mesmo vale para Bahnstreik, Generalstreik, Poststreik.

É primo do defeito de escrita da onda 1 (§1.4: `\\b` não existe fora do latim), mas por
outra causa: aqui a escrita é latina e a fronteira existe — ela só está no lugar errado,
porque o alemão põe o núcleo do composto à DIREITA.

A correção solta a fronteira ESQUERDA e mantém a DIREITA. Manter a direita não é
timidez: sem ela, `protest` casaria em "protestantische", e a lista alemã tem termos
curtos o bastante para que isso importe. Flexão (Gewerkschaft → Gewerkschaften) é o
problema espelhado e a resposta é outra — enumerar no YAML, não soltar a direita.
"""

from __future__ import annotations

import pytest

from synditracker.filter.gazetteer import (
    AtorSindical,
    GazetteerDescobertaConfig,
    load_gazetteer,
    load_gazetteer_descoberta,
)
from synditracker.filter.tier0 import (
    IDIOMAS_QUE_COMPOEM,
    CompiledGazetteer,
    _padrao,
)
from synditracker.settings import get_settings


def _config() -> GazetteerDescobertaConfig:
    """Mesmos termos em dois idiomas de propósito: é o que prova que a diferença vem do
    IDIOMA da lista, não do termo."""
    return GazetteerDescobertaConfig(
        version=1,
        escopo="teste",
        sindicatos_atores=[AtorSindical(termo="UNI Global Union", nivel="internacional")],
        termos_genericos={"de": ["gewerkschaft"], "pt": ["sindicato"]},
        verbos_acao={"de": ["streik", "protest"], "pt": ["greve", "protesto"]},
    )


class TestPadrao:
    def test_alemao_solta_a_fronteira_esquerda(self) -> None:
        assert _padrao("streik", "de") == r"\w*streik\b"

    def test_idioma_nao_composto_mantem_as_duas_fronteiras(self) -> None:
        assert _padrao("greve", "pt") == r"\bgreve\b"

    def test_sem_idioma_e_o_comportamento_antigo(self) -> None:
        """Ator e empresa são nomes próprios e chegam sem idioma — precisam continuar
        exatamente como antes, porque é o caminho calibrado do `modo='alvo'`."""
        assert _padrao("Amazon", None) == r"\bamazon\b"

    def test_escrita_sem_fronteira_ignora_o_idioma(self) -> None:
        """A escrita decide ANTES do idioma: em árabe/CJK o padrão é substring pura, e
        acrescentar `\\w*` na frente não mudaria nada além de confundir."""
        assert _padrao("罢工", "zh") == "罢工"

    def test_so_o_alemao_esta_declarado_como_composto(self) -> None:
        """Neerlandês, sueco e finlandês têm a mesma morfologia e entrariam pelo mesmo
        argumento — mas nenhum tem termo no gazetteer, e o projeto não declara
        cobertura que não mediu."""
        assert set(IDIOMAS_QUE_COMPOEM) == {"de"}


class TestCasamentoEmComposto:
    @pytest.mark.parametrize(
        "texto",
        [
            "Die Gewerkschaft rief zum Warnstreik auf.",
            "Der Bahnstreik der GDL dauert an, die Gewerkschaft verhandelt weiter.",
            "Die Gewerkschaft kündigte einen Generalstreik an.",
            "Poststreik: die Gewerkschaft zieht Bilanz.",
        ],
    )
    def test_composto_com_streik_a_direita_passa(self, texto: str) -> None:
        assert CompiledGazetteer(_config(), modo="descoberta").passa(texto).passou

    def test_a_fronteira_direita_continua_valendo(self) -> None:
        """`protest` dentro de `protestantische` é o falso positivo que soltar a direita
        traria. A frase tem "Gewerkschaft" de propósito: o lado do ator está satisfeito,
        então se ela passa é porque o verbo casou errado."""
        texto = "Die protestantische Gewerkschaftsjugend lud zum Gemeindefest ein."
        assert not CompiledGazetteer(_config(), modo="descoberta").passa(texto).passou

    def test_portugues_nao_ganhou_composicao(self) -> None:
        """Contra-prova de que a mudança é do idioma e não do mecanismo inteiro:
        'regreve' não é palavra, mas se pt tivesse virado composto ela casaria."""
        compilado = CompiledGazetteer(_config(), modo="descoberta")
        assert not compilado.passa("O sindicato discutiu a regreve do contrato.").passou


class TestGazetteersReais:
    def test_gewerkschaft_saiu_de_verbos_acao_nos_dois_arquivos(self) -> None:
        """Era o item aberto do §6b. Estava nos DOIS gazetteers, e o de `modo='alvo'`
        é fácil de esquecer porque o cabeçalho do outro arquivo é que avisa da
        duplicação."""
        cfg = get_settings().config_dir
        alvo = load_gazetteer(cfg / "gazetteer.yaml")
        desc = load_gazetteer_descoberta(cfg / "gazetteer_descoberta.yaml")
        assert "gewerkschaft" not in alvo.verbos_acao["de"]
        assert "gewerkschaft" not in desc.verbos_acao["de"]
        assert "gewerkschaft" in desc.termos_genericos["de"]

    def test_verbos_alemaes_dos_dois_arquivos_seguem_iguais(self) -> None:
        """O cabeçalho do gazetteer_descoberta.yaml diz "se editar um, editar o outro".
        Isto é o que faz esse aviso valer alguma coisa."""
        cfg = get_settings().config_dir
        alvo = load_gazetteer(cfg / "gazetteer.yaml")
        desc = load_gazetteer_descoberta(cfg / "gazetteer_descoberta.yaml")
        for idioma in alvo.verbos_acao:
            assert alvo.verbos_acao[idioma] == desc.verbos_acao[idioma], idioma

    @pytest.mark.parametrize(
        "texto",
        [
            "Die Gewerkschaft ver.di hat zu einem Warnstreik im öffentlichen Dienst aufgerufen.",
            "Beschäftigte der Deutschen Post beteiligten sich am Warnstreik.",
            "Die Belegschaft des Logistikzentrums trat in den Ausstand.",
            "Die Tarifverhandlungen sind gescheitert, ver.di ruft zum Streik auf.",
            "Nach der Urabstimmung der Gewerkschaften beginnt der unbefristete Arbeitskampf.",
            "Der Betriebsrat rief die Belegschaft zur Kundgebung vor dem Werkstor auf.",
            "Zehntausende Arbeitnehmerinnen beteiligten sich am bundesweiten Aktionstag.",
        ],
    )
    def test_noticia_sindical_alema_real_passa(self, texto: str) -> None:
        """Antes desta rodada, a ÚNICA dessas frases que passava era a primeira — e pelo
        motivo errado, com `gewerkschaft` satisfazendo os dois lados do `E`."""
        cfg = load_gazetteer_descoberta(
            get_settings().config_dir / "gazetteer_descoberta.yaml"
        )
        assert CompiledGazetteer(cfg, modo="descoberta").passa(texto).passou

    @pytest.mark.parametrize(
        "texto",
        [
            "Die Gewerkschaft veröffentlichte ihren Jahresbericht zur Mitgliederzahl.",
            "Der Betriebsrat traf sich zur turnusmäßigen Sitzung.",
            "Die protestantische Kirche lud zum Gemeindefest ein.",
            "Ein Streik der Vulkane legte den Flugverkehr lahm.",
        ],
    )
    def test_texto_alemao_sem_acao_sindical_nao_passa(self, texto: str) -> None:
        cfg = load_gazetteer_descoberta(
            get_settings().config_dir / "gazetteer_descoberta.yaml"
        )
        assert not CompiledGazetteer(cfg, modo="descoberta").passa(texto).passou

    def test_flexao_alema_esta_enumerada_no_yaml(self) -> None:
        """A fronteira direita continua valendo, então plural NÃO casa sozinho —
        `gewerkschaft` não acha "Gewerkschaften". A resposta é config, não código, e
        este teste é o que impede a forma plural de sumir numa edição futura."""
        cfg = load_gazetteer_descoberta(
            get_settings().config_dir / "gazetteer_descoberta.yaml"
        )
        genericos = cfg.termos_genericos["de"]
        for plural in ("gewerkschaften", "tarifverhandlungen", "betriebsräte"):
            assert plural in genericos, plural
