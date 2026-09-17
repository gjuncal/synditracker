"""Contrato de saída do Sorter. IMPLEMENTACAO_DESCOBERTA.md §4/§7.2, PRECOLETA.md §5.1.

`AcaoClassificada` é o dataset analisável que "trabalho de dados futuro" exige — não
texto classificado solto. Duas disciplinas herdadas das decisões travadas do projeto,
que este schema não afrouxa:

- `e_transnacional_aparente` é SINAL de priorização, nunca gravado como decisão — a
  decisão travada nº 3 diz que transnacionalidade é derivada por junção
  (`campaign/link.py`), nunca extraída de documento isolado.
- `spans_evidencia` é obrigatório (`min_length=1`) — sem span não há Camada B
  defensável (decisão travada nº 4). A exigência mora na fronteira de validação, não
  depende do prompt ter sido persuasivo: `instructor` faz o LLM tentar de novo quando o
  schema falha.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model, model_validator

from synditracker.coding.codebook import Codebook
from synditracker.models import Nivel, TipoOrganizacao


class Span(BaseModel):
    """O LLM devolve SÓ `texto` — a citação literal. `inicio`/`fim` existem para o
    gold standard (`gold/eventos/*.json`, onde os offsets foram conferidos por humano) e
    para quem já tem a posição; o pipeline NÃO pede ao modelo que os calcule e os
    recalcula com `extract/spans.py`. Pedir contagem de caractere ao LLM dava número
    inventado E custava 7-10× mais tokens de raciocínio — medição no módulo."""

    model_config = ConfigDict(extra="forbid")
    texto: str
    inicio: int | None = Field(
        default=None, ge=0, description="NÃO PREENCHER — calculado no código."
    )
    fim: int | None = Field(
        default=None, ge=0, description="NÃO PREENCHER — calculado no código."
    )


class Ator(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nome: str = Field(description="Nome da organização/sindicato. Nunca nome de indivíduo.")
    nivel: Nivel
    tipo: TipoOrganizacao = "sindicato"
    papel: str | None = None


class AlvoExtraido(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tipo: Literal["empresa", "setor", "estado", "nenhum"]
    nome: str | None = None
    pais: str | None = None


class AcaoClassificada(BaseModel):
    """Classe-base — `repertorio` aqui é `str` sem restrição de enum. Uso real passa
    por `construir_schema(codebook)`, que gera a subclasse com o enum das categorias
    REAIS do codebook.yaml carregado (nunca hardcoded — ver módulo)."""

    model_config = ConfigDict(extra="forbid")

    e_acao_sindical: bool
    confianca: float = Field(ge=0.0, le=1.0)

    repertorio: str
    repertorio_confianca: float = Field(ge=0.0, le=1.0)
    descricao_do_tipo: str | None = Field(
        default=None, description="Obrigatório quando repertorio='outro' — descreva o tipo "
        "de ação em 1 frase curta, mesmo que não caiba em nenhuma categoria conhecida."
    )

    alvo: AlvoExtraido
    setor: str | None = None
    atores: list[Ator] = Field(default_factory=list)
    paises: list[str] = Field(default_factory=list, description="ISO 3166-1 alpha-2.")
    cidade: str | None = None
    escala: str | None = None
    data_inicio: str | None = None
    data_fim: str | None = None

    e_transnacional_aparente: bool = Field(
        default=False,
        description="SINAL de priorização para revisão humana — NUNCA vira "
        "campanha.e_transnacional diretamente. Isso é decidido por junção entre "
        "eventos (campaign/link.py), nunca por um documento isolado.",
    )
    spans_evidencia: list[Span] = Field(min_length=1)

    @model_validator(mode="after")
    def _outro_exige_descricao(self) -> AcaoClassificada:
        if self.repertorio == "outro" and not self.descricao_do_tipo:
            raise ValueError(
                "repertorio='outro' exige descricao_do_tipo — é a matéria-prima da "
                "detecção de novidade (sort/novelty.py); sem ela a descoberta se perde"
            )
        return self


def construir_schema(codebook: Codebook) -> type[AcaoClassificada]:
    """Subclasse com `repertorio` restrito às categorias do codebook carregado —
    categoria nova em codebook.yaml propaga sozinha para o schema e o prompt; enum
    duplicado à mão em Python seria garantia de divergência silenciosa."""
    ids = tuple(codebook.valores_camada_a())
    repertorio_literal = Literal[ids]  # type: ignore[valid-type]
    return create_model(
        "AcaoClassificadaComCodebook",
        __base__=AcaoClassificada,
        repertorio=(repertorio_literal, ...),
    )
