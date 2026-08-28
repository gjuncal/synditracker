"""Classificador do Sorter. IMPLEMENTACAO_DESCOBERTA.md §5.2/§7.1.

Só chama `llm/client.py::extract()` — a única porta de saída para qualquer LLM do
projeto (IMPLEMENTACAO_DESCOBERTA.md §0, regra 3). Não toca o banco; auditoria
(`llm/audit.py`) é responsabilidade de quem chama, que é quem sabe o `run_id`/
`documento_id` — mesma separação de `_process_tier1`/`_process_tier2` em cli.py.
"""

from __future__ import annotations

from pathlib import Path

from synditracker.coding.codebook import Codebook
from synditracker.llm.client import LLMResult, extract
from synditracker.llm.prompts import versao
from synditracker.llm.router import TierAlvo
from synditracker.sort.schemas import AcaoClassificada, construir_schema


def categorias_para_prompt(codebook: Codebook) -> list[dict[str, str]]:
    """Mesma ordem de `codebook.camada_a` sempre — é o que garante que o prefixo do
    prompt renderiza byte-idêntico entre chamadas (cache-hit, ver tiers.yaml tier 4)."""
    return [
        {"id": c.id, "rotulo_pt": c.rotulo_pt, "definicao": c.definicao}
        for c in codebook.camada_a
    ]


def versao_prompt(*, codebook: Codebook, prompts_dir: Path, prompt_nome: str) -> str:
    """Identidade do instrumento deste tier — o que vai para `llm_call.prompt_versao`.

    `categorias` é a parte ESTÁVEL do contexto: ela vem do codebook, é a mesma para
    todo documento da execução, e é o que muda quando alguém edita uma definição de
    categoria. `idioma`/`titulo`/`texto` ficam de fora porque são o documento sob
    análise — incluí-los daria uma versão por documento, que não identifica instrumento
    nenhum. Quem sabe fazer essa separação é este módulo, que monta o contexto; por
    isso a função mora aqui e não em `llm/prompts.py`."""
    return versao(prompts_dir, prompt_nome, {"categorias": categorias_para_prompt(codebook)})


def classificar(
    *,
    codebook: Codebook,
    idioma: str,
    titulo: str | None,
    texto: str,
    alvo: TierAlvo,
    prompt_nome: str,
    prompts_dir: Path,
    api_key: str | None,
    max_retries: int = 2,
) -> LLMResult[AcaoClassificada]:
    schema = construir_schema(codebook)
    contexto: dict[str, object] = {
        "categorias": categorias_para_prompt(codebook),
        "idioma": idioma,
        "titulo": titulo,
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
