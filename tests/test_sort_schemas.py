"""IMPLEMENTACAO_DESCOBERTA.md §7.2/§9 — o schema dinâmico do Sorter, construído a
partir do codebook.yaml real: repertório restrito às categorias reais, "outro" exige
descrição, span obrigatório."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from synditracker.coding.codebook import load_codebook
from synditracker.settings import get_settings
from synditracker.sort.schemas import AlvoExtraido, Span, construir_schema


def _schema():
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    return construir_schema(codebook), codebook


def _base_kwargs(repertorio: str, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "e_acao_sindical": True,
        "confianca": 0.9,
        "repertorio": repertorio,
        "repertorio_confianca": 0.8,
        "alvo": AlvoExtraido(tipo="nenhum"),
        "spans_evidencia": [Span(inicio=0, fim=5, texto="greve")],
    }
    base.update(overrides)
    return base


def test_repertorio_aceita_categoria_real_do_codebook() -> None:
    Schema, _ = _schema()
    obj = Schema(**_base_kwargs("greve_total"))
    assert obj.repertorio == "greve_total"


def test_repertorio_rejeita_categoria_inventada() -> None:
    Schema, _ = _schema()
    with pytest.raises(ValidationError):
        Schema(**_base_kwargs("categoria_que_nao_existe"))


def test_outro_sem_descricao_e_rejeitado() -> None:
    Schema, _ = _schema()
    with pytest.raises(ValidationError, match="descricao_do_tipo"):
        Schema(**_base_kwargs("outro"))


def test_outro_com_descricao_e_aceito() -> None:
    Schema, _ = _schema()
    obj = Schema(**_base_kwargs("outro", descricao_do_tipo="assembleia geral extraordinária"))
    assert obj.repertorio == "outro"


def test_span_e_obrigatorio() -> None:
    Schema, _ = _schema()
    kwargs = _base_kwargs("greve_total")
    kwargs["spans_evidencia"] = []
    with pytest.raises(ValidationError):
        Schema(**kwargs)


def test_schema_tem_todas_categorias_do_codebook_no_enum() -> None:
    Schema, codebook = _schema()
    enum_schema = Schema.model_json_schema()["properties"]["repertorio"]["enum"]
    assert set(enum_schema) == codebook.valores_camada_a()
