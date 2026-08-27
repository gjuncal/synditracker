from __future__ import annotations

from synditracker.filter.gazetteer import (
    AtorSindical,
    GazetteerConfig,
    GazetteerDescobertaConfig,
    TermoComAliases,
)
from synditracker.filter.tier0 import CompiledGazetteer, normalizar, usa_fronteira_de_palavra


def _gazetteer_de_teste() -> GazetteerConfig:
    return GazetteerConfig(
        version=1,
        escopo="teste",
        empresas=[TermoComAliases(termo="Amazon", aliases=["Amazon.com"])],
        sindicatos_atores=[AtorSindical(termo="Make Amazon Pay", nivel="internacional")],
        verbos_acao={
            "pt": ["greve", "paralisação"],
            "en": ["strike", "boycott"],
        },
    )


def test_passa_quando_casa_empresa_e_verbo() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("Trabalhadores da Amazon entraram em greve hoje.")
    assert resultado.passou
    assert "Amazon" in resultado.termos_empresa
    assert "greve" in resultado.termos_verbo


def test_nao_passa_so_empresa_sem_verbo() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("A Amazon anunciou resultados financeiros do trimestre.")
    assert not resultado.passou
    assert "Amazon" in resultado.termos_empresa
    assert resultado.termos_verbo == ()


def test_nao_passa_so_verbo_sem_empresa_ou_ator() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("Trabalhadores entraram em greve por melhores salários.")
    assert not resultado.passou
    assert resultado.termos_empresa == ()
    assert resultado.termos_ator == ()


def test_passa_via_ator_sindical_mesmo_sem_nome_da_empresa() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("A coalizão Make Amazon Pay convocou um boycott mundial.")
    assert resultado.passou
    assert "Make Amazon Pay" in resultado.termos_ator
    assert "boycott" in resultado.termos_verbo


def test_insensivel_a_acento() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    # gazetteer tem "paralisação" (com acento); texto usa "paralisacao" (sem acento)
    resultado = compilado.passa("Amazon: paralisacao no centro de distribuicao.")
    assert resultado.passou
    assert "paralisação" in resultado.termos_verbo


def test_insensivel_a_maiusculas() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa("AMAZON WORKERS ON STRIKE TODAY")
    assert resultado.passou


def test_titulo_tambem_e_considerado() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa(texto="Sem sinal nenhum aqui.", titulo="Amazon strike spreads")
    assert resultado.passou


def test_word_boundary_evita_falso_positivo_em_substring() -> None:
    gazetteer = GazetteerConfig(
        version=1,
        escopo="teste",
        empresas=[TermoComAliases(termo="Ring")],
        sindicatos_atores=[],
        verbos_acao={"en": ["strike"]},
    )
    compilado = CompiledGazetteer(gazetteer)
    # "Ring" não deveria casar dentro de "bring" ou "during"
    resultado = compilado.passa("Workers bring their demands during the strike.")
    assert resultado.termos_empresa == ()
    assert not resultado.passou


def test_texto_e_titulo_none_nao_quebra() -> None:
    compilado = CompiledGazetteer(_gazetteer_de_teste())
    resultado = compilado.passa(None, None)
    assert not resultado.passou


def test_normalizar_remove_acentos_e_baixa_caixa() -> None:
    assert normalizar("Paralisação") == "paralisacao"
    assert normalizar("GRÈVE") == "greve"


# ═══════════════ Fronteira de palavra por escrita (medido em 2026-08-26) ═══════════════
#
# `\b` do módulo `re` é definido sobre a transição \w↔não-\w. Em escrita sem separador
# de palavra (chinês, japonês, tailandês) ou com afixo grudado (árabe, hebraico), o
# texto é uma sequência ininterrupta de \w e `\b` só existe na pontuação — o termo está
# no texto e nunca casa. Era o caso dos TRÊS termos genéricos árabes do gazetteer.


class TestFronteiraDePalavraPorEscrita:
    def test_escritas_com_espaco_mantem_fronteira(self) -> None:
        for termo in ("greve", "strike", "забастовка", "हड़ताल", "ধর্মঘট"):
            assert usa_fronteira_de_palavra(termo), termo

    def test_escritas_sem_separador_dispensam_fronteira(self) -> None:
        for termo in ("عمال", "罢工", "ストライキ", "สไตรค์", "파업", "שביתה"):
            assert not usa_fronteira_de_palavra(termo), termo

    def test_decide_igual_antes_e_depois_de_normalizar(self) -> None:
        """A decisão não pode depender de qual FORMA do termo chega até ela. `normalizar`
        faz NFKD, e a decomposição atravessa faixas Unicode nos dois sentidos: hangul
        vira jamo (fora das faixas), ideograma de compatibilidade CJK vira unificado
        (dentro delas). A primeira versão desta regra decidia sobre a forma normalizada
        e classificava coreano como escrita com fronteira — `\\b` nunca casava."""
        for termo in ("파업", "노동조합", "罢工", "عمال", "strike", "забастовка"):
            assert usa_fronteira_de_palavra(termo) == usa_fronteira_de_palavra(
                normalizar(termo)
            ), f"{termo}: decisão muda com a normalização"

    def _gazetteer(self, idioma: str, generico: str, verbo: str) -> GazetteerDescobertaConfig:
        return GazetteerDescobertaConfig(
            version=1,
            escopo="teste",
            termos_genericos={idioma: [generico]},
            sindicatos_atores=[],
            verbos_acao={idioma: [verbo]},
        )

    def test_arabe_com_artigo_e_sufixo_grudados(self) -> None:
        """`العمال` = artigo ال + عمال; `إضرابا` = إضراب + sufixo de caso."""
        compilado = CompiledGazetteer(self._gazetteer("ar", "عمال", "إضراب"), modo="descoberta")
        r = compilado.passa("أعلن الاتحاد العام لنقابات العمال إضرابا عاما في البلاد")
        assert r.passou
        assert r.termos_generico and r.termos_verbo

    def test_chines_sem_espaco_nenhum(self) -> None:
        compilado = CompiledGazetteer(self._gazetteer("zh", "工会", "罢工"), modo="descoberta")
        assert compilado.passa("全国总工会宣布工人举行罢工抗议新的劳动法").passou

    def test_japones_sem_espaco_nenhum(self) -> None:
        compilado = CompiledGazetteer(
            self._gazetteer("ja", "労働組合", "ストライキ"), modo="descoberta"
        )
        assert compilado.passa("労働組合はストライキを宣言した").passou

    def test_coreano_pelo_caminho_real(self) -> None:
        """Exercita `CompiledGazetteer` de ponta a ponta, não a função de decisão
        isolada — foi essa diferença que escondeu o defeito do NFKD sobre o hangul."""
        compilado = CompiledGazetteer(
            self._gazetteer("ko", "노동조합", "파업"), modo="descoberta"
        )
        resultado = compilado.passa("노동조합이 파업을 선언했다")
        assert resultado.passou
        assert resultado.termos_generico and resultado.termos_verbo

    def test_latino_nao_perde_precisao(self) -> None:
        """A regra não pode afrouxar o latim: `modo="alvo"` foi calibrado contra 119
        documentos no M3 e tem que continuar bit-a-bit igual. O caso `Ring` dentro de
        `bring`/`during` acima é o guarda disso; aqui, o mesmo no modo descoberta."""
        compilado = CompiledGazetteer(
            self._gazetteer("en", "union", "strike"), modo="descoberta"
        )
        assert not compilado.passa("The reunion happened during a lightning storm.").passou
        assert compilado.passa("The union called a strike.").passou
