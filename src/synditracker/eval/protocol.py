"""Protocolos versionados para os benchmarks de recuperação e classificação do M5.

Os dois universos são deliberadamente tipos diferentes. Um evento de referência que a
busca não encontrou não pode desaparecer do denominador de recuperação; um documento
que nunca entrou no pipeline não pode ser usado para culpar ou premiar a LLM.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from yaml.error import YAMLError

from synditracker.eval.harness import GoldEvento

Particao = Literal["ajuste", "calibracao", "teste", "temporal"]
OrigemRotulo = Literal["ia_legado", "humano", "adjudicado"]
TipoFonte = Literal[
    "sindical_grande",
    "sindical_pequena",
    "jornalistica_grande",
    "jornalistica_pequena",
    "institucional",
]
TextoOrigem = Literal["pipeline_bruto", "resumo_legado"]
_TIPOS_FONTE = frozenset(
    {
        "sindical_grande",
        "sindical_pequena",
        "jornalistica_grande",
        "jornalistica_pequena",
        "institucional",
    }
)


class ProtocoloError(ValueError):
    pass


class ItemCorpus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    arquivo: str
    particao: Particao
    familia_documental_id: str
    evento_id: str | None = None
    campanha_id: str | None = None
    idioma: str
    regiao: str | None = None
    tipo_fonte: TipoFonte
    origem_rotulo: OrigemRotulo
    texto_origem: TextoOrigem
    evidencia_suficiente: bool
    positivo: bool
    duplicata: bool = False
    traducao: bool = False
    ambiguo: bool = False
    revisores: tuple[str, ...] = ()
    adjudicacao_id: str | None = None

    @model_validator(mode="after")
    def validar_proveniencia_humana(self) -> ItemCorpus:
        if self.origem_rotulo in {"humano", "adjudicado"} and not self.revisores:
            raise ValueError("rótulo humano/adjudicado exige ao menos um revisor")
        if self.origem_rotulo == "adjudicado" and not self.adjudicacao_id:
            raise ValueError("rótulo adjudicado exige adjudicacao_id")
        if Path(self.arquivo).is_absolute() or ".." in Path(self.arquivo).parts:
            raise ValueError("arquivo deve ser relativo ao manifesto e não pode escapar da pasta")
        return self


class ManifestoCorpus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str
    versao: str
    criado_em: datetime
    congelado_em: datetime | None = None
    dupla_codificacao_probabilistica: bool = False
    notas: str
    itens: tuple[ItemCorpus, ...] = ()

    @model_validator(mode="after")
    def validar_ids_e_particoes(self) -> ManifestoCorpus:
        ids = [item.id for item in self.itens]
        if len(ids) != len(set(ids)):
            raise ValueError("ids duplicados no manifesto")
        arquivos = [item.arquivo for item in self.itens]
        if len(arquivos) != len(set(arquivos)):
            raise ValueError("um arquivo não pode representar dois itens")

        grupos: dict[tuple[str, str], set[Particao]] = defaultdict(set)
        for item in self.itens:
            grupos[("familia", item.familia_documental_id)].add(item.particao)
            if item.evento_id:
                grupos[("evento", item.evento_id)].add(item.particao)
            if item.campanha_id:
                grupos[("campanha", item.campanha_id)].add(item.particao)
        vazamentos = [
            f"{tipo}:{chave}"
            for (tipo, chave), partes in grupos.items()
            if len(partes) > 1
        ]
        if vazamentos:
            raise ValueError(
                "grupo dependente atravessa partições: " + ", ".join(sorted(vazamentos))
            )
        return self


@dataclass(frozen=True)
class CorpusCarregado:
    manifesto: ManifestoCorpus
    documentos: tuple[tuple[ItemCorpus, GoldEvento], ...]
    manifesto_hash: str


@dataclass(frozen=True)
class AuditoriaCorpus:
    total: int
    positivos: int
    negativos: int
    idiomas: tuple[tuple[str, int], ...]
    particoes: tuple[tuple[str, int], ...]
    tipos_fonte: tuple[tuple[str, int], ...]
    rotulos_humanos_ou_adjudicados: int
    texto_bruto_pipeline: int
    pendencias_piloto: tuple[str, ...]

    @property
    def pronto_para_piloto(self) -> bool:
        return not self.pendencias_piloto


def _hash_corpus(
    manifesto: ManifestoCorpus, documentos: list[tuple[ItemCorpus, GoldEvento]]
) -> str:
    digest = hashlib.sha256()
    canonico = json.dumps(
        manifesto.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    digest.update(canonico.encode("utf-8"))
    for item, documento in sorted(documentos, key=lambda par: par[0].id):
        digest.update(item.id.encode("utf-8"))
        digest.update(documento.model_dump_json().encode("utf-8"))
    return digest.hexdigest()


def carregar_corpus(path: Path) -> CorpusCarregado:
    """Carrega e valida manifesto + documentos sem aceitar caminhos fora da sua pasta."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        manifesto = ManifestoCorpus.model_validate(raw)
    except (OSError, YAMLError, ValidationError) as exc:
        raise ProtocoloError(f"manifesto de corpus inválido ({path}):\n{exc}") from exc

    raiz = path.parent.resolve()
    documentos: list[tuple[ItemCorpus, GoldEvento]] = []
    for item in manifesto.itens:
        arquivo = (raiz / item.arquivo).resolve()
        try:
            arquivo.relative_to(raiz)
            conteudo = json.loads(arquivo.read_text(encoding="utf-8"))
            documento = GoldEvento.model_validate(conteudo)
        except (OSError, json.JSONDecodeError, ValidationError, ValueError) as exc:
            raise ProtocoloError(f"item {item.id} inválido ({arquivo}):\n{exc}") from exc
        if documento.id != item.id:
            raise ProtocoloError(
                f"item {item.id}: id do documento ({documento.id}) não confere com o manifesto"
            )
        if documento.documento_idioma != item.idioma:
            raise ProtocoloError(
                f"item {item.id}: idioma do documento não confere com o manifesto"
            )
        if documento.tier1_esperado != item.positivo:
            raise ProtocoloError(
                f"item {item.id}: rótulo binário do documento não confere com o manifesto"
            )
        documentos.append((item, documento))
    return CorpusCarregado(
        manifesto=manifesto,
        documentos=tuple(documentos),
        manifesto_hash=_hash_corpus(manifesto, documentos),
    )


def auditar_corpus(corpus: CorpusCarregado) -> AuditoriaCorpus:
    itens = corpus.manifesto.itens
    idiomas = Counter(item.idioma for item in itens)
    particoes = Counter(item.particao for item in itens)
    fontes = Counter(item.tipo_fonte for item in itens)
    positivos = sum(item.positivo for item in itens)
    humanos = sum(item.origem_rotulo in {"humano", "adjudicado"} for item in itens)
    brutos = sum(item.texto_origem == "pipeline_bruto" for item in itens)
    pendencias: list[str] = []

    if len(itens) < 200:
        pendencias.append(f"piloto exige 200 documentos; há {len(itens)}")
    if humanos < len(itens):
        pendencias.append(f"{len(itens) - humanos} documento(s) ainda não têm rótulo humano")
    if len(idiomas) < 6:
        pendencias.append(f"piloto exige ao menos 6 idiomas; há {len(idiomas)}")
    if positivos == 0 or positivos == len(itens):
        pendencias.append("corpus precisa conter positivos e negativos difíceis")
    tipos_ausentes = sorted(_TIPOS_FONTE - set(fontes))
    if tipos_ausentes:
        pendencias.append("tipos de fonte ausentes: " + ", ".join(tipos_ausentes))
    if brutos < len(itens):
        pendencias.append(f"{len(itens) - brutos} documento(s) não usam o texto bruto do pipeline")
    ambiguos_sem_dupla = [
        item.id for item in itens if item.ambiguo and len(set(item.revisores)) < 2
    ]
    if ambiguos_sem_dupla:
        pendencias.append(
            "casos ambíguos sem dupla codificação: " + ", ".join(ambiguos_sem_dupla[:10])
        )
    if not corpus.manifesto.dupla_codificacao_probabilistica:
        pendencias.append("subconjunto probabilístico ainda não tem dupla codificação")
    if "teste" not in particoes or corpus.manifesto.congelado_em is None:
        pendencias.append("conjunto de teste ainda não está presente e congelado")

    return AuditoriaCorpus(
        total=len(itens),
        positivos=positivos,
        negativos=len(itens) - positivos,
        idiomas=tuple(sorted(idiomas.items())),
        particoes=tuple(sorted(particoes.items())),
        tipos_fonte=tuple(sorted(fontes.items())),
        rotulos_humanos_ou_adjudicados=humanos,
        texto_bruto_pipeline=brutos,
        pendencias_piloto=tuple(pendencias),
    )


class EventoReferenciaRecuperacao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    data_evento: date
    grupo_id: str
    fontes_independentes: tuple[str, ...] = Field(min_length=1)


class UniversoRecuperacao(BaseModel):
    model_config = ConfigDict(extra="forbid")

    nome: str
    versao: str
    janela_inicio: date
    janela_fim: date
    congelado_em: datetime
    limitacoes_selecao: str = Field(min_length=1)
    eventos: tuple[EventoReferenciaRecuperacao, ...]

    @model_validator(mode="after")
    def validar_universo(self) -> UniversoRecuperacao:
        if self.janela_inicio > self.janela_fim:
            raise ValueError("janela_inicio deve ser anterior ou igual a janela_fim")
        ids = [evento.id for evento in self.eventos]
        if len(ids) != len(set(ids)):
            raise ValueError("ids duplicados no universo de recuperação")
        fora = [
            evento.id
            for evento in self.eventos
            if not self.janela_inicio <= evento.data_evento <= self.janela_fim
        ]
        if fora:
            raise ValueError("eventos fora da janela congelada: " + ", ".join(fora))
        return self


@dataclass(frozen=True)
class RecuperacaoPorIdade:
    faixa: str
    encontrados: int
    total: int

    @property
    def recall_referencia(self) -> float | None:
        return (self.encontrados / self.total) if self.total else None


@dataclass(frozen=True)
class RelatorioRecuperacao:
    universo: str
    versao: str
    total_referencia: int
    encontrados: int
    ids_nao_encontrados: tuple[str, ...]
    orcamento: str
    por_idade: tuple[RecuperacaoPorIdade, ...]

    @property
    def recall_referencia(self) -> float | None:
        return (self.encontrados / self.total_referencia) if self.total_referencia else None


def carregar_universo_recuperacao(path: Path) -> UniversoRecuperacao:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return UniversoRecuperacao.model_validate(raw)
    except (OSError, YAMLError, ValidationError) as exc:
        raise ProtocoloError(f"universo de recuperação inválido ({path}):\n{exc}") from exc


def _faixa_idade(dias: int) -> str:
    if dias <= 30:
        return "0-30d"
    if dias <= 180:
        return "31-180d"
    if dias <= 365:
        return "181-365d"
    return "366d+"


def avaliar_recuperacao(
    universo: UniversoRecuperacao,
    ids_encontrados: set[str],
    *,
    avaliado_em: date,
    orcamento: str,
) -> RelatorioRecuperacao:
    """Mede somente o recall dentro do universo congelado e nomeia esse denominador."""
    ids_referencia = {evento.id for evento in universo.eventos}
    desconhecidos = ids_encontrados - ids_referencia
    if desconhecidos:
        raise ProtocoloError(
            "achados não pertencem ao universo congelado: " + ", ".join(sorted(desconhecidos))
        )

    estratos: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for evento in universo.eventos:
        idade = max((avaliado_em - evento.data_evento).days, 0)
        faixa = _faixa_idade(idade)
        estratos[faixa][1] += 1
        if evento.id in ids_encontrados:
            estratos[faixa][0] += 1

    ordem = {"0-30d": 0, "31-180d": 1, "181-365d": 2, "366d+": 3}
    por_idade = tuple(
        RecuperacaoPorIdade(faixa=faixa, encontrados=valores[0], total=valores[1])
        for faixa, valores in sorted(estratos.items(), key=lambda par: ordem[par[0]])
    )
    return RelatorioRecuperacao(
        universo=universo.nome,
        versao=universo.versao,
        total_referencia=len(universo.eventos),
        encontrados=len(ids_encontrados),
        ids_nao_encontrados=tuple(sorted(ids_referencia - ids_encontrados)),
        orcamento=orcamento,
        por_idade=por_idade,
    )
