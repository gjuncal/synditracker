"""Detecção de idioma para descoberta. IMPLEMENTACAO_DESCOBERTA.md §2.

`extract/text.py` documenta por que Tier 1 NÃO detecta idioma: cada fonte registrada é
monolíngue por construção (`documento.idioma` vem de `fonte.idioma`). Isso continua
valendo e não muda. A descoberta é o caso oposto — um domínio nunca visto não tem
`fonte.idioma` nenhum ainda, e a sondagem/varredura precisa de um valor para preenchê-lo.

`py3langid` foi escolhido por ser autocontido: o modelo vem embutido no pacote, sem
download em runtime nem chamada de rede — importante para um módulo que roda dentro de
uma varredura que já está sob orçamento de rede.
"""

from __future__ import annotations

from dataclasses import dataclass

from py3langid.langid import MODEL_FILE, LanguageIdentifier

_CONFIANCA_MINIMA_UNICO = 0.65
_TEXTO_MINIMO = 20

# `norm_probs=True` é o que torna o score uma probabilidade de verdade (soma 1 entre
# idiomas), em vez da log-probabilidade não normalizada que `py3langid.classify()`
# devolve por padrão — medido nesta sessão: com o padrão, uma frase inequívoca em
# português vinha com score -477 e "oi" (2 caracteres) vinha com score +9, ou seja, a
# magnitude cresce com o TAMANHO do texto, não com a confiança. Normalizado, "oi" cai
# para ~0.17 (baixo, correto) e a frase em português para ~1.0.
_IDENTIFICADOR = LanguageIdentifier.from_pickled_model(MODEL_FILE, norm_probs=True)


@dataclass(frozen=True)
class DeteccaoIdioma:
    idioma: str | None  # ISO 639-1, ou None se texto curto/ambíguo demais
    confianca: float


def detectar(texto: str) -> DeteccaoIdioma:
    if not texto or len(texto.strip()) < _TEXTO_MINIMO:
        return DeteccaoIdioma(idioma=None, confianca=0.0)
    codigo, probabilidade = _IDENTIFICADOR.classify(texto)
    confianca = float(probabilidade)
    if confianca < _CONFIANCA_MINIMA_UNICO:
        return DeteccaoIdioma(idioma=None, confianca=confianca)
    return DeteccaoIdioma(idioma=codigo, confianca=confianca)


def multilingue(amostras: list[str], *, limiar_dominante: float = 0.85) -> bool:
    """True quando a amostra de uma fonte mistura idiomas — sinaliza registrar um feed
    por idioma (padrão LabourStart) em vez de uma fonte única multilíngue."""
    deteccoes = [detectar(t).idioma for t in amostras]
    validas = [d for d in deteccoes if d is not None]
    if not validas:
        return False
    contagem: dict[str, int] = {}
    for idioma in validas:
        contagem[idioma] = contagem.get(idioma, 0) + 1
    dominante = max(contagem.values())
    return (dominante / len(validas)) < limiar_dominante
