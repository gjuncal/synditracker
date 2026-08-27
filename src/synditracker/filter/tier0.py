"""Filtro Tier 0: gazetteer + regex multilíngue. Custo zero, roda antes de qualquer LLM.
IMPLEMENTATION_PLAN.md §7 M3.

Alvo: descartar a maior parte do volume sem gastar um único token, otimizado para
RECALL — na dúvida, deixa passar (Tier 1, um LLM barato, filtra de verdade depois).
Perder um evento aqui é irrecuperável; um falso positivo aqui só custa uma chamada barata.

Regra: passa quem casa (empresa OU ator sindical) E (verbo de ação). Exigir as duas
categorias reduz ruído óbvio (menção a "Amazon" num contexto sem nenhum sinal de ação
coletiva, ou um "greve" genérico sem nenhuma empresa/ator rastreado).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from synditracker.filter.gazetteer import GazetteerConfig, GazetteerDescobertaConfig

Modo = Literal["alvo", "descoberta"]


@dataclass(frozen=True)
class Tier0Result:
    passou: bool
    termos_empresa: tuple[str, ...] = ()
    termos_ator: tuple[str, ...] = ()
    termos_verbo: tuple[str, ...] = ()
    termos_generico: tuple[str, ...] = ()

    def todos_os_termos(self) -> tuple[str, ...]:
        return self.termos_empresa + self.termos_ator + self.termos_verbo + self.termos_generico


def normalizar(texto: str) -> str:
    """Dobra de acentos (equivalente ao que o tokenizer unicode61 do SQLite faz),
    para 'paralisação' no gazetteer casar com 'paralisacao' no texto e vice-versa."""
    forma = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in forma if not unicodedata.combining(c))
    return sem_acento.lower()


class CompiledGazetteer:
    """Compila o gazetteer em regex uma vez; reusar a mesma instância para todo o lote —
    recompilar por documento seria custo desnecessário em milhares de itens.

    `modo="alvo"` (default) é o Tier 0 de sempre: `(empresa OU ator) E verbo`, calibrado
    no M3 contra 119 documentos reais — esse comportamento NÃO muda.

    `modo="descoberta"` (PRECOLETA.md §5.6) é o Tier 0-D da varredura global:
    `(ator OU termo genérico) E verbo` — sem exigir empresa, porque a descoberta não
    conhece a empresa de antemão. Aceita `GazetteerDescobertaConfig`, que não tem
    `empresas` nem `termos_genericos` no schema do modo alvo; por isso os dois ficam
    vazios (`()`) quando o config correspondente não existe no objeto passado."""

    def __init__(
        self,
        gazetteer: GazetteerConfig | GazetteerDescobertaConfig,
        *,
        modo: Modo = "alvo",
    ) -> None:
        self._modo = modo
        if isinstance(gazetteer, GazetteerConfig):
            empresas = gazetteer.empresas
            genericos: dict[str, list[str]] = {}
        else:
            empresas = []
            genericos = gazetteer.termos_genericos

        self._empresas = _compilar(termo for item in empresas for termo in item.variantes())
        self._atores = _compilar(
            termo for item in gazetteer.sindicatos_atores for termo in item.variantes()
        )
        # `.items()` e não `.values()`: o idioma da lista é o que decide a fronteira
        # esquerda do termo (ver `_padrao`) — jogá-lo fora aqui era o que tornava
        # `Warnstreik` invisível para o alemão.
        self._verbos = _compilar(
            (verbo, idioma)
            for idioma, lista in gazetteer.verbos_acao.items()
            for verbo in lista
        )
        self._genericos = _compilar(
            (termo, idioma) for idioma, lista in genericos.items() for termo in lista
        )

    def passa(self, texto: str | None, titulo: str | None = None) -> Tier0Result:
        alvo = normalizar(f"{titulo or ''} {texto or ''}")
        termos_empresa = _casar(alvo, self._empresas)
        termos_ator = _casar(alvo, self._atores)
        termos_verbo = _casar(alvo, self._verbos)
        termos_generico = _casar(alvo, self._genericos)

        if self._modo == "alvo":
            passou = bool((termos_empresa or termos_ator) and termos_verbo)
        else:
            passou = bool((termos_ator or termos_generico) and termos_verbo)

        return Tier0Result(
            passou=passou,
            termos_empresa=termos_empresa,
            termos_ator=termos_ator,
            termos_verbo=termos_verbo,
            termos_generico=termos_generico,
        )


# Faixas Unicode de escritas em que `\b` NÃO significa "início de palavra": ou não há
# separador de palavra nenhum (chinês, japonês, tailandês, khmer), ou artigo/preposição/
# caso vêm grudados na palavra (árabe, hebraico). `\b` do `re` é definido sobre a
# transição \w↔não-\w, e nessas escritas o texto inteiro é uma sequência ininterrupta
# de \w — a fronteira só existiria na pontuação.
#
# Medido em 2026-08-26, com o termo PRESENTE no texto em todos os casos:
#
#     árabe   'عمال'  em 'لنقابات العمال'          substring sim, \b NÃO
#     chinês  '罢工'   em '工人举行罢工抗议'         substring sim, \b NÃO
#     japonês 'ストライキ' em '労働組合はストライキを宣言'  substring sim, \b NÃO
#     tailand.'สไตรค์' em 'สหภาพแรงงานประกาศสไตรค์'   substring sim, \b NÃO
#
# Ou seja: os três termos genéricos árabes do gazetteer estavam no texto e NENHUM
# casava. Acrescentar verbos nesses idiomas (onda 2 do MELHORIAS_DESCOBERTA.md) não
# teria efeito nenhum sem esta correção primeiro.
#
# Devanagári (hi), bengali (bn) e cirílico (ru) NÃO entram aqui — foram medidos e `\b`
# funciona neles, porque usam espaço entre palavras. Latim também não: `modo="alvo"`
# (o Tier 0 da vertical Amazon, calibrado contra 119 documentos no M3) é 100% latino e
# seu comportamento fica bit-a-bit o mesmo.
_FAIXAS_SEM_FRONTEIRA_DE_PALAVRA: tuple[tuple[int, int], ...] = (
    (0x0590, 0x05FF),  # hebraico
    (0x0600, 0x06FF),  # árabe
    (0x0750, 0x077F),  # árabe suplementar
    (0x08A0, 0x08FF),  # árabe estendido-A
    (0x0E00, 0x0E7F),  # tailandês
    (0x0E80, 0x0EFF),  # lao
    (0x1000, 0x109F),  # birmanês
    (0x1100, 0x11FF),  # jamo hangul — ver nota sobre NFKD abaixo
    (0x1780, 0x17FF),  # khmer
    (0x3040, 0x30FF),  # hiragana e katakana
    (0x3130, 0x318F),  # jamo hangul de compatibilidade
    (0x3400, 0x4DBF),  # CJK extensão A
    (0x4E00, 0x9FFF),  # CJK unificado
    (0xA960, 0xA97F),  # jamo hangul estendido-A
    (0xAC00, 0xD7AF),  # sílabas hangul
    (0xD7B0, 0xD7FF),  # jamo hangul estendido-B
    (0xF900, 0xFAFF),  # ideogramas CJK de compatibilidade
    (0xFB50, 0xFDFF),  # formas árabes de apresentação A
    (0xFE70, 0xFEFF),  # formas árabes de apresentação B
)

# As quatro faixas de JAMO estão aqui por causa do NFKD que `normalizar()` aplica: uma
# sílaba hangul (AC00–D7AF) decompõe em jamo (1100–11FF), então a mesma palavra coreana
# cai em faixas diferentes conforme a forma em que chega. Sem as faixas de jamo, a
# decisão mudava entre a forma crua e a normalizada — e `_compilar` usava a normalizada,
# o que classificava coreano como escrita com fronteira e fazia `\b` nunca casar.
# `F900–FAFF` (ideogramas de compatibilidade) está pelo mesmo motivo, no sentido oposto.


def _fora_de_faixa(texto: str) -> bool:
    return not any(
        inicio <= ord(c) <= fim for c in texto for inicio, fim in _FAIXAS_SEM_FRONTEIRA_DE_PALAVRA
    )


def usa_fronteira_de_palavra(termo: str) -> bool:
    """False quando QUALQUER caractere do termo é de uma escrita sem fronteira de
    palavra — um termo misto (ex.: sigla latina dentro de texto árabe) segue a regra
    mais permissiva, que é a certa num filtro otimizado para recall.

    Checa a forma CRUA **e** a normalizada, porque `normalizar()` faz NFKD e a
    decomposição atravessa faixas nos dois sentidos:

    - hangul (AC00–D7AF) decompõe em jamo (1100–11FF) — olhar só a forma normalizada
      classificaria coreano como escrita com fronteira, e `\\b` nunca casaria;
    - ideograma de compatibilidade CJK (F900–FAFF) decompõe em CJK unificado
      (4E00–9FFF) — olhar só a forma crua erraria no sentido oposto.

    Este defeito passou despercebido na primeira versão porque o teste chamava a função
    com o termo cru, enquanto `_compilar` a chamava com o normalizado. O teste agora
    exercita o caminho real (compilar e casar), não a função isolada.
    """
    return _fora_de_faixa(termo) and _fora_de_faixa(normalizar(termo))


# Idiomas que COMPÕEM substantivos: o termo aparece como núcleo à DIREITA de uma
# palavra maior, sem espaço nenhum antes dele. `\b` à esquerda impede o casamento.
#
# Medido em 2026-08-27 sobre 10 frases de notícia sindical alemã (a forma dominante de
# ação industrial na Alemanha é o *Warnstreik*, greve de advertência):
#
#     'Warnstreik'    contém 'streik'   \bstreik\b NÃO casa    \w*streik\b casa
#     'Bahnstreik'    contém 'streik'   \bstreik\b NÃO casa    \w*streik\b casa
#     'Generalstreik' contém 'streik'   \bstreik\b NÃO casa    \w*streik\b casa
#
# A fronteira da DIREITA continua valendo, e não é detalhe: sem ela, `protest` casaria
# dentro de "Protestant"/"protestantisch", que não têm nada a ver com ação sindical.
# Composição alemã põe o núcleo à direita, então soltar só a esquerda é exato para o
# fenômeno e fechado para esse falso positivo.
#
# Flexão (Gewerkschaft → Gewerkschaften, Betriebsrat → Betriebsräte) é o problema
# espelhado, e a resposta dele NÃO é soltar a direita — é enumerar as formas no YAML,
# que é a prática que o arquivo já seguia com `streik`/`streiks` e `protest`/`proteste`.
# Ver MELHORIAS_DESCOBERTA.md §6c.
#
# Só `de` está medido. Neerlandês, sueco, dinamarquês, norueguês e finlandês têm a
# mesma propriedade morfológica e entrariam aqui pelo mesmo argumento — mas nenhum
# deles tem termo no gazetteer hoje, e este projeto não declara cobertura que não mediu.
IDIOMAS_QUE_COMPOEM: frozenset[str] = frozenset({"de"})


def _padrao(termo: str, idioma: str | None) -> str:
    """Regex de um termo, dado o idioma da lista em que ele estava.

    Três regimes, e a escrita decide antes do idioma:

    - escrita sem fronteira de palavra (árabe, CJK, tailandês...) → substring pura;
    - idioma que compõe (alemão) → fronteira só à direita;
    - o resto → `\b...\b`, exatamente como antes. `modo="alvo"` (Amazon, calibrado
      no M3 contra 119 documentos) é 100% latino, mas **não** fica bit-a-bit igual:
      `gazetteer.yaml` também tem `verbos_acao.de`, e os 8 termos alemães dele passam
      a casar dentro de composto. Vale ser explícito porque a tentação de escrever
      "nada muda" aqui é grande. Conferido termo a termo em 2026-08-27: **nenhum
      termo não-alemão mudou de regex nos dois arquivos**, então a calibração do M3
      (pt/en/es) segue intacta, e a mudança no alemão é estritamente para MAIS
      casamento ("Amazon Warnstreik" passa a passar) — a direção certa num filtro
      de recall.
    """
    corpo = re.escape(normalizar(termo))
    if not usa_fronteira_de_palavra(termo):
        return corpo
    if idioma in IDIOMAS_QUE_COMPOEM:
        return rf"\w*{corpo}\b"
    return rf"\b{corpo}\b"


def _compilar(
    termos: Iterable[str] | Iterable[tuple[str, str | None]],
) -> list[tuple[str, re.Pattern[str]]]:
    """Aceita termos soltos (sem idioma — atores e empresas, que são nomes próprios) ou
    pares `(termo, idioma)`, que é o que as listas por idioma do YAML passam."""
    compilados: list[tuple[str, re.Pattern[str]]] = []
    vistos: set[str] = set()
    for item in termos:
        termo, idioma = item if isinstance(item, tuple) else (item, None)
        norm = normalizar(termo)
        if not norm or norm in vistos:
            continue
        vistos.add(norm)
        # Decisão tomada sobre o termo ORIGINAL — `usa_fronteira_de_palavra` cuida das
        # duas formas por dentro, para que nenhum chamador precise saber disso.
        compilados.append((termo, re.compile(_padrao(termo, idioma))))
    return compilados


def _casar(alvo: str, padroes: list[tuple[str, re.Pattern[str]]]) -> tuple[str, ...]:
    return tuple(termo for termo, padrao in padroes if padrao.search(alvo))
