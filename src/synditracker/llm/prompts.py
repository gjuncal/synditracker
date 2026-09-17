"""Renderização de prompts a partir de templates Jinja externos.

Regra de construção (IMPLEMENTATION_PLAN.md §4.4): todo template segue prefixo estável
primeiro (instruções, codebook, few-shot), documento variável por último — para o cache
automático de prefixo da DeepSeek funcionar (hit é 50x mais barato que miss).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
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


def versao(
    prompts_dir: Path,
    template_nome: str,
    contexto_estavel: Mapping[str, object] | None = None,
) -> str:
    """Identidade do INSTRUMENTO que produziu uma medida: `"<template>@<hash12>"`.

    Antes disto, `llm_call.prompt_versao` guardava o NOME DO ARQUIVO
    (`prompt_versao=tier1.prompt` em jobs/stages.py). Enquanto o prompt fosse fixo o
    nome bastava; no momento em que ele passa a carregar qualquer coisa derivada de
    dado — categorias do codebook, e mais adiante exemplos ratificados — toda linha de
    `llm_call` continuaria afirmando `"tier2_extracao.jinja"` com o instrumento mudando
    por baixo, e o `eval` compararia números produzidos por réguas diferentes sem que
    nada apontasse a troca. É pré-requisito de qualquer laço de aprendizado, não
    detalhe de auditoria.

    O hash cobre **o prompt menos o documento**: os bytes do template mais o
    `contexto_estavel` que quem chama declara. A separação é responsabilidade de quem
    monta o contexto (`sort/classifier.py`, `coding/pra_classifier.py`), não daqui —
    é lá que se sabe que `categorias` é estável e `texto` é o documento sob análise.
    Tier 1 passa contexto estável vazio; Tier 2 inclui o instrumento de categorias
    carregado do codebook. Assim, uma revisão da régua muda a versão registrada sem
    misturar o texto particular de cada documento no hash.

    Hash do FONTE, não do render: renderizar exigiria inventar valor para as variáveis
    do documento, e um sentinela de string quebra em `{% for a in atores %}{{ a.nome }}`
    sob `StrictUndefined`. Ler os bytes é exato e não custa render.

    Limite conhecido: um `{% include %}` mudaria o prompt sem mudar este hash. Nenhum
    template usa include hoje; se algum passar a usar, o incluído precisa entrar aqui.
    """
    caminho = prompts_dir / template_nome
    try:
        fonte = caminho.read_bytes()
    except OSError as exc:
        raise PromptError(f"template não encontrado: {template_nome} em {prompts_dir}") from exc

    # `sort_keys` + `default=str`: a serialização precisa ser estável entre execuções,
    # senão o hash muda sozinho e inventa uma troca de instrumento que não houve.
    estavel = json.dumps(
        contexto_estavel or {}, sort_keys=True, ensure_ascii=False, default=str
    ).encode("utf-8")

    # Digests de tamanho fixo compostos, em vez de concatenar os dois com um byte
    # separador: com tamanho fixo não existe par (fonte, estável) diferente que
    # colida por concatenação, e não sobra um byte mágico para explicar depois.
    digest = hashlib.sha256(
        hashlib.sha256(fonte).digest() + hashlib.sha256(estavel).digest()
    ).hexdigest()[:12]
    return f"{template_nome}@{digest}"
