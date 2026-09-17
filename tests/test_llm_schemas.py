from __future__ import annotations

import pytest
from pydantic import ValidationError

from synditracker.coding.codebook import load_codebook
from synditracker.llm.schemas import construir_schema_extracao
from synditracker.settings import get_settings


def _base() -> dict[str, object]:
    return {
        "tipo_repertorio": "greve_total",
        "paises": ["BR"],
        "organizacoes_atores": [],
        "empresas_alvo": [],
        "resumo": "Trabalhadores realizaram uma greve.",
        "spans_evidencia": [],
        "confianca": 0.8,
    }


def test_tier2_usa_enum_do_codebook_e_outro_exige_descricao() -> None:
    codebook = load_codebook(get_settings().codebook_path)
    Schema = construir_schema_extracao(codebook)

    with pytest.raises(ValidationError):
        Schema.model_validate({**_base(), "tipo_repertorio": "categoria_inventada"})
    with pytest.raises(ValidationError, match="exige descricao_do_tipo"):
        Schema.model_validate({**_base(), "tipo_repertorio": "outro"})

    resultado = Schema.model_validate(
        {
            **_base(),
            "tipo_repertorio": "outro",
            "descricao_do_tipo": "assembleia sindical deliberativa",
        }
    )
    assert resultado.descricao_do_tipo == "assembleia sindical deliberativa"
