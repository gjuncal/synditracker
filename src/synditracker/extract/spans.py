"""Localiza no documento o trecho literal que o LLM citou como evidência.

Por que isto existe: até 2026-08-25 os prompts pediam ao próprio modelo os offsets de
caractere de cada span ("contando a partir de 0 no início do Texto"). Duas consequências,
as duas ruins:

1. **Os offsets eram inventados.** Contar caracteres é justamente o que um LLM não faz
   bem. Os valores gravados no banco saíam redondos demais para serem reais — 0-100,
   2300-2400, 5600-6100 — ou seja, a proveniência por span (CLAUDE.md, decisão travada
   nº 4) estava apoiada em número chutado.
2. **Custava o pipeline inteiro.** Medido nos documentos 80 e 121: com a exigência de
   offsets, 8.991 e 11.201 tokens de saída, 173 s e 163 s por chamada, estourando
   `max_tokens` e derrubando a extração. Os MESMOS documentos, com o mesmo schema menos
   os offsets: 1.724 e 1.121 tokens, 23 s e 14 s — 7 a 10× menos, e com resposta útil
   MAIOR (mais campos preenchidos).

O modelo agora devolve só a citação literal; o offset é calculado aqui, com `str.find`,
que é exato por construção. Citação que não aparece no documento não vira span: um
trecho que não está no texto não é evidência verificável, é paráfrase — quem chama conta
essas como métrica de qualidade em vez de gravá-las como proveniência.
"""

from __future__ import annotations

import re

_ESPACOS = re.compile(r"\s+")


def localizar(texto: str, citacao: str) -> tuple[int, int] | None:
    """`(inicio, fim)` da primeira ocorrência de `citacao` em `texto`, ou None.

    Tenta o casamento exato primeiro; se falhar, normaliza espaços em branco (o modelo
    costuma devolver a citação com a quebra de linha trocada por espaço) e procura de
    novo, mapeando o resultado de volta para os índices do texto ORIGINAL — nunca os do
    texto normalizado, que não serviriam para destacar nada.
    """
    if not texto or not citacao:
        return None

    alvo = citacao.strip()
    if not alvo:
        return None

    inicio = texto.find(alvo)
    if inicio >= 0:
        return inicio, inicio + len(alvo)

    return _localizar_com_espacos_flexiveis(texto, alvo)


def _localizar_com_espacos_flexiveis(texto: str, citacao: str) -> tuple[int, int] | None:
    """Casa a citação tratando qualquer corrida de espaço/quebra como equivalente."""
    partes = [re.escape(p) for p in _ESPACOS.split(citacao) if p]
    if not partes:
        return None
    padrao = re.compile(r"\s+".join(partes))
    achado = padrao.search(texto)
    return (achado.start(), achado.end()) if achado else None
