"""Tradução de consulta em sintaxe GDELT para busca simples.

`consultas.yaml` é escrito na sintaxe do GDELT — é o provedor original e o de semântica
mais rica. Todo provedor que entra depois precisa da mesma tradução, então ela vive aqui
em vez de dentro de um provedor específico: `bing.py` e `mediacloud.py` importam daqui.

A tradução tem PERDA, e a perda é declarada em vez de silenciosa. Foi a lição de
2026-08-26, quando descobrimos que a modalidade de Consulta nunca tinha funcionado —
entre as causas, um operador que a API recusava e ninguém notou porque a falha parecia
erro de rede (MELHORIAS_DESCOBERTA.md §4c).
"""

from __future__ import annotations

import re

# `repeat2:`/`near20:` são prefixos de uma frase entre aspas — some o prefixo, fica a
# frase, que qualquer buscador entende. `theme:` some inteiro: é taxonomia semântica
# própria do GDELT, sem equivalente em buscador de texto.
_PREFIXO_DE_FRASE = re.compile(r'\b(?:repeat\d+|near\d+):(?=")')
_THEME = re.compile(r"\btheme:\S+\s*")
_SOURCECOUNTRY = re.compile(r"\bsourcecountry:([A-Za-z]{2})\s*")
_SOURCELANG = re.compile(r"\bsourcelang:\S+\s*")
_ESPACOS = re.compile(r"\s{2,}")


def para_busca_simples(consulta: str) -> tuple[str, str | None]:
    """Consulta GDELT -> (texto para busca comum, código de país extraído ou None).

    O país sai do texto e volta separado porque cada provedor o expressa de um jeito
    (o Bing usa `mkt`, por exemplo) — deixá-lo embutido faria o buscador procurar a
    string "sourcecountry:BR" dentro das notícias.
    """
    achado = _SOURCECOUNTRY.search(consulta)
    pais = achado.group(1).upper() if achado else None

    texto = _SOURCECOUNTRY.sub("", consulta)
    texto = _SOURCELANG.sub("", texto)
    texto = _THEME.sub("", texto)
    texto = _PREFIXO_DE_FRASE.sub("", texto)
    return _ESPACOS.sub(" ", texto).strip(), pais
