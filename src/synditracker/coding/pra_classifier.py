"""Orquestra as chamadas de LLM que propõem Camada B/C. DESIGN.md §6.

Só chama `llm/client.py::extract()` — a única porta de saída para qualquer LLM do
projeto. Não toca o banco; auditoria (`llm/audit.py`) é responsabilidade de quem chama,
mesma separação de `sort/classifier.py` e `_process_tier1`/`_process_tier2` em cli.py.

Os schemas de `coding/pra_schemas.py` são gerados dinamicamente por closure (não por
`create_model`/subclasse, ao contrário de `sort/schemas.py`) — a validação cruzada
recurso→subdimensão precisa fechar sobre o `Codebook` carregado, e a composição com
`create_model` para um campo de LISTA de submodelo dinamicamente validado ficaria mais
frágil que o ganho de tipagem estática valeria. Por isso `_ResultadoCamadaBProtocol` /
`_ResultadoCamadaCProtocol` abaixo: dão a quem chama exatamente os campos que precisa
acessar (`recursos`/`capacidades`/`confianca`), sem prometer mais tipagem do que a
composição dinâmica pode garantir em tempo de checagem estática.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from synditracker.coding.codebook import Codebook
from synditracker.coding.pra_schemas import construir_schema_camada_b, construir_schema_camada_c
from synditracker.llm.client import LLMResult, extract
from synditracker.llm.prompts import versao
from synditracker.llm.router import TierAlvo


class ResultadoCamadaBProtocol(Protocol):
    """`resultado.dado` satisfaz isto em runtime (é a saída de
    `construir_schema_camada_b`) — usado por quem chama para tipar o acesso a
    `.recursos`/`.confianca` sem prometer mais do que a composição dinâmica de schema
    consegue garantir estaticamente (ver docstring do módulo)."""

    recursos: list[Any]
    estado: str
    justificativa_estado: str
    confianca: float


class ResultadoCamadaCProtocol(Protocol):
    capacidades: list[Any]
    confianca: float


def recursos_para_prompt(codebook: Codebook) -> list[dict[str, object]]:
    return [
        {
            "id": r.id,
            "rotulo_pt": r.rotulo_pt,
            "definicao": r.definicao,
            "subdimensoes": [
                {"id": s.id, "rotulo_pt": s.rotulo_pt, "definicao": s.definicao}
                for s in r.subdimensoes
            ],
        }
        for r in codebook.camada_b.recursos
    ]


def capacidades_para_prompt(codebook: Codebook) -> list[dict[str, object]]:
    return [
        {
            "id": c.id,
            "rotulo_pt": c.rotulo_pt,
            "definicao": c.definicao,
            "peso_analitico": c.peso_analitico,
        }
        for c in codebook.camada_c.capacidades
    ]


def versao_prompt_camada_b(*, codebook: Codebook, prompts_dir: Path, prompt_nome: str) -> str:
    """Ver `sort/classifier.py::versao_prompt` — mesma separação, estável = `recursos`
    (taxonomia PRA do codebook), variável = o evento sob codificação."""
    return versao(prompts_dir, prompt_nome, {"recursos": recursos_para_prompt(codebook)})


def versao_prompt_camada_c(*, codebook: Codebook, prompts_dir: Path, prompt_nome: str) -> str:
    """Estável = `capacidades`; variável = a campanha sob codificação."""
    return versao(prompts_dir, prompt_nome, {"capacidades": capacidades_para_prompt(codebook)})


def classificar_camada_b(
    *,
    codebook: Codebook,
    repertorio: str,
    atores: list[dict[str, str]],
    paises: list[str],
    texto: str,
    alvo: TierAlvo,
    prompt_nome: str,
    prompts_dir: Path,
    api_key: str | None,
    max_retries: int = 2,
) -> LLMResult[BaseModel]:
    schema = construir_schema_camada_b(codebook)
    contexto: dict[str, object] = {
        "recursos": recursos_para_prompt(codebook),
        "repertorio": repertorio,
        "atores": atores,
        "paises": paises,
        "texto": texto,
    }
    return extract(
        schema,
        contexto,
        alvo,
        prompt_nome=prompt_nome,
        prompts_dir=prompts_dir,
        api_key=api_key,
        max_retries=max_retries,
    )


def classificar_camada_c(
    *,
    codebook: Codebook,
    alvo_descricao: str,
    paises: list[str],
    evidencia_coordenacao: str,
    evidencias: list[dict[str, object]],
    alvo: TierAlvo,
    prompt_nome: str,
    prompts_dir: Path,
    api_key: str | None,
    max_retries: int = 2,
) -> LLMResult[BaseModel]:
    schema = construir_schema_camada_c(codebook)
    contexto: dict[str, object] = {
        "capacidades": capacidades_para_prompt(codebook),
        "alvo": alvo_descricao,
        "paises": paises,
        "evidencia_coordenacao": evidencia_coordenacao,
        "evidencias": evidencias,
    }
    return extract(
        schema,
        contexto,
        alvo,
        prompt_nome=prompt_nome,
        prompts_dir=prompts_dir,
        api_key=api_key,
        max_retries=max_retries,
    )
