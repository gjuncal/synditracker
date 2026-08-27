"""Normalização das datas que vêm do LLM. IMPLEMENTATION_PLAN.md §7 M5.

`ExtracaoEvento.data_evento` é texto livre — o schema pede "ISO-8601" no prompt, mas
nada obriga o modelo a obedecer, e ele às vezes devolve precisão parcial ("2025-07",
quando o texto só diz "em julho"). Em 2026-08-25 esse valor foi gravado direto em
`evento.data_inicio` e derrubou a cadeia inteira da UI com `Invalid isoformat string:
'2025-07'` — porque `resolve/blocking.py` e `campaign/link.py` fazem
`date.fromisoformat(valor[:10])` e `"2025-07"[:10]` continua sendo "2025-07".

Regra: só passa data COMPLETA (YYYY-MM-DD, com ou sem horário junto). Precisão parcial
vira `None`, não uma data inventada — completar "2025-07" para "2025-07-01" fabricaria
um dia que a fonte não afirma, e o resto do pipeline (janela de campanha, bucket de
blocagem) trataria esse dia como se fosse fato. `None` já é um estado que todo o
caminho a jusante sabe tratar: o evento entra sem data e o humano decide na revisão.
"""

from __future__ import annotations

from datetime import date


def normalizar_data_iso(valor: str | None) -> str | None:
    """`YYYY-MM-DD` quando o valor é uma data completa válida, senão `None`."""
    if not valor:
        return None
    candidato = valor.strip()[:10]
    try:
        return date.fromisoformat(candidato).isoformat()
    except ValueError:
        return None
