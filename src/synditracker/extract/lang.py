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

# Fração máxima de U+FFFD (o caractere de substituição) tolerada antes de recusar a
# detecção. Existe porque o guarda de confiança NÃO protege contra texto corrompido:
# medido em 2026-08-26, uma página árabe decodificada com o encoding errado tinha 59,9%
# do texto em U+FFFD e o classificador respondeu `zh` com confiança **1,00**. Confiança
# alta sobre lixo é o pior caso possível aqui — `documento.idioma` é campo obrigatório
# para documentar viés de cobertura (CLAUDE.md), então um valor errado é pior que
# nenhum. 5% é folgado: texto sadio mede 0%, e um punhado de caracteres exóticos mal
# decodificados numa página legítima não deve derrubar a detecção.
_MAXIMO_CARACTERES_SUBSTITUICAO = 0.05
_CARACTERE_SUBSTITUICAO = "�"

# `norm_probs=True` é o que torna o score uma probabilidade de verdade (soma 1 entre
# idiomas), em vez da log-probabilidade não normalizada que `py3langid.classify()`
# devolve por padrão — medido nesta sessão: com o padrão, uma frase inequívoca em
# português vinha com score -477 e "oi" (2 caracteres) vinha com score +9, ou seja, a
# magnitude cresce com o TAMANHO do texto, não com a confiança. Normalizado, "oi" cai
# para ~0.17 (baixo, correto) e a frase em português para ~1.0.
# py3langid 0.4 renomeou a fábrica pública; manter o fallback permite abrir bancos e
# executar a suíte tanto no ambiente anterior (0.3.x) quanto numa instalação limpa.
_fabrica_identificador = getattr(LanguageIdentifier, "from_model_file", None)
if _fabrica_identificador is None:
    _fabrica_identificador = LanguageIdentifier.from_pickled_model
_IDENTIFICADOR = _fabrica_identificador(MODEL_FILE, norm_probs=True)


@dataclass(frozen=True)
class DeteccaoIdioma:
    idioma: str | None  # ISO 639-1, ou None se texto curto/ambíguo demais
    confianca: float


def fracao_corrompida(texto: str) -> float:
    """Fração do texto que é caractere de substituição — sinal de decodificação com o
    encoding errado. Público porque quem coleta pode querer reportar isso como métrica
    de qualidade da fonte, não só usá-lo como guarda aqui dentro."""
    if not texto:
        return 0.0
    return texto.count(_CARACTERE_SUBSTITUICAO) / len(texto)


def detectar(texto: str) -> DeteccaoIdioma:
    if not texto or len(texto.strip()) < _TEXTO_MINIMO:
        return DeteccaoIdioma(idioma=None, confianca=0.0)
    if fracao_corrompida(texto) > _MAXIMO_CARACTERES_SUBSTITUICAO:
        # Recusa ANTES de classificar: o classificador daria uma resposta confiante e
        # errada, e `confianca` não distingue as duas coisas.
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
