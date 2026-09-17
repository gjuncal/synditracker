"""Carrega e valida config/sindical/codebook.yaml.

A partir da Fase 0 (M0), este módulo também é a autoridade de vocabulário: qualquer
código que grave `codificacao.valor`/`subdimensao` deve validar contra
`Codebook.valores_camada_*` / `Codebook.subdimensao_valida` antes de escrever
(IMPLEMENTATION_PLAN.md §3.2, invariante "codificacao.valor ∈ vocabulário do codebook").
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, ValidationError, model_validator

PesoAnalitico = Literal["alto", "medio", "baixo"]
Modo = Literal["mobiliza", "constroi", "converte"]


class CodebookError(Exception):
    pass


class ItemCamadaA(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    rotulo_pt: str
    definicao: str
    exemplos_positivos: list[str] = []
    exemplos_negativos: list[str] = []


class SubdimensaoCamadaB(BaseModel):
    """Refinamento opcional de um recurso — granularidade 'híbrida' decidida no M0:
    todo evento grava sempre o recurso-base; a subdimensão é anotada quando o texto
    permite a precisão, sem ser exigida (IMPLEMENTATION_PLAN.md §10 bloqueio 1)."""

    model_config = ConfigDict(extra="forbid")
    id: str
    rotulo_pt: str
    definicao: str


class RecursoCamadaB(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    rotulo_pt: str
    definicao: str
    subdimensoes: list[SubdimensaoCamadaB] = []


class CamadaB(BaseModel):
    model_config = ConfigDict(extra="forbid")
    modos: list[Modo]
    recursos: list[RecursoCamadaB]


class CapacidadeCamadaC(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    rotulo_pt: str
    definicao: str
    peso_analitico: PesoAnalitico


class CamadaC(BaseModel):
    model_config = ConfigDict(extra="forbid")
    capacidades: list[CapacidadeCamadaC]


class ConfiabilidadeConfig(BaseModel):
    model_config = ConfigDict(extra="allow")


class Codebook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    versao: str
    granularidade_decidida: bool = False
    regras_desambiguacao: list[str] = []
    camada_a: list[ItemCamadaA]
    camada_b: CamadaB
    camada_c: CamadaC
    confiabilidade: ConfiabilidadeConfig

    @model_validator(mode="after")
    def _ids_unicos(self) -> Codebook:
        ids_a = [item.id for item in self.camada_a]
        if len(ids_a) != len(set(ids_a)):
            raise ValueError("ids duplicados na camada_a")
        ids_b = [r.id for r in self.camada_b.recursos]
        if len(ids_b) != len(set(ids_b)):
            raise ValueError("ids duplicados na camada_b.recursos")
        ids_c = [c.id for c in self.camada_c.capacidades]
        if len(ids_c) != len(set(ids_c)):
            raise ValueError("ids duplicados na camada_c.capacidades")

        ids_sub_todas: list[str] = []
        for recurso in self.camada_b.recursos:
            ids_sub = [s.id for s in recurso.subdimensoes]
            if len(ids_sub) != len(set(ids_sub)):
                raise ValueError(f"ids duplicados nas subdimensões de '{recurso.id}'")
            ids_sub_todas.extend(ids_sub)
        if len(ids_sub_todas) != len(set(ids_sub_todas)):
            raise ValueError("ids de subdimensão repetidos entre recursos diferentes")
        return self

    def valores_camada_a(self) -> set[str]:
        return {item.id for item in self.camada_a}

    def valores_camada_b(self) -> set[str]:
        return {r.id for r in self.camada_b.recursos}

    def valores_camada_c(self) -> set[str]:
        return {c.id for c in self.camada_c.capacidades}

    def recurso_camada_b(self, recurso_id: str) -> RecursoCamadaB | None:
        return next((r for r in self.camada_b.recursos if r.id == recurso_id), None)

    def subdimensoes_de(self, recurso_id: str) -> list[SubdimensaoCamadaB]:
        recurso = self.recurso_camada_b(recurso_id)
        return list(recurso.subdimensoes) if recurso is not None else []

    def subdimensao_valida(self, recurso_id: str, subdimensao_id: str) -> bool:
        return any(s.id == subdimensao_id for s in self.subdimensoes_de(recurso_id))


def load_codebook(path: Path) -> Codebook:
    if not path.exists():
        raise CodebookError(f"codebook não encontrado: {path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    try:
        return Codebook.model_validate(raw)
    except ValidationError as exc:
        raise CodebookError(f"codebook.yaml inválido ({path}):\n{exc}") from exc


def categorias_para_prompt(codebook: Codebook) -> list[dict[str, object]]:
    """Representação única da Camada A usada por Sorter e Tier 2."""
    return [
        {
            "id": item.id,
            "rotulo_pt": item.rotulo_pt,
            "definicao": item.definicao,
            "exemplos_positivos": list(item.exemplos_positivos),
            "exemplos_negativos": list(item.exemplos_negativos),
        }
        for item in codebook.camada_a
    ]


def contexto_camada_a_para_prompt(codebook: Codebook) -> dict[str, object]:
    """Parte estável do instrumento de Camada A, incluída também no hash do prompt."""
    return {
        "categorias": categorias_para_prompt(codebook),
        "regras_desambiguacao": list(codebook.regras_desambiguacao),
    }
