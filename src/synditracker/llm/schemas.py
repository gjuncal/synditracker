"""Schemas Pydantic de saída dos Tiers 1 e 2 da cascata. IMPLEMENTATION_PLAN.md §7 M4.

Nenhum campo aqui representa um indivíduo — mesma restrição estrutural do resto do
projeto (CLAUDE.md, tests/test_lgpd_guard.py). A instrução de não extrair pessoas é
reforçada no prompt (config/sindical/prompts/), mas o schema em si também não tem onde
um nome de pessoa "caberia" de forma natural.

Tier 2 produz uma extração PROPOSTA, ainda não resolvida contra o schema relacional do
banco (organizacao/empresa/evento) — nomes aqui são texto livre do jeito que o LLM leu no
documento. Resolução de entidade (M5) e clusterização de evento (M5) são etapas
posteriores; escrever isso direto em `evento`/`organizacao` a partir do Tier 2 violaria o
princípio Documento ≠ Evento (CLAUDE.md, decisão travada #2).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from synditracker.models import Nivel

TipoRepertorio = Literal[
    "greve_total",
    "greve_parcial",
    "paralisacao",
    "boicote",
    "campanha_denuncia",
    "acordo_marco_global",
    "criacao_de_rede",
    "reuniao_de_rede",
    "queixa_ocde_pcn",
    "queixa_oit",
    "acao_lei_diligencia_devida",
    "coalizao_com_ong",
    "solidariedade_transfronteirica",
    "outro",
]


class ConexaoTeste(BaseModel):
    """Saída do teste de conexão do assistente de primeira execução (tier 6,
    review/routes/comecar.py) — a única chamada do projeto sem propósito analítico,
    só para confirmar que a chave colada funciona antes de gravá-la em `.env`."""

    model_config = ConfigDict(extra="forbid")

    ok: bool = Field(description="Sempre true — só confirma que o serviço respondeu.")


class TriagemResultado(BaseModel):
    """Saída do Tier 1 — mapeia direto para documento.tier1_relevante/tier1_confianca."""

    model_config = ConfigDict(extra="forbid")

    e_acao_sindical: bool = Field(
        description="É uma ação coletiva concreta de trabalhadores/sindicato?"
    )
    confianca: float = Field(ge=0.0, le=1.0)
    justificativa: str = Field(
        description="Frase curta citando o que no texto sustenta a decisão. "
        "Nunca nome de pessoa física."
    )


class SpanEvidencia(BaseModel):
    """O LLM devolve SÓ `texto` — a citação literal. `inicio`/`fim` existem para o
    gold standard (`gold/eventos/*.json`, onde os offsets foram conferidos por humano) e
    para quem já tem a posição; o pipeline NÃO pede ao modelo que os calcule e os
    recalcula com `extract/spans.py`. Pedir contagem de caractere ao LLM dava número
    inventado E custava 7-10× mais tokens de raciocínio — medição no módulo."""

    model_config = ConfigDict(extra="forbid")

    texto: str = Field(description="Trecho literal do documento que evidencia o campo.")
    inicio: int | None = Field(
        default=None, ge=0, description="NÃO PREENCHER — calculado no código."
    )
    fim: int | None = Field(
        default=None, ge=0, description="NÃO PREENCHER — calculado no código."
    )


class AtorExtraido(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str = Field(description="Nome da organização/sindicato. Nunca nome de indivíduo.")
    nivel: Nivel = Field(
        description="internacional (GUF/ITUC), regional (ex.: UNI Americas), "
        "nacional (central/confederação) ou local (sindicato/rede de base)."
    )


class ExtracaoEvento(BaseModel):
    """Saída do Tier 2 — extração proposta, pendente de resolução de entidade (M5).

    `organizacoes_atores` carrega `nivel` porque `organizacao.nivel` é NOT NULL no
    banco (IMPLEMENTATION_PLAN.md §3) — resolve/entities.py (M5) precisa desse valor
    para criar uma organização canônica nova; sem o LLM classificar, o pipeline teria
    que adivinhar, o que contaminaria a hierarquia de atores do schema.
    """

    model_config = ConfigDict(extra="forbid")

    tipo_repertorio: TipoRepertorio
    data_evento: str | None = Field(
        default=None, description="Data do evento em ISO-8601, se identificável no texto."
    )
    paises: list[str] = Field(
        default_factory=list, description="ISO 3166-1 alpha-2 dos países onde o evento ocorreu."
    )
    organizacoes_atores: list[AtorExtraido] = Field(
        default_factory=list, description="Organizações/sindicatos que promovem a ação."
    )
    empresas_alvo: list[str] = Field(
        default_factory=list, description="Nomes de empresas-alvo da ação."
    )
    resumo: str = Field(description="Resumo objetivo do evento em 1-2 frases, sem opinião.")
    spans_evidencia: list[SpanEvidencia] = Field(default_factory=list)
    confianca: float = Field(ge=0.0, le=1.0)
