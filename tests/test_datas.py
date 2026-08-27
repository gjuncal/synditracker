"""Normalização das datas vindas do LLM — extract/datas.py.

Regressão de 2026-08-25: `ExtracaoEvento.data_evento` é texto livre, o modelo devolveu
"2025-07" (precisão parcial), o valor foi gravado em `evento.data_inicio` e a cadeia
inteira da UI morreu com `Invalid isoformat string: '2025-07'` — porque
`resolve/blocking.py` e `campaign/link.py` fazem `date.fromisoformat(valor[:10])`, e
cortar "2025-07" em 10 caracteres devolve "2025-07" de novo.
"""

from __future__ import annotations

import pytest

from synditracker.extract.datas import normalizar_data_iso
from synditracker.resolve.blocking import DataDeEventoInvalida, chave_bloco


@pytest.mark.parametrize(
    ("entrada", "esperado"),
    [
        ("2025-07-14", "2025-07-14"),
        ("2025-07-14T10:30:00+00:00", "2025-07-14"),  # ISO com horário
        ("  2025-07-14  ", "2025-07-14"),
        ("2025-07", None),  # o caso que quebrou
        ("2025", None),
        ("julho de 2025", None),
        ("2025-13-01", None),  # mês inexistente
        ("", None),
        (None, None),
    ],
)
def test_normaliza_ou_descarta(entrada: str | None, esperado: str | None) -> None:
    assert normalizar_data_iso(entrada) == esperado


def test_precisao_parcial_nao_vira_data_inventada() -> None:
    """Completar "2025-07" para "2025-07-01" fabricaria um dia que a fonte não afirma —
    e a janela de campanha trataria esse dia como fato."""
    assert normalizar_data_iso("2025-07") is None


def test_chave_bloco_sinaliza_data_invalida_em_vez_de_quebrar_generico() -> None:
    """Quem chama precisa conseguir PULAR o evento; antes vinha um ValueError genérico
    do `fromisoformat`, indistinguível de qualquer outro erro, e o estágio caía."""
    with pytest.raises(DataDeEventoInvalida):
        chave_bloco(empresa_id=1, pais="BR", data_evento="2025-07")
