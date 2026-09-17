"""Matriz versionada de candidatos do benchmark M5."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, model_validator
from yaml.error import YAMLError


class MatrizError(ValueError):
    pass


class PrecoEndpoint(BaseModel):
    """Preço USD por milhão de tokens para um endpoint/upstream específico."""

    model_config = ConfigDict(extra="forbid")

    input_cache_miss: float = Field(ge=0)
    input_cache_hit: float | None = Field(default=None, ge=0)
    output: float = Field(ge=0)
    verificado_em: date
    fonte: HttpUrl


class CandidatoLLM(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    papel: Literal["incumbent", "desafiante", "forte_arbitro"]
    provider: Literal["openrouter", "deepseek", "openai"]
    endpoint: HttpUrl
    modelo: str
    upstream_exigido: str
    modo_structured_output: Literal["tools", "json_schema_strict"]
    mode_instructor: str = "TOOLS"
    tarefas: frozenset[Literal["tier1", "tier2", "sort"]]
    timeout_s: float = Field(gt=0)
    max_tokens: int = Field(gt=0)
    max_retries: int = Field(default=1, ge=0, le=5)
    temperatura: float | None = Field(default=None, ge=0, le=2)
    reasoning: str | None = None
    permitir_fallback: bool = False
    exigir_parametros: bool = True
    data_collection: Literal["allow", "deny"] = "deny"
    disponibilidade: Literal["disponivel", "indisponivel"]
    disponibilidade_verificada_em: date
    fonte_disponibilidade: HttpUrl
    preco: PrecoEndpoint
    observacoes: str = ""

    @model_validator(mode="after")
    def validar_benchmark_controlado(self) -> CandidatoLLM:
        texto = f"{self.provider}/{self.modelo}/{self.upstream_exigido}".casefold()
        if "anthropic" in texto or "claude" in texto:
            raise ValueError("provedores/modelos Anthropic são proibidos neste projeto")
        if self.permitir_fallback:
            raise ValueError("benchmark não permite fallback de provider")
        if not self.upstream_exigido.strip():
            raise ValueError("benchmark exige upstream fixo")
        if not self.tarefas:
            raise ValueError("candidato precisa declarar ao menos uma tarefa")
        return self

    @property
    def request_options(self) -> dict[str, object]:
        """Opções OpenRouter que impedem troca silenciosa de upstream."""
        opcoes: dict[str, object] = {}
        if self.temperatura is not None:
            opcoes["temperature"] = self.temperatura
        if self.provider == "openrouter":
            extra_body: dict[str, object] = {
                "provider": {
                    "only": [self.upstream_exigido],
                    "allow_fallbacks": False,
                    "require_parameters": self.exigir_parametros,
                    "data_collection": self.data_collection,
                }
            }
            if self.reasoning is not None:
                extra_body["reasoning"] = {"effort": self.reasoning}
            opcoes["extra_body"] = extra_body
        return opcoes


class MatrizLLM(BaseModel):
    model_config = ConfigDict(extra="forbid")

    versao: str
    congelada_em: date
    candidatos: tuple[CandidatoLLM, ...]

    @model_validator(mode="after")
    def validar_matriz(self) -> MatrizLLM:
        ids = [candidato.id for candidato in self.candidatos]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de candidato duplicados")
        if sum(candidato.papel == "incumbent" for candidato in self.candidatos) != 1:
            raise ValueError("matriz deve ter exatamente um incumbent")
        return self

    def candidato(self, candidato_id: str) -> CandidatoLLM:
        for candidato in self.candidatos:
            if candidato.id == candidato_id:
                return candidato
        raise MatrizError(f"candidato '{candidato_id}' não existe na matriz {self.versao}")


def carregar_matriz(path: Path) -> MatrizLLM:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return MatrizLLM.model_validate(raw)
    except (OSError, YAMLError, ValidationError) as exc:
        raise MatrizError(f"matriz de LLMs inválida ({path}):\n{exc}") from exc
