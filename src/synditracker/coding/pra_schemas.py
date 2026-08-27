"""Schemas dinâmicos de codificação PRA — Camadas B e C. DESIGN.md §6.

Camada B — recurso de poder mobilizado/construído/convertido, MULTI-LABEL, nível de
EVENTO (uma greve pode mobilizar estrutural E associativo ao mesmo tempo — a lista é o
ponto, não efeito colateral). Camada C — capacidades, nível de CAMPANHA. Ambos gerados
dinamicamente do `Codebook` carregado, mesmo padrão de `sort/schemas.py`: categoria
nova em codebook.yaml propaga sozinha para o schema e o prompt, sem duplicar enum à
mão em Python (garantia de divergência silenciosa).

**Camadas B e C SEMPRE têm humano na alça** (DESIGN.md §6, "Confiabilidade": "Camadas B
e C sempre com humano na alça"). Estes schemas produzem PROPOSTA, nunca ratificação —
quem chama grava com `codificador_id='pipeline:...'`, e a UI de revisão já mostra
qualquer `codificacao` de camada B/C na lista do evento/campanha correspondente, com
botão de remover. Nenhuma rota nova foi necessária para isso.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from synditracker.coding.codebook import Codebook


class SpanEvidenciaPRA(BaseModel):
    """O LLM devolve SÓ `texto` — a citação literal. `inicio`/`fim` existem para o
    gold standard (`gold/eventos/*.json`, onde os offsets foram conferidos por humano) e
    para quem já tem a posição; o pipeline NÃO pede ao modelo que os calcule e os
    recalcula com `extract/spans.py`. Pedir contagem de caractere ao LLM dava número
    inventado E custava 7-10× mais tokens de raciocínio — medição no módulo."""

    model_config = ConfigDict(extra="forbid")
    texto: str = Field(description="Trecho literal que sustenta o campo.")
    inicio: int | None = Field(
        default=None, ge=0, description="NÃO PREENCHER — calculado no código."
    )
    fim: int | None = Field(
        default=None, ge=0, description="NÃO PREENCHER — calculado no código."
    )


def construir_schema_camada_b(codebook: Codebook) -> type[BaseModel]:
    """Schema restrito às categorias REAIS do `codebook.yaml` carregado — recurso,
    modo e subdimensão (quando existente) viram `Literal` dinâmico. `subdimensao`
    pertencer ao `recurso` escolhido é verificado por `model_validator`, porque a
    relação recurso→subdimensões não é expressável só com tipos (ex.: `workplace_
    bargaining` só é válida sob `estrutural`, nunca sob `associativo`)."""
    recursos_ids = tuple(codebook.valores_camada_b())
    modos_ids = tuple(codebook.camada_b.modos)
    subdim_ids = tuple(s.id for r in codebook.camada_b.recursos for s in r.subdimensoes)

    RecursoLiteral = Literal[recursos_ids]  # type: ignore[valid-type]
    ModoLiteral = Literal[modos_ids]  # type: ignore[valid-type]
    SubdimensaoLiteral = Literal[subdim_ids]  # type: ignore[valid-type]

    class RecursoCamadaBProposto(BaseModel):
        model_config = ConfigDict(extra="forbid")

        recurso: RecursoLiteral
        modo: ModoLiteral
        subdimensao: SubdimensaoLiteral | None = Field(
            default=None,
            description="Refinamento opcional — só preencher quando o texto permitir "
            "a precisão. Vazio é normal e aceitável (granularidade híbrida do codebook).",
        )
        justificativa: str = Field(description="Por que este recurso e este modo — 1 frase.")
        span_evidencia: SpanEvidenciaPRA

        @model_validator(mode="after")
        def _subdimensao_pertence_ao_recurso(self) -> RecursoCamadaBProposto:
            if self.subdimensao and not codebook.subdimensao_valida(
                self.recurso, self.subdimensao
            ):
                raise ValueError(
                    f"subdimensao '{self.subdimensao}' não pertence ao recurso "
                    f"'{self.recurso}' — ver codebook.yaml camada_b"
                )
            return self

    class CodificacaoCamadaBResultado(BaseModel):
        model_config = ConfigDict(extra="forbid")

        recursos: list[RecursoCamadaBProposto] = Field(min_length=1)
        confianca: float = Field(ge=0.0, le=1.0)

    return CodificacaoCamadaBResultado


def construir_schema_camada_c(codebook: Codebook) -> type[BaseModel]:
    """As 4 capacidades são sempre avaliadas explicitamente (`presente: bool` cada),
    não uma lista variável só das "presentes" — assim uma capacidade que o LLM
    esqueceu de considerar fica visível como ausente-por-omissão, não invisível."""
    capacidades_ids = tuple(codebook.valores_camada_c())
    CapacidadeLiteral = Literal[capacidades_ids]  # type: ignore[valid-type]

    class CapacidadeCamadaCProposta(BaseModel):
        model_config = ConfigDict(extra="forbid")

        capacidade: CapacidadeLiteral
        presente: bool
        justificativa: str = Field(description="Por que presente/ausente — 1 frase.")

    class CodificacaoCamadaCResultado(BaseModel):
        model_config = ConfigDict(extra="forbid")

        capacidades: list[CapacidadeCamadaCProposta]
        confianca: float = Field(ge=0.0, le=1.0)

        @model_validator(mode="after")
        def _todas_capacidades_avaliadas(self) -> CodificacaoCamadaCResultado:
            recebidas = {c.capacidade for c in self.capacidades}
            faltando = set(capacidades_ids) - recebidas
            if faltando:
                raise ValueError(f"capacidades não avaliadas: {sorted(faltando)}")
            return self

    return CodificacaoCamadaCResultado
