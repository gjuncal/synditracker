"""coding/pra_schemas.py — schemas dinâmicos de Camada B/C gerados do codebook real.
DESIGN.md §6."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from synditracker.coding.codebook import load_codebook
from synditracker.coding.pra_schemas import construir_schema_camada_b, construir_schema_camada_c
from synditracker.settings import get_settings


def _codebook():
    return load_codebook(get_settings().codebook_path)


def _span() -> dict[str, object]:
    return {"inicio": 0, "fim": 5, "texto": "greve"}


def _estado_b_avaliado() -> dict[str, str]:
    return {"estado": "avaliado", "justificativa_estado": "há evidência"}


# ─────────── Camada B ───────────


def test_camada_b_aceita_recurso_real_do_codebook() -> None:
    Schema = construir_schema_camada_b(_codebook())
    obj = Schema(
        **_estado_b_avaliado(),
        recursos=[
            {
                "recurso": "estrutural", "modo": "mobiliza", "justificativa": "t",
                "span_evidencia": _span(),
            }
        ],
        confianca=0.9,
    )
    assert obj.recursos[0].recurso == "estrutural"


def test_camada_b_rejeita_recurso_inventado() -> None:
    Schema = construir_schema_camada_b(_codebook())
    with pytest.raises(ValidationError):
        Schema(
            **_estado_b_avaliado(),
            recursos=[
                {
                    "recurso": "inventado", "modo": "mobiliza", "justificativa": "t",
                    "span_evidencia": _span(),
                }
            ],
            confianca=0.9,
        )


def test_camada_b_rejeita_modo_inventado() -> None:
    Schema = construir_schema_camada_b(_codebook())
    with pytest.raises(ValidationError):
        Schema(
            **_estado_b_avaliado(),
            recursos=[
                {
                    "recurso": "estrutural", "modo": "invade", "justificativa": "t",
                    "span_evidencia": _span(),
                }
            ],
            confianca=0.9,
        )


def test_camada_b_subdimensao_valida_para_o_recurso() -> None:
    Schema = construir_schema_camada_b(_codebook())
    obj = Schema(
        **_estado_b_avaliado(),
        recursos=[
            {
                "recurso": "estrutural", "modo": "mobiliza", "subdimensao": "workplace_bargaining",
                "justificativa": "t", "span_evidencia": _span(),
            }
        ],
        confianca=0.9,
    )
    assert obj.recursos[0].subdimensao == "workplace_bargaining"


def test_camada_b_rejeita_subdimensao_de_outro_recurso() -> None:
    """workplace_bargaining pertence a 'estrutural', não a 'associativo' — a validação
    cruzada tem que pegar isso, não só checar que a subdimensão existe em algum lugar."""
    Schema = construir_schema_camada_b(_codebook())
    with pytest.raises(ValidationError, match="não pertence ao recurso"):
        Schema(
            **_estado_b_avaliado(),
            recursos=[
                {
                    "recurso": "associativo", "modo": "mobiliza",
                    "subdimensao": "workplace_bargaining", "justificativa": "t",
                    "span_evidencia": _span(),
                }
            ],
            confianca=0.9,
        )


def test_camada_b_subdimensao_e_opcional() -> None:
    Schema = construir_schema_camada_b(_codebook())
    obj = Schema(
        **_estado_b_avaliado(),
        recursos=[
            {
                "recurso": "institucional", "modo": "mobiliza", "justificativa": "t",
                "span_evidencia": _span(),
            }
        ],
        confianca=0.9,
    )
    assert obj.recursos[0].subdimensao is None


def test_camada_b_multi_label_aceita_varios_recursos() -> None:
    Schema = construir_schema_camada_b(_codebook())
    obj = Schema(
        **_estado_b_avaliado(),
        recursos=[
            {
                "recurso": "estrutural", "modo": "mobiliza", "justificativa": "t",
                "span_evidencia": _span(),
            },
            {
                "recurso": "associativo", "modo": "mobiliza", "justificativa": "t2",
                "span_evidencia": _span(),
            },
        ],
        confianca=0.9,
    )
    assert len(obj.recursos) == 2


def test_camada_b_lista_vazia_e_rejeitada() -> None:
    Schema = construir_schema_camada_b(_codebook())
    with pytest.raises(ValidationError):
        Schema(**_estado_b_avaliado(), recursos=[], confianca=0.9)


def test_camada_b_nao_avaliavel_aceita_lista_vazia() -> None:
    Schema = construir_schema_camada_b(_codebook())
    obj = Schema(
        estado="nao_avaliavel", justificativa_estado="texto sem detalhe sobre recursos",
        recursos=[], confianca=0.4,
    )
    assert obj.recursos == []


# ─────────── Camada C ───────────


def test_camada_c_aceita_todas_capacidades_avaliadas() -> None:
    codebook = _codebook()
    Schema = construir_schema_camada_c(codebook)
    obj = Schema(
        capacidades=[
            {
                "capacidade": c,
                "estado": "presente" if c == "articulacao" else "nao_avaliavel",
                "justificativa": "t",
                "spans_evidencia": (
                    [{"documento_id": 1, "texto": "coordenação"}]
                    if c == "articulacao" else []
                ),
            }
            for c in codebook.valores_camada_c()
        ],
        confianca=0.85,
    )
    assert len(obj.capacidades) == len(codebook.valores_camada_c())


def test_camada_c_rejeita_lista_incompleta() -> None:
    Schema = construir_schema_camada_c(_codebook())
    with pytest.raises(ValidationError, match="não avaliadas"):
        Schema(
            capacidades=[{
                "capacidade": "articulacao", "estado": "presente", "justificativa": "t",
                "spans_evidencia": [{"documento_id": 1, "texto": "coordenação"}],
            }],
            confianca=0.85,
        )


def test_camada_c_rejeita_capacidade_inventada() -> None:
    Schema = construir_schema_camada_c(_codebook())
    with pytest.raises(ValidationError):
        Schema(
            capacidades=[
                {
                    "capacidade": "inventada", "estado": "presente", "justificativa": "t",
                    "spans_evidencia": [{"documento_id": 1, "texto": "coordenação"}],
                },
            ],
            confianca=0.85,
        )


def test_camada_c_presente_sem_span_e_rejeitado() -> None:
    codebook = _codebook()
    Schema = construir_schema_camada_c(codebook)
    with pytest.raises(ValidationError, match="exige ao menos um span"):
        Schema(
            capacidades=[
                {
                    "capacidade": c,
                    "estado": "presente" if c == "articulacao" else "nao_avaliavel",
                    "justificativa": "t",
                    "spans_evidencia": [],
                }
                for c in codebook.valores_camada_c()
            ],
            confianca=0.85,
        )
