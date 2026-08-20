"""Renderização de prompts a partir de templates Jinja externos.

Regra de construção (IMPLEMENTATION_PLAN.md §4.4): todo template segue prefixo estável
primeiro (instruções, codebook, few-shot), documento variável por último — para o cache
automático de prefixo da DeepSeek funcionar (hit é 50x mais barato que miss).
"""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, TemplateNotFound
from jinja2 import TemplateError as JinjaTemplateError


class PromptError(Exception):
    pass


def _ambiente(prompts_dir: Path) -> Environment:
    return Environment(
        loader=FileSystemLoader(str(prompts_dir)),
        undefined=StrictUndefined,  # variável faltando no contexto = erro alto, não "" silencioso
        trim_blocks=True,
        lstrip_blocks=True,
    )


def renderizar(prompts_dir: Path, template_nome: str, contexto: dict[str, object]) -> str:
    ambiente = _ambiente(prompts_dir)
    try:
        template = ambiente.get_template(template_nome)
    except TemplateNotFound as exc:
        raise PromptError(f"template não encontrado: {template_nome} em {prompts_dir}") from exc
    try:
        return template.render(**contexto)
    except JinjaTemplateError as exc:
        raise PromptError(f"erro ao renderizar {template_nome}: {exc}") from exc
