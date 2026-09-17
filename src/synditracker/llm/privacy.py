"""Limites de privacidade aplicados antes de qualquer chamada a LLM."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from synditracker.llm.router import TierAlvo

# A aplicação não aceita endpoints arbitrários no YAML. Adicionar um provedor exige
# Review its data-retention policy and update M6_OPERATIONS.md.
PROVEDORES_PERMITIDOS = frozenset({"openrouter", "deepseek", "openai"})

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_TELEFONE = re.compile(r"(?<!\w)(?:\+?\d[\d .()/-]{7,}\d)(?!\w)")
_CPF = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")


def validar_provedor(alvo: TierAlvo) -> None:
    if alvo.provider not in PROVEDORES_PERMITIDOS:
        permitidos = ", ".join(sorted(PROVEDORES_PERMITIDOS))
        raise ValueError(f"provider '{alvo.provider}' não está na allowlist ({permitidos})")


def redigir_texto(texto: str) -> str:
    """Remove identificadores de contato que não ajudam a classificar a ação."""
    texto = _EMAIL.sub("[e-mail removido]", texto)
    texto = _CPF.sub("[CPF removido]", texto)
    return _TELEFONE.sub("[telefone removido]", texto)


def redigir_contexto(valor: Any) -> Any:
    """Preserva estrutura de prompt, mas não envia contatos pessoais desnecessários."""
    if isinstance(valor, str):
        return redigir_texto(valor)
    if isinstance(valor, Mapping):
        return {chave: redigir_contexto(item) for chave, item in valor.items()}
    if isinstance(valor, list):
        return [redigir_contexto(item) for item in valor]
    if isinstance(valor, tuple):
        return tuple(redigir_contexto(item) for item in valor)
    return valor


def opcoes_privacidade(alvo: TierAlvo) -> dict[str, object]:
    """Solicita ZDR onde a API do provedor declara suporte a essa opção."""
    if alvo.provider == "openrouter" and alvo.zero_data_retention:
        # A SDK OpenAI envia extensões específicas do provedor em `extra_body`.
        return {"extra_body": {"provider": {"data_collection": "deny"}}}
    return {}
