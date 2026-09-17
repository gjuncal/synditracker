"""Corpo de cada estágio do pipeline, extraído de cli.py para ser chamável tanto pelo
terminal quanto pelo motor de trabalhos da UI web (jobs/runner.py, jobs/pipeline.py).

Antes desta extração, `synditracker process --stage tier1` e o botão "Buscar
novidades" da web teriam sido duas implementações da mesma lógica — exatamente o tipo
de duplicação que costuma divergir silenciosamente. Agora as duas chamam as mesmas
funções aqui; `cli.py` só formata a tabela Rich em cima do resultado.

Cada função de estágio:
- abre seu próprio `run` (`repo.iniciar_run`/`finalizar_run`) — inalterado do
  comportamento anterior;
- aceita `progress` (chamado após cada item) e `cancel` (checado antes de cada item) —
  quem chama do terminal nunca passa um `cancel` setado, então o comportamento da CLI
  é bit-a-bit o mesmo de antes;
- aceita `orcamento_restante_usd` só nos estágios que chamam LLM — `None` (o default)
  desliga o teto por completo, que é o que a CLI sempre quis.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal, cast

from pydantic import BaseModel

from synditracker.campaign.link import (
    AtorDoEvento,
    ChaveAlvo,
    EventoParaCampanha,
    TipoAlvo,
    propor_campanhas,
)
from synditracker.cluster.embeddings import GeradorEmbeddings
from synditracker.cluster.events import propor_vinculo
from synditracker.cluster.store import NumpyVectorStore
from synditracker.coding.codebook import (
    CodebookError,
    contexto_camada_a_para_prompt,
    load_codebook,
)
from synditracker.coding.pra_classifier import (
    ResultadoCamadaBProtocol,
    ResultadoCamadaCProtocol,
    classificar_camada_b,
    classificar_camada_c,
    versao_prompt_camada_b,
    versao_prompt_camada_c,
)
from synditracker.concorrencia import chamar_em_paralelo, lotes
from synditracker.db import repo
from synditracker.db.connection import transacao
from synditracker.discover import budget as discovery_budget
from synditracker.discover import candidates
from synditracker.discover.frontier import registrar_alvo
from synditracker.discover.gdelt import sourcelang_para
from synditracker.discover.queries import ConsultasError, load_consultas
from synditracker.discover.queries import gerar as gerar_consultas
from synditracker.discover.sweep import ResultadoVarredura
from synditracker.discover.sweep import executar as executar_sweep
from synditracker.extract.datas import normalizar_data_iso
from synditracker.extract.spans import localizar
from synditracker.filter.gazetteer import (
    GazetteerError,
    load_gazetteer,
    load_gazetteer_descoberta,
)
from synditracker.filter.tier0 import CompiledGazetteer
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier1_rss import ingest_fonte
from synditracker.ingest.tier2_listing import ingest_listagem
from synditracker.ingest.tier3_adapter import ingest_adapter
from synditracker.ingest.urlnorm import dominio_de
from synditracker.llm import audit
from synditracker.llm.audit import calcular_custo_usd
from synditracker.llm.client import LLMError, LLMResult, extract
from synditracker.llm.prompts import PromptError
from synditracker.llm.prompts import versao as versao_prompt_simples
from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.llm.schemas import (
    ExtracaoEvento,
    TriagemResultado,
    construir_schema_extracao,
)
from synditracker.models import Nivel, PlanoDeColeta
from synditracker.resolve.blocking import DataDeEventoInvalida, chave_bloco
from synditracker.resolve.entities import resolver_empresa, resolver_organizacao
from synditracker.settings import Settings
from synditracker.sort.calibration import Calibracao, aplicar_ou_descontar
from synditracker.sort.classifier import classificar, versao_prompt
from synditracker.sort.router import rotear
from synditracker.sort.schemas import AcaoClassificada, AlvoExtraido

ProgressCB = Callable[[int, int, str], None]
Parada = Literal["cancelado", "orcamento"] | None

# Sentinela nunca setado — default de `cancel` para chamadas sem cancelamento (a CLI
# de terminal nunca precisa parar no meio, então nunca passa um Event real aqui).
SEM_CANCELAMENTO = threading.Event()


def _sem_progresso(atual: int, total: int, detalhe: str) -> None:
    pass


def _rotulo_doc(titulo: str | None, doc_id: int, *, largura: int = 60) -> str:
    """Título encurtado para a barra de progresso. Existe para que a espera de uma
    chamada de LLM (até `timeout_s` do tier) mostre QUAL documento está sendo lido —
    sem isso a UI congela no título do item ANTERIOR e parece travada, que foi
    exatamente como o bug de 2026-08-25 apareceu para o usuário."""
    if not titulo:
        return f"doc {doc_id}"
    limpo = " ".join(titulo.split())
    return limpo if len(limpo) <= largura else limpo[: largura - 1] + "…"


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def _progresso_com_heartbeat(
    conn: sqlite3.Connection,
    run_id: int,
    estagio: str,
    progress: ProgressCB,
) -> ProgressCB:
    """Acopla o heartbeat ao progresso já emitido por todos os estágios."""
    repo.tocar_run(conn, run_id, estagio=estagio, agora=_agora())

    def _cb(atual: int, total: int, detalhe: str) -> None:
        repo.tocar_run(conn, run_id, estagio=estagio, agora=_agora())
        progress(atual, total, detalhe)

    return _cb


class EstagioError(Exception):
    """Pré-condição de estágio não atendida — mensagem já pronta para o usuário, sem
    markup do Rich (cli.py decora ao imprimir). `codigo` é o classificador estável que
    cada superfície traduz do seu jeito: cli.py acrescenta o lembrete de `.env`/
    `doctor` só quando faz sentido; a web (jobs/pipeline.py) troca a mensagem inteira
    pela versão do catálogo de erros do plano — não faz sentido embutir uma string e
    esperar que os dois lados façam parsing dela."""

    def __init__(self, mensagem: str, *, codigo: str = "config_invalida") -> None:
        super().__init__(mensagem)
        self.codigo = codigo


def _checa_orcamento(
    gasto_inicial: float, gasto_stage: float, teto: float | None
) -> bool:
    """True quando o teto mensal já foi alcançado pelo que já rodou — checado ANTES de
    cada chamada, então o estágio para com o teto ultrapassado por no máximo uma
    chamada, nunca por mais que isso."""
    return teto is not None and (gasto_inicial + gasto_stage) >= teto


# ═══════════════════════════════ Ingestão (Tier 1/2/3) ═══════════════════════════════


@dataclass
class ResultadoIngestFonte:
    fonte_slug: str
    status: str
    itens: int = 0
    novos: int = 0
    duplicados: int = 0
    vazios: int = 0
    erros_item: int = 0
    erro: str | None = None


@dataclass
class ResultadoIngest:
    tier: int
    fontes: list[ResultadoIngestFonte] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    parada: Parada = None


def _plano_de_fonte(f: repo.FonteDB) -> tuple[PlanoDeColeta | None, str | None]:
    import json

    bruto = json.loads(f.plano) if f.plano else {}
    if not bruto:
        return None, f"Fonte '{f.slug}' sem plano de coleta configurado — pulada."
    try:
        return PlanoDeColeta.model_validate(bruto), None
    except Exception as exc:  # noqa: BLE001 — reporta e pula, não derruba o estágio inteiro
        return None, f"Fonte '{f.slug}' com plano inválido: {exc}"


def rodar_ingest(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    tier: int,
    fonte_slug: str | None = None,
    desde: str | None = None,
    respeitar_cadencia: bool = False,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoIngest:
    from datetime import date

    from synditracker.ingest.registry import RegistryError, load_sources

    try:
        sources = load_sources(settings.sources_path)
    except RegistryError as exc:
        raise EstagioError(str(exc)) from exc
    defaults = sources.defaults

    desde_data: date | None = None
    if desde is not None:
        try:
            desde_data = date.fromisoformat(desde)
        except ValueError as exc:
            raise EstagioError(f"--desde inválido (esperado YYYY-MM-DD): {exc}") from exc

    fontes = repo.fontes_ativas_por_tier(
        conn, tier=tier, vencidas_em=_agora() if respeitar_cadencia else None
    )
    if fonte_slug is not None:
        fontes = [f for f in fontes if f.slug == fonte_slug]

    resultado = ResultadoIngest(tier=tier)
    run_id = repo.iniciar_run(conn, comando=f"ingest --tier {tier}", iniciado_em=_agora())
    progress = _progresso_com_heartbeat(conn, run_id, f"ingest_tier_{tier}", progress)
    fontes_metricas: dict[str, dict[str, object]] = {}

    try:
        with Fetcher(
            user_agent=defaults.user_agent,
            respeitar_robots=defaults.respeitar_robots,
            rate_limit_rps=defaults.rate_limit_rps,
        ) as fetcher:
            for i, f in enumerate(fontes):
                if cancel.is_set():
                    resultado.parada = "cancelado"
                    break
                progress(i, len(fontes), f.slug)

                if tier == 1:
                    r1 = ingest_fonte(conn, f, fetcher, raw_base=settings.raw_data_dir)
                    resultado.fontes.append(
                        ResultadoIngestFonte(
                            fonte_slug=r1.fonte_slug, status=r1.status, itens=r1.itens_no_feed,
                            novos=r1.novos, duplicados=r1.duplicados, vazios=r1.vazios,
                            erros_item=r1.erros_item, erro=r1.erro,
                        )
                    )
                    fontes_metricas[r1.fonte_slug] = {
                        "status": r1.status, "itens": r1.itens_no_feed, "novos": r1.novos,
                        "duplicados": r1.duplicados, "vazios": r1.vazios,
                        "erros_item": r1.erros_item,
                    }
                    continue

                plano, aviso = _plano_de_fonte(f)
                if aviso:
                    resultado.avisos.append(aviso)
                if plano is None:
                    continue
                if tier == 2:
                    r2 = ingest_listagem(
                        conn, f, plano, fetcher, raw_base=settings.raw_data_dir, desde=desde_data
                    )
                    resultado.fontes.append(
                        ResultadoIngestFonte(
                            fonte_slug=r2.fonte_slug, status=r2.status, itens=r2.itens_na_listagem,
                            novos=r2.novos, duplicados=r2.duplicados, vazios=r2.vazios,
                            erros_item=r2.erros_item, erro=r2.erro,
                        )
                    )
                    fontes_metricas[r2.fonte_slug] = {
                        "status": r2.status, "itens": r2.itens_na_listagem, "novos": r2.novos,
                        "duplicados": r2.duplicados, "fora_do_filtro": r2.fora_do_filtro,
                        "fora_da_janela": r2.fora_da_janela, "vazios": r2.vazios,
                        "erros_item": r2.erros_item, "paginas_lidas": r2.paginas_lidas,
                    }
                else:  # tier == 3
                    r3 = ingest_adapter(
                        conn, f, plano, fetcher, raw_base=settings.raw_data_dir, desde=desde_data
                    )
                    resultado.fontes.append(
                        ResultadoIngestFonte(
                            fonte_slug=r3.fonte_slug, status=r3.status,
                            itens=r3.itens_descobertos, novos=r3.novos,
                            duplicados=r3.duplicados, vazios=r3.vazios,
                            erros_item=r3.erros_item, erro=r3.erro,
                        )
                    )
                    fontes_metricas[r3.fonte_slug] = {
                        "status": r3.status, "itens": r3.itens_descobertos, "novos": r3.novos,
                        "duplicados": r3.duplicados, "vazios": r3.vazios,
                        "erros_item": r3.erros_item,
                    }
            progress(len(fontes), len(fontes), "concluído")
        repo.finalizar_run(
            conn, run_id,
            status="cancelado" if resultado.parada else "concluido",
            metricas={"fontes": fontes_metricas}, concluido_em=_agora(),
        )
    except Exception as exc:  # noqa: BLE001 — run precisa fechar com status de erro, não travar
        repo.finalizar_run(
            conn, run_id, status="erro", metricas={"erro": str(exc)}, concluido_em=_agora()
        )
        raise
    return resultado


# ═══════════════════════════════════ Tier 0 (filtro) ═══════════════════════════════════


@dataclass
class ResultadoTier0:
    total: int
    passaram: int
    taxa_descarte: float
    por_fonte: dict[str, dict[str, int]]
    parada: Parada = None


def rodar_tier0(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    limit: int | None = None,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoTier0:
    try:
        gazetteer_config = load_gazetteer(settings.gazetteer_path)
    except GazetteerError as exc:
        raise EstagioError(f"gazetteer.yaml inválido: {exc}") from exc
    compiled = CompiledGazetteer(gazetteer_config)

    docs = repo.documentos_pendentes_tier0(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage tier0 (limit={limit})", iniciado_em=_agora()
    )
    progress = _progresso_com_heartbeat(conn, run_id, "tier0", progress)

    por_fonte: dict[str, dict[str, int]] = {}
    frequencia_termos: dict[str, int] = {}
    passaram = 0
    parada: Parada = None
    for i, doc in enumerate(docs):
        if cancel.is_set():
            parada = "cancelado"
            break
        resultado = compiled.passa(doc.texto, doc.titulo)
        repo.marcar_tier0(conn, doc.id, passou=resultado.passou)
        if resultado.passou:
            passaram += 1
        stats = por_fonte.setdefault(doc.fonte_slug, {"total": 0, "passaram": 0})
        stats["total"] += 1
        stats["passaram"] += int(resultado.passou)
        for termo in resultado.todos_os_termos():
            frequencia_termos[termo] = frequencia_termos.get(termo, 0) + 1
        progress(i + 1, len(docs), doc.fonte_slug)

    total = len(docs)
    taxa_descarte = 1 - (passaram / total) if total else 0.0
    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": total, "passaram": passaram, "taxa_descarte": round(taxa_descarte, 4),
            "por_fonte": por_fonte, "frequencia_termos": frequencia_termos,
        },
        concluido_em=_agora(),
    )
    return ResultadoTier0(
        total=total, passaram=passaram, taxa_descarte=taxa_descarte,
        por_fonte=por_fonte, parada=parada,
    )


# ═══════════════════════════════ Tier 1 (triagem por LLM) ═══════════════════════════════


@dataclass
class ResultadoTier1:
    total: int
    sucesso: int
    falha: int
    custo_usd: float
    parada: Parada = None


def rodar_tier1(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    limit: int | None = None,
    orcamento_mensal_usd: float | None = None,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoTier1:
    if not settings.openrouter_api_key:
        raise EstagioError(
            "Nenhuma chave de acesso configurada para o serviço de leitura.",
            codigo="chave_ausente",
        )
    try:
        tier1 = resolver_tier(load_tiers(settings.tiers_path), 1)
    except RouterError as exc:
        raise EstagioError(f"tiers.yaml inválido: {exc}") from exc

    docs = repo.documentos_pendentes_tier1(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage tier1 (limit={limit})", iniciado_em=_agora()
    )
    progress = _progresso_com_heartbeat(conn, run_id, "tier1", progress)
    # Uma vez por execução, não por documento: a versão identifica o INSTRUMENTO, que
    # é constante ao longo do laço. Contexto estável vazio — no Tier 1 todo o contexto
    # (`idioma`/`titulo`/`texto`) é o documento, então a versão é o hash do template.
    prompt_versao = versao_prompt_simples(settings.prompts_dir, tier1.prompt)

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    sucesso = 0
    falha = 0
    parada: Parada = None

    def _ler(doc: repo.DocumentoDB) -> object:
        contexto: dict[str, object] = {
            "idioma": doc.idioma, "titulo": doc.titulo, "texto": doc.texto or "",
        }
        return extract(
            TriagemResultado, contexto, tier1, prompt_nome=tier1.prompt,
            prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
            max_retries=tier1.max_retries,
        )

    i = -1
    for lote in lotes(docs, settings.concorrencia_llm):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        progress(i + 1, len(docs), f"lendo {len(lote)} notícia(s)…")
        respostas = chamar_em_paralelo(lote, _ler, grau=settings.concorrencia_llm)

        # Persistência serial e NA ORDEM: só a chamada de LLM foi paralelizada.
        for doc, (valor, erro) in zip(lote, respostas, strict=True):
            i += 1
            agora = _agora()
            if erro is not None:
                if not isinstance(erro, LLMError | PromptError):
                    raise erro
                falha += 1
                audit.registrar(
                    conn, run_id=run_id, tier=1, provider=tier1.provider, model=tier1.model,
                    prompt_versao=prompt_versao, documento_id=doc.id, tokens_in=None,
                    tokens_cache_read=None, tokens_out=None,
                    precos=tier1.preco_usd_por_milhao,
                    json_valido=False, latencia_ms=None, criado_em=agora,
                )
                progress(i + 1, len(docs), f"doc {doc.id} falhou: {erro}")
                continue
            resultado = cast("LLMResult[TriagemResultado]", valor)

            sucesso += 1
            repo.marcar_tier1(
                conn, doc.id, relevante=resultado.dado.e_acao_sindical,
                confianca=resultado.dado.confianca,
            )
            audit.registrar(
                conn, run_id=run_id, tier=1, provider=resultado.provider, model=resultado.model,
                prompt_versao=prompt_versao, documento_id=doc.id, tokens_in=resultado.tokens_in,
                tokens_cache_read=resultado.tokens_cache_read, tokens_out=resultado.tokens_out,
                precos=tier1.preco_usd_por_milhao, json_valido=True,
                latencia_ms=resultado.latencia_ms, criado_em=agora,
            )
            custo = calcular_custo_usd(
                tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
                tokens_out=resultado.tokens_out, precos=tier1.preco_usd_por_milhao,
            )
            gasto_stage += custo or 0.0
            progress(i + 1, len(docs), doc.titulo or f"doc {doc.id}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={"total": len(docs), "sucesso": sucesso, "falha": falha},
        concluido_em=_agora(),
    )
    return ResultadoTier1(
        total=len(docs), sucesso=sucesso, falha=falha, custo_usd=gasto_stage, parada=parada
    )


# ═══════════════════════════════ Tier 2 (extração + eventos) ═══════════════════════════════


@dataclass
class ResultadoTier2:
    total: int
    novos: int
    fundidos: int
    sem_bloco: int
    falha: int
    custo_usd: float
    parada: Parada = None


def rodar_tier2(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    limit: int | None = None,
    orcamento_mensal_usd: float | None = None,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoTier2:
    if not settings.openrouter_api_key:
        raise EstagioError(
            "Nenhuma chave de acesso configurada para o serviço de leitura.",
            codigo="chave_ausente",
        )
    try:
        tier2 = resolver_tier(load_tiers(settings.tiers_path), 2)
    except RouterError as exc:
        raise EstagioError(f"tiers.yaml inválido: {exc}") from exc
    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        raise EstagioError(f"codebook.yaml inválido: {exc}") from exc

    docs = repo.documentos_pendentes_tier2(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage tier2 (limit={limit})", iniciado_em=_agora()
    )
    progress = _progresso_com_heartbeat(conn, run_id, "tier2", progress)

    progress(0, max(len(docs), 1), "carregando modelo de leitura de textos")
    gerador = GeradorEmbeddings(cache_dir=settings.data_dir / "embeddings_cache")
    store = NumpyVectorStore()
    for aberto in repo.eventos_abertos(conn):
        # Linhas antigas do banco podem ter data com precisão parcial, gravada antes de
        # `normalizar_data_iso` existir. Evento sem data blocável só não participa da
        # clusterização — não derruba o estágio (ver extract/datas.py).
        if aberto.data_evento:
            try:
                chave = chave_bloco(
                    empresa_id=aberto.empresa_id, pais=aberto.pais, data_evento=aberto.data_evento
                )
            except DataDeEventoInvalida:
                continue
            store.add(aberto.evento_id, aberto.vetor, bloco=chave)

    instrumento_a = contexto_camada_a_para_prompt(codebook)
    schema_tier2 = construir_schema_extracao(codebook)
    prompt_versao = versao_prompt_simples(
        settings.prompts_dir, tier2.prompt, instrumento_a
    )
    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    novos = 0
    fundidos = 0
    sem_bloco = 0
    falha = 0
    spans_nao_localizados = 0
    datas_descartadas = 0
    parada: Parada = None

    def _extrair(doc: repo.DocumentoDB) -> object:
        contexto: dict[str, object] = {
            **instrumento_a,
            "idioma": doc.idioma, "titulo": doc.titulo, "texto": doc.texto or "",
        }
        return extract(
            schema_tier2, contexto, tier2, prompt_nome=tier2.prompt,
            prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
            max_retries=tier2.max_retries,
        )

    i = -1
    for lote in lotes(docs, settings.concorrencia_llm):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        progress(i + 1, len(docs), f"extraindo {len(lote)} notícia(s)…")
        respostas = chamar_em_paralelo(lote, _extrair, grau=settings.concorrencia_llm)

        # Persistência serial e NA ORDEM. Aqui isso não é estética: cada evento novo entra
        # no `store` e muda o que o `propor_vinculo` do documento SEGUINTE enxerga. Fundir
        # em paralelo mudaria o resultado da clusterização; ler em paralelo, não.
        for doc, (valor, erro) in zip(lote, respostas, strict=True):
            i += 1
            agora = _agora()
            if erro is not None:
                if not isinstance(erro, LLMError | PromptError):
                    raise erro
                falha += 1
                audit.registrar(
                    conn, run_id=run_id, tier=2, provider=tier2.provider, model=tier2.model,
                    prompt_versao=prompt_versao, documento_id=doc.id, tokens_in=None,
                    tokens_cache_read=None, tokens_out=None,
                    precos=tier2.preco_usd_por_milhao,
                    json_valido=False, latencia_ms=None, criado_em=agora,
                )
                progress(i + 1, len(docs), f"doc {doc.id} falhou: {erro}")
                continue
            resultado = cast("LLMResult[ExtracaoEvento]", valor)

            extracao = resultado.dado
            llm_call_id = audit.registrar(
                conn, run_id=run_id, tier=2, provider=resultado.provider, model=resultado.model,
                prompt_versao=prompt_versao, documento_id=doc.id, tokens_in=resultado.tokens_in,
                tokens_cache_read=resultado.tokens_cache_read, tokens_out=resultado.tokens_out,
                precos=tier2.preco_usd_por_milhao, json_valido=True,
                latencia_ms=resultado.latencia_ms, criado_em=agora,
            )
            custo = calcular_custo_usd(
                tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
                tokens_out=resultado.tokens_out, precos=tier2.preco_usd_por_milhao,
            )
            gasto_stage += custo or 0.0

            # Normaliza ANTES de gravar: `data_evento` é texto livre do LLM e já entrou
            # como "2025-07" (precisão parcial), derrubando a cadeia inteira lá na frente
            # em `date.fromisoformat`. Ver extract/datas.py.
            data_evento = normalizar_data_iso(extracao.data_evento)
            if extracao.data_evento and data_evento is None:
                datas_descartadas += 1
            data_bloco = data_evento or normalizar_data_iso(doc.data_pub)
            vetor = gerador.embed(extracao.resumo)
            empresa_id = (
                resolver_empresa(conn, extracao.empresas_alvo[0])
                if extracao.empresas_alvo
                else None
            )
            pais_principal = extracao.paises[0] if extracao.paises else None

            proposta = None
            if empresa_id is not None and pais_principal is not None and data_bloco:
                chave = chave_bloco(
                    empresa_id=empresa_id, pais=pais_principal, data_evento=data_bloco
                )
                proposta = propor_vinculo(vetor, chave, store)

            if proposta is not None and proposta.evento_id_existente is not None:
                evento_id = proposta.evento_id_existente
                fundidos += 1
            else:
                evento_id = repo.inserir_evento(
                    conn, tipo_repertorio=extracao.tipo_repertorio, data_inicio=data_evento,
                    data_fim=data_evento, escala=None, criado_em=agora,
                    criado_por=f"pipeline:{resultado.provider}/{resultado.model}",
                )
                if empresa_id is not None:
                    repo.adicionar_evento_alvo(conn, evento_id, empresa_id)
                for p in extracao.paises:
                    repo.adicionar_evento_local(conn, evento_id, pais=p)
                if empresa_id is not None and pais_principal is not None and data_bloco:
                    chave = chave_bloco(
                        empresa_id=empresa_id, pais=pais_principal, data_evento=data_bloco
                    )
                    store.add(evento_id, vetor, bloco=chave)
                else:
                    sem_bloco += 1
                novos += 1

            repo.vincular_documento_evento(conn, doc.id, evento_id)
            for ator in extracao.organizacoes_atores:
                organizacao_id = resolver_organizacao(
                    conn, ator.nome, nivel=ator.nivel, tipo=ator.tipo
                )
                repo.adicionar_evento_ator(conn, evento_id, organizacao_id)
            repo.salvar_embedding(conn, doc.id, modelo=gerador.nome_modelo, vetor=vetor)

            codificador_pipeline_id = f"pipeline:{resultado.provider}/{resultado.model}"
            repo.upsert_codificador(
                conn, id=codificador_pipeline_id, tipo="llm",
                rotulo=f"{resultado.provider}/{resultado.model}",
            )
            codificacao_id = repo.inserir_codificacao(
                conn, evento_id=evento_id, camada="A", valor=extracao.tipo_repertorio,
                codificador_id=codificador_pipeline_id, confianca=extracao.confianca,
                codebook_versao=codebook.versao, criado_em=agora,
                llm_call_id=llm_call_id, prompt_versao=prompt_versao,
                schema_versao="ExtracaoEvento:v2",
                justificativa_modelo=extracao.descricao_do_tipo,
            )
            for span in extracao.spans_evidencia:
                # Citação que não aparece no documento é paráfrase, não evidência — não
                # vira span (ver extract/spans.py). Contada como métrica de qualidade.
                posicao = localizar(doc.texto or "", span.texto)
                if posicao is None:
                    spans_nao_localizados += 1
                    continue
                repo.inserir_codificacao_span(
                    conn, codificacao_id, documento_id=doc.id, span_inicio=posicao[0],
                    span_fim=posicao[1], citacao=span.texto,
                )
            progress(i + 1, len(docs), doc.titulo or f"doc {doc.id}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": len(docs), "novos": novos, "fundidos": fundidos,
            "sem_bloco": sem_bloco, "falha": falha,
            "spans_nao_localizados": spans_nao_localizados,
            "datas_descartadas": datas_descartadas,
        },
        concluido_em=_agora(),
    )
    return ResultadoTier2(
        total=len(docs), novos=novos, fundidos=fundidos, sem_bloco=sem_bloco,
        falha=falha, custo_usd=gasto_stage, parada=parada,
    )


# ═══════════════════════════════ Varredura de descoberta ═══════════════════════════════


def rodar_sweep(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    orcamento_fetches: int = 2000,
    orcamento_llm: int = 500,
    orcamento_revisao: int = 30,
    k_alvos: int = 50,
    dry_run: bool = False,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoVarredura:
    """Semeia a fronteira e roda a varredura. Estava inteiro dentro de `cli.py`, o que
    significava que a UI web só poderia oferecer a varredura reimplementando a semeadura
    — e duas semeaduras divergem em silêncio, que é exatamente o que este módulo existe
    para impedir (ver docstring do topo).

    A semeadura tem duas fontes e as duas importam:

    - **consultas** geradas de `consultas.yaml` × termos genéricos do gazetteer, com a
      rodada vinda do HISTÓRICO (`contar_varreduras`). Com `rodada=0` fixo, o template
      que usa `sourcecountry:{pais}` consultaria o Brasil e mais nada, para sempre;
    - **domínios** das fontes ativas de `sources.yaml`, como alvo vertical.

    `sources.yaml` é opcional aqui: consulta sozinha já semeia.
    """
    try:
        gazetteer_descoberta = load_gazetteer_descoberta(settings.gazetteer_descoberta_path)
    except GazetteerError as exc:
        raise EstagioError(f"gazetteer_descoberta.yaml inválido: {exc}") from exc
    try:
        consultas_config = load_consultas(settings.consultas_path)
    except ConsultasError as exc:
        raise EstagioError(f"consultas.yaml inválido: {exc}") from exc

    agora = _agora()
    rodada = repo.contar_varreduras(conn)
    consultas = gerar_consultas(
        consultas_config, termos_genericos=gazetteer_descoberta.termos_genericos, rodada=rodada
    )
    progress(0, len(consultas), f"preparando {len(consultas)} consulta(s), rodada {rodada}")
    for consulta in consultas:
        # A chave carrega o `sourcelang:` porque `alvo_fronteira.chave` é UNIQUE e é o
        # texto da consulta: sem isso, dois idiomas cujo braço tem o MESMO texto colidem
        # e só um sobrevive (medido: 13 de 91 braços repetem o texto entre idiomas).
        codigo = sourcelang_para(consulta.idioma)
        registrar_alvo(
            conn, tipo="consulta",
            chave=f"{consulta.texto} sourcelang:{codigo}" if codigo else consulta.texto,
            modalidade="consulta", idioma=consulta.idioma,
            prioridade=consulta.prioridade, criado_em=agora,
        )
    from synditracker.ingest.registry import RegistryError, load_sources

    try:
        for f in load_sources(settings.sources_path).fontes:
            if f.ativa:
                registrar_alvo(
                    conn, tipo="dominio", chave=str(f.url), modalidade="vertical",
                    dominio=dominio_de(str(f.url)), idioma=f.idioma, criado_em=agora,
                )
    except RegistryError:
        pass

    run_id = repo.iniciar_run(conn, comando="sweep", iniciado_em=agora)
    progress = _progresso_com_heartbeat(conn, run_id, "sweep", progress)
    try:
        with Fetcher(user_agent="SyndiTracker/0.1 (varredura; ver .env.example)") as fetcher:
            resultado = executar_sweep(
                conn, gazetteer_descoberta=gazetteer_descoberta, fetcher=fetcher,
                raw_base=settings.raw_data_dir, run_id=run_id,
                orcamento_fetches=orcamento_fetches, orcamento_llm=orcamento_llm,
                orcamento_revisao=orcamento_revisao,
                mediacloud_api_key=settings.mediacloud_api_key,
                k_alvos=k_alvos, dry_run=dry_run, progress=progress, cancel=cancel,
            )
        repo.finalizar_run(
            conn, run_id, status="cancelado" if resultado.cancelada else "concluido",
            metricas={
                "alvos_processados": resultado.alvos_processados,
                "fetches": resultado.fetches, "candidatos": resultado.candidatos,
                "passaram_tier0d": resultado.passaram_tier0d, "novos": resultado.novos,
                "duplicados": resultado.duplicados, "erros": resultado.erros,
                "pendentes_fetch": resultado.pendentes_fetch,
                "retries_agendados": resultado.retries_agendados,
            },
            concluido_em=_agora(),
        )
    except Exception as exc:
        repo.finalizar_run(
            conn, run_id, status="erro", metricas={"erro": str(exc)}, concluido_em=_agora()
        )
        raise
    return resultado
# ═══════════════════════════════ Sorter (documentos de varredura) ═══════════════════════════════

# Nome do alvo de calibração da confiança de CATEGORIA (`repertorio_confianca`), que é a
# única confiança que o roteamento consome — `e_acao_sindical` entra em `rotear` como
# booleano, sem confiança, então não há o que calibrar nele. Constante compartilhada
# entre o estágio e o comando `calibrar` para as duas pontas não divergirem por typo.
ALVO_CALIBRACAO_REPERTORIO = "repertorio"
SCHEMA_CALIBRACAO_REPERTORIO = "AcaoClassificada:v1"


def _calibracao_repertorio(
    conn: sqlite3.Connection,
    *,
    modelo_versao: str,
    prompt_versao: str,
    codebook_versao: str,
) -> Calibracao | None:
    """Carrega somente calibrador aprovado para o instrumento desta execução.

    Artefatos legados, reprovados ou treinados para outro modelo/prompt/schema/
    codebook não afetam roteamento. Ausência mantém o desconto conservador.
    """
    linha = repo.carregar_calibracao_aprovada(
        conn,
        alvo=ALVO_CALIBRACAO_REPERTORIO,
        modelo_versao=modelo_versao,
        prompt_versao=prompt_versao,
        schema_versao=SCHEMA_CALIBRACAO_REPERTORIO,
        codebook_versao=codebook_versao,
    )
    if linha is None:
        return None
    return Calibracao(
        alvo=linha.alvo, xs=linha.xs, ys=linha.ys, n_treino=linha.n_treino,
        ece=linha.ece_calibrado or 0.0,
    )


@dataclass
class ResultadoSort:
    total: int
    acao_sindical: int
    descartados: int
    falha: int
    custo_usd: float
    por_rota: dict[str, int] = field(default_factory=dict)
    novidade_sem_descricao: int = 0
    parada: Parada = None

    @property
    def canario_disparou(self) -> bool:
        """Taxa acima do limiar E amostra grande o bastante para a taxa significar algo."""
        taxa = self.taxa_outro
        return (
            taxa is not None
            and self.acao_sindical >= MIN_AMOSTRA_CANARIO
            and taxa > LIMIAR_CANARIO_OUTRO
        )

    @property
    def taxa_outro(self) -> float | None:
        """Canário da decisão travada nº 9 ("seletor aprendido exige canário — sem
        canário ele apodrece em silêncio"). Fração dos documentos que SÃO ação sindical
        e caíram em `outro`, ou seja, quanto da fila humana o Sorter está gerando por
        não reconhecer a categoria.

        Denominador é `acao_sindical`, não `total`: documento que não é ação sindical
        nunca teve chance de receber categoria, e incluí-lo diluiria o sinal justamente
        quando a varredura trouxesse muito ruído — que é quando o canário precisa
        gritar."""
        if not self.acao_sindical:
            return None
        return self.por_rota.get("novidade", 0) / self.acao_sindical


# Acima disto, o Sorter está mandando mais gente para a fila humana do que o projeto
# consegue revisar, e a `cli` avisa. 0,25 não é número mágico: é o dobro da taxa de
# `outro` medida contra o gold em 2026-08-27 (0/26 classificados, 4/30 tentados) e menos
# da metade dos 65% que travaram esta onda. Entre os dois, com folga para a saída de
# varredura ser mais difícil que o gold.
LIMIAR_CANARIO_OUTRO = 0.25

# Abaixo disto o canário NÃO dispara, por mais alta que a taxa fique. Medido na primeira
# varredura disparada pela UI (2026-08-27): 1 documento era ação sindical e caiu em
# `outro`, o que deu "100%" e um alerta assustador sobre uma amostra de UM. Canário que
# grita com n=1 é canário que o usuário aprende a ignorar — e aí ele não serve para nada
# quando a taxa subir de verdade. A taxa continua sendo calculada e exibida; o que o
# mínimo governa é o ALARME.
MIN_AMOSTRA_CANARIO = 5



def _alvo_polimorfico(
    conn: sqlite3.Connection, alvo: AlvoExtraido, empresa_id: int | None
) -> int:
    """Traduz o alvo do Sorter para uma linha de `alvo`, caindo em `nenhum` sempre que o
    tipo declarado vier sem o campo que ele exige.

    O `CHECK` da tabela recusa `tipo='setor'` sem `setor` (e `resolver_alvo` estoura
    antes disso, num `assert`). Um LLM que diga `tipo='setor'` e esqueça o nome é falha
    de extração comum — derrubar o estágio inteiro por causa dela seria trocar um dado
    faltante por nenhum dado."""
    if alvo.tipo == "empresa" and empresa_id is not None:
        return repo.resolver_alvo(conn, tipo="empresa", empresa_id=empresa_id)
    if alvo.tipo == "setor" and alvo.nome:
        return repo.resolver_alvo(conn, tipo="setor", setor=alvo.nome)
    if alvo.tipo == "estado" and alvo.pais:
        return repo.resolver_alvo(conn, tipo="estado", pais=alvo.pais)
    return repo.resolver_alvo(conn, tipo="nenhum")


def _reservar_llm_descoberta(conn: sqlite3.Connection, doc: repo.DocumentoDB) -> bool:
    """Varreduras M4 têm livro de orçamento; documentos legados seguem processáveis."""
    if doc.varredura_id is None:
        return True
    existe = conn.execute(
        """SELECT 1 FROM orcamento_descoberta
           WHERE varredura_id = ? AND dimensao = 'chamadas_llm'""",
        (doc.varredura_id,),
    ).fetchone()
    if existe is None:
        return True
    return discovery_budget.reservar(conn, doc.varredura_id, "chamadas_llm", 1)


def _consumir_llm_descoberta(conn: sqlite3.Connection, doc: repo.DocumentoDB) -> None:
    if doc.varredura_id is None:
        return
    existe = conn.execute(
        """SELECT 1 FROM orcamento_descoberta
           WHERE varredura_id = ? AND dimensao = 'chamadas_llm'""",
        (doc.varredura_id,),
    ).fetchone()
    if existe is not None:
        discovery_budget.consumir(conn, doc.varredura_id, "chamadas_llm", 1)


def rodar_sort(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    limit: int | None = None,
    varredura_id: int | None = None,
    orcamento_mensal_usd: float | None = None,
    orcamento_revisao: int = 30,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoSort:
    """Classifica documento vindo da varredura pela taxonomia GLOBAL do codebook.

    É o estágio que faltava para a descoberta ir a algum lugar: `sweep` gravava
    documento com `varredura_id` e `tier0_passou IS NULL`, e nenhum estágio lia. Ficavam
    parados — de propósito, porque o Tier 0 é a peneira Amazon-only e os reprovaria em
    silêncio (`repo.documentos_pendentes_tier0`), mas parados.

    Diferença para o Tier 1/2 de rotina: **uma chamada faz peneira e extração**. O
    documento já passou pelo Tier 0-D, então não há por que gastar duas.

    O que este estágio NÃO faz, e é deliberado: não clusteriza em evento existente. O
    `propor_vinculo` do Tier 2 é calibrado contra a vertical Amazon (M5), e aplicá-lo a
    evento global sem recalibrar juntaria coisas diferentes em silêncio. Documento de
    varredura vira evento próprio até existir o gold global — está em §5 do
    MELHORIAS_DESCOBERTA.md como o que ainda trava.
    """
    if not settings.openrouter_api_key:
        raise EstagioError(
            "Nenhuma chave de acesso configurada para o serviço de leitura.",
            codigo="chave_ausente",
        )
    try:
        tier4 = resolver_tier(load_tiers(settings.tiers_path), 4)
    except RouterError as exc:
        raise EstagioError(f"tiers.yaml inválido: {exc}") from exc
    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        raise EstagioError(f"codebook.yaml inválido: {exc}") from exc

    docs = repo.documentos_pendentes_sort(
        conn, limit=limit, varredura_id=varredura_id
    )
    run_id = repo.iniciar_run(
        conn,
        comando=f"process --stage sort (limit={limit}, varredura_id={varredura_id})",
        iniciado_em=_agora(),
    )
    progress = _progresso_com_heartbeat(conn, run_id, "sort", progress)
    codificador_id = f"pipeline:{tier4.provider}/{tier4.model}"
    repo.upsert_codificador(
        conn, id=codificador_id, tipo="llm", rotulo=f"{tier4.provider}/{tier4.model}"
    )
    # Aqui o contexto estável NÃO é vazio: a taxonomia inteira do codebook entra no
    # prefixo do prompt do Sorter (tiers.yaml, tier 4). Editar a definição de uma
    # categoria muda o classificador sem tocar no .jinja — é exatamente o caso que o
    # nome do arquivo não capturava.
    prompt_versao = versao_prompt(
        codebook=codebook, prompts_dir=settings.prompts_dir, prompt_nome=tier4.prompt
    )
    # Carregada UMA vez por execução, não por documento: uma calibração que mudasse no
    # meio da varredura tornaria as rotas da primeira metade incomparáveis com as da
    # segunda, sem nada no banco registrando a troca.
    calibracao = _calibracao_repertorio(
        conn,
        modelo_versao=f"{tier4.provider}/{tier4.model}",
        prompt_versao=prompt_versao,
        codebook_versao=codebook.versao,
    )

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    acao_sindical = 0
    descartados = 0
    falha = 0
    novidade_sem_descricao = 0
    por_rota: dict[str, int] = {}
    revisao_restante = orcamento_revisao
    total_reivindicados = 0
    parada: Parada = None

    def _classificar(doc: repo.DocumentoDB) -> object:
        return classificar(
            codebook=codebook, idioma=doc.idioma or "pt", titulo=doc.titulo,
            texto=doc.texto or "", alvo=tier4, prompt_nome=tier4.prompt,
            prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
            max_retries=tier4.max_retries,
        )

    i = -1
    for lote in lotes(docs, settings.concorrencia_llm):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        reivindicados = [
            doc
            for doc in lote
            if repo.reivindicar_documento_sort(
                conn,
                doc.id,
                run_id=run_id,
                agora=_agora(),
                ttl_segundos=settings.execucao_ttl_segundos,
            )
        ]
        com_orcamento: list[repo.DocumentoDB] = []
        for doc in reivindicados:
            if _reservar_llm_descoberta(conn, doc):
                com_orcamento.append(doc)
            else:
                repo.liberar_reivindicacao_sort(conn, doc.id, run_id=run_id)
        reivindicados = com_orcamento
        if not reivindicados:
            i += len(lote)
            if lote:
                parada = "orcamento"
            continue
        total_reivindicados += len(reivindicados)
        progress(i + 1, len(docs), f"classificando {len(reivindicados)} documento(s)…")
        try:
            respostas = chamar_em_paralelo(
                reivindicados, _classificar, grau=settings.concorrencia_llm
            )
        except BaseException:
            repo.liberar_reivindicacoes_sort_run(conn, run_id=run_id)
            raise

        # Persistência serial e NA ORDEM — ver `chamar_em_paralelo`.
        for doc, (valor, erro) in zip(reivindicados, respostas, strict=True):
            i += 1
            agora = _agora()
            _consumir_llm_descoberta(conn, doc)
            if erro is not None:
                if not isinstance(erro, LLMError | PromptError):
                    repo.liberar_reivindicacoes_sort_run(conn, run_id=run_id)
                    raise erro
                falha += 1
                with transacao(conn, imediata=True):
                    audit.registrar(
                        conn, run_id=run_id, tier=4, provider=tier4.provider,
                        model=tier4.model, prompt_versao=prompt_versao,
                        documento_id=doc.id, tokens_in=None, tokens_cache_read=None,
                        tokens_out=None, precos=tier4.preco_usd_por_milhao,
                        json_valido=False, latencia_ms=None, criado_em=agora,
                    )
                    repo.liberar_reivindicacao_sort(conn, doc.id, run_id=run_id)
                progress(i + 1, len(docs), f"doc {doc.id} falhou: {erro}")
                continue
            resultado = cast("LLMResult[AcaoClassificada]", valor)
            acao = resultado.dado
            custo = calcular_custo_usd(
                tokens_in=resultado.tokens_in,
                tokens_cache_read=resultado.tokens_cache_read,
                tokens_out=resultado.tokens_out, precos=tier4.preco_usd_por_milhao,
            )
            confianca_roteamento = aplicar_ou_descontar(
                calibracao, acao.repertorio_confianca
            )
            rota = rotear(
                e_acao_sindical=acao.e_acao_sindical,
                repertorio=acao.repertorio,
                # A troca de UMA chamada que o comentário anterior prometia: com
                # calibração treinada (`synditracker calibrar`), a confiança do modelo
                # passa pela isotônica ajustada às ratificações; sem ela, segue o teto
                # conservador de 0,85 — `aplicar_ou_descontar` é quem decide.
                confianca_calibrada=confianca_roteamento,
                e_vertical_foco=False,
                entidade_nova=False,
                orcamento_revisao_restante=revisao_restante,
            )
            persistido = False
            try:
                with transacao(conn, imediata=True):
                    persistido = repo.marcar_sort_reivindicado(
                        conn,
                        doc.id,
                        run_id=run_id,
                        e_acao_sindical=acao.e_acao_sindical,
                        confianca=acao.confianca,
                    )
                    if not persistido:
                        continue
                    llm_call_id = audit.registrar(
                        conn, run_id=run_id, tier=4, provider=resultado.provider,
                        model=resultado.model, prompt_versao=prompt_versao,
                        documento_id=doc.id, tokens_in=resultado.tokens_in,
                        tokens_cache_read=resultado.tokens_cache_read,
                        tokens_out=resultado.tokens_out, precos=tier4.preco_usd_por_milhao,
                        json_valido=True, latencia_ms=resultado.latencia_ms, criado_em=agora,
                    )
                    if rota.destino != "descartado":
                        evento_id = repo.inserir_evento(
                            conn, tipo_repertorio=acao.repertorio,
                            data_inicio=normalizar_data_iso(acao.data_inicio),
                            data_fim=normalizar_data_iso(acao.data_fim), escala=acao.escala,
                            criado_em=agora, criado_por=codificador_id,
                            varredura_origem_id=doc.varredura_id,
                        )
                        repo.marcar_roteamento_evento(
                            conn, evento_id, rota=rota.destino,
                            confianca_crua=acao.repertorio_confianca,
                            confianca_calibrada=confianca_roteamento,
                            vertical_foco=False,
                        )
                        # Alvo POLIMÓRFICO, não só empresa. Metade da ação sindical do
                        # mundo não tem empresa nomeada (greve setorial, queixa contra
                        # um Estado); guardar só `empresa` perderia esses alvos.
                        empresa_id = (
                            resolver_empresa(conn, acao.alvo.nome)
                            if acao.alvo.tipo == "empresa" and acao.alvo.nome
                            else None
                        )
                        if empresa_id is not None:
                            repo.adicionar_evento_alvo(conn, evento_id, empresa_id)
                        repo.definir_alvo_evento(
                            conn, evento_id, _alvo_polimorfico(conn, acao.alvo, empresa_id)
                        )
                        for pais in acao.paises:
                            repo.adicionar_evento_local(conn, evento_id, pais=pais)
                        for ator in acao.atores:
                            repo.adicionar_evento_ator(
                                conn,
                                evento_id,
                                resolver_organizacao(
                                    conn, ator.nome, nivel=ator.nivel, tipo=ator.tipo
                                ),
                            )
                        repo.vincular_documento_evento(conn, doc.id, evento_id)

                        codificacao_id = repo.inserir_codificacao(
                            conn, evento_id=evento_id, camada="A", valor=acao.repertorio,
                            codificador_id=codificador_id,
                            confianca=acao.repertorio_confianca,
                            codebook_versao=codebook.versao, criado_em=agora,
                            llm_call_id=llm_call_id, prompt_versao=prompt_versao,
                            schema_versao=SCHEMA_CALIBRACAO_REPERTORIO,
                            justificativa_modelo=acao.descricao_do_tipo,
                        )
                        for span in acao.spans_evidencia:
                            posicao = localizar(doc.texto or "", span.texto)
                            if posicao is None:
                                continue
                            repo.inserir_codificacao_span(
                                conn, codificacao_id, documento_id=doc.id,
                                span_inicio=posicao[0], span_fim=posicao[1],
                                citacao=span.texto,
                            )
            except BaseException:
                repo.liberar_reivindicacoes_sort_run(conn, run_id=run_id)
                raise
            if not persistido:
                continue

            candidates.marcar_classificacao_de_documento(
                conn, doc.id, relevante=rota.destino != "descartado", agora=agora
            )

            gasto_stage += custo or 0.0
            por_rota[rota.destino] = por_rota.get(rota.destino, 0) + 1
            if rota.destino == "descartado":
                descartados += 1
                progress(i + 1, len(docs), f"doc {doc.id}: não é ação sindical")
                continue
            acao_sindical += 1
            if rota.destino == "humano":
                revisao_restante = max(0, revisao_restante - 1)
            if acao.repertorio == "outro" and not acao.descricao_do_tipo:
                novidade_sem_descricao += 1
            progress(i + 1, len(docs), f"doc {doc.id}: {acao.repertorio} → {rota.destino}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": total_reivindicados, "acao_sindical": acao_sindical,
            "descartados": descartados, "falha": falha, **por_rota,
        },
        concluido_em=_agora(),
    )
    return ResultadoSort(
        total=total_reivindicados, acao_sindical=acao_sindical, descartados=descartados,
        falha=falha, custo_usd=gasto_stage, por_rota=por_rota,
        novidade_sem_descricao=novidade_sem_descricao, parada=parada,
    )


def rodar_finalizador_varredura(
    conn: sqlite3.Connection,
    varredura_id: int,
    *,
    progress: ProgressCB = _sem_progresso,
) -> repo.MetricasVarredura:
    """Fecha a telemetria da varredura a partir dos fatos persistidos.

    Cada chamada abre uma `run` própria. Se a tentativa anterior falhou ou ficou órfã,
    `iniciar_run` registra o vínculo de retry; a varredura nunca é recriada ou somada.
    """
    comando = f"finalize sweep:{varredura_id}"
    run_id = repo.iniciar_run(conn, comando=comando, iniciado_em=_agora())
    progress = _progresso_com_heartbeat(conn, run_id, "finalizador", progress)
    progress(0, 1, "reconciliando documentos, eventos e chamadas")
    repo.tocar_varredura(conn, varredura_id, estagio="finalizando", agora=_agora())
    try:
        metricas = repo.finalizar_metricas_varredura(conn, varredura_id, agora=_agora())
    except Exception as exc:
        repo.finalizar_run(
            conn,
            run_id,
            status="erro",
            metricas={"varredura_id": varredura_id, "erro": str(exc)},
            concluido_em=_agora(),
        )
        raise
    repo.finalizar_run(
        conn,
        run_id,
        status="concluido",
        metricas={
            "varredura_id": varredura_id,
            "estado_metricas": metricas.estado,
            "documentos": metricas.documentos,
            "classificados": metricas.classificados,
            "eventos": metricas.eventos,
            "campanhas": metricas.campanhas,
            "rejeicoes": metricas.rejeicoes,
            "chamadas_llm": metricas.chamadas_llm,
            "tokens_economizados": metricas.tokens_economizados,
            "tokens_cache_lidos": metricas.tokens_cache_lidos,
            "novos_para_revisao": metricas.novos_para_revisao,
            "aguardando_revisao": metricas.aguardando_revisao,
            "custo_usd": metricas.custo_usd,
            "duracao_ms": metricas.duracao_ms,
        },
        concluido_em=_agora(),
    )
    detalhe = "métricas finais" if metricas.estado == "final" else "métricas parciais"
    progress(1, 1, detalhe)
    return metricas


# ═══════════════════════════════════ Campanha (agrupamento) ═══════════════════════════════════


def _nome_de_alvo(conn: sqlite3.Connection, alvo: ChaveAlvo) -> str:
    if alvo.tipo == "empresa":
        row = conn.execute("SELECT nome FROM empresa WHERE id = ?", (alvo.empresa_id,)).fetchone()
        return str(row["nome"]) if row is not None else f"empresa #{alvo.empresa_id}"
    if alvo.tipo == "setor":
        return f"Setor: {alvo.setor}"
    if alvo.tipo == "estado":
        return f"Estado: {alvo.pais}"
    return "Alvo não identificado"


@dataclass(frozen=True)
class PropostaCampanhaResumo:
    periodo: str
    paises: str
    n_eventos: int
    corpo_coordenador_id: int | None


@dataclass
class ResultadoCampaign:
    eventos_considerados: int
    campanhas_propostas: int
    com_coordenador: int
    sem_coordenador: int
    propostas: list[PropostaCampanhaResumo] = field(default_factory=list)


def rodar_campaign(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoCampaign:
    run_id = repo.iniciar_run(conn, comando="process --stage campaign", iniciado_em=_agora())
    progress = _progresso_com_heartbeat(conn, run_id, "campaign", progress)
    progress(0, 1, "agrupando eventos por alvo e janela")

    eventos_db = repo.eventos_para_campanha(conn)
    eventos = [
        EventoParaCampanha(
            evento_id=e.evento_id,
            alvo=ChaveAlvo(
                tipo=cast("TipoAlvo", e.alvo_tipo), empresa_id=e.alvo_empresa_id,
                setor=e.alvo_setor, pais=e.alvo_pais,
            ),
            data_inicio=e.data_inicio, paises=frozenset(e.paises),
            atores=frozenset(
                AtorDoEvento(organizacao_id=oid, nivel=cast("Nivel", nivel))
                for oid, nivel in e.atores
            ),
        )
        for e in eventos_db
    ]

    propostas = propor_campanhas(eventos)

    for proposta in propostas:
        nome_alvo = _nome_de_alvo(conn, proposta.alvo)
        nome = f"{nome_alvo} — {proposta.data_inicio} a {proposta.data_fim}"
        alvo_id = repo.resolver_alvo(
            conn, tipo=proposta.alvo.tipo, empresa_id=proposta.alvo.empresa_id,
            setor=proposta.alvo.setor, pais=proposta.alvo.pais,
        )
        campanha_id = repo.inserir_campanha(
            conn, nome=nome,
            alvo_empresa_id=proposta.alvo.empresa_id if proposta.alvo.tipo == "empresa" else None,
            alvo_id=alvo_id, corpo_coordenador_id=proposta.corpo_coordenador_id,
            evidencia_coordenacao=proposta.evidencia_coordenacao,
            varredura_origem_id=repo.varredura_origem_comum_eventos(
                conn, proposta.evento_ids
            ),
        )
        for evento_id in proposta.evento_ids:
            repo.vincular_campanha_evento(conn, campanha_id, evento_id)

    resultado = ResultadoCampaign(
        eventos_considerados=len(eventos), campanhas_propostas=len(propostas),
        com_coordenador=sum(1 for p in propostas if p.corpo_coordenador_id is not None),
        sem_coordenador=sum(1 for p in propostas if p.corpo_coordenador_id is None),
        propostas=[
            PropostaCampanhaResumo(
                periodo=f"{p.data_inicio}..{p.data_fim}",
                paises=", ".join(p.paises),
                n_eventos=len(p.evento_ids),
                corpo_coordenador_id=p.corpo_coordenador_id,
            )
            for p in propostas
        ],
    )
    repo.finalizar_run(
        conn, run_id, status="concluido",
        metricas={
            "eventos_considerados": resultado.eventos_considerados,
            "campanhas_propostas": resultado.campanhas_propostas,
            "com_coordenador": resultado.com_coordenador,
            "sem_coordenador": resultado.sem_coordenador,
        },
        concluido_em=_agora(),
    )
    progress(1, 1, f"{len(propostas)} campanha(s) proposta(s)")
    return resultado


# ═══════════════════════════════ Camada B / Camada C (PRA) ═══════════════════════════════


@dataclass
class ResultadoPraB:
    total: int
    sucesso: int
    falha: int
    recursos_propostos: int
    custo_usd: float
    parada: Parada = None


def rodar_pra_b(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    limit: int | None = None,
    orcamento_mensal_usd: float | None = None,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoPraB:
    if not settings.openrouter_api_key:
        raise EstagioError(
            "Nenhuma chave de acesso configurada para o serviço de leitura.",
            codigo="chave_ausente",
        )
    try:
        tier3 = resolver_tier(load_tiers(settings.tiers_path), 3)
    except RouterError as exc:
        raise EstagioError(f"tiers.yaml inválido: {exc}") from exc
    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        raise EstagioError(f"codebook.yaml inválido: {exc}") from exc

    eventos = repo.eventos_pendentes_camada_b(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage pra_b (limit={limit})", iniciado_em=_agora()
    )
    progress = _progresso_com_heartbeat(conn, run_id, "pra_b", progress)
    codificador_pipeline_id = f"pipeline:{tier3.provider}/{tier3.model}"
    repo.upsert_codificador(
        conn, id=codificador_pipeline_id, tipo="llm", rotulo=f"{tier3.provider}/{tier3.model}"
    )
    prompt_versao = versao_prompt_camada_b(
        codebook=codebook, prompts_dir=settings.prompts_dir, prompt_nome=tier3.prompt
    )

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    sucesso = 0
    falha = 0
    recursos_propostos = 0
    spans_nao_localizados = 0
    parada: Parada = None

    def _classificar(evento: repo.EventoCamadaBDB) -> object:
        return classificar_camada_b(
            codebook=codebook, repertorio=evento.tipo_repertorio,
            atores=[
                {"nome": nome, "nivel": nivel, "tipo": tipo}
                for nome, nivel, tipo in evento.atores
            ],
            paises=list(evento.paises), texto=evento.texto, alvo=tier3,
            prompt_nome=tier3.prompt, prompts_dir=settings.prompts_dir,
            api_key=settings.openrouter_api_key, max_retries=tier3.max_retries,
        )

    i = -1
    for lote in lotes(eventos, settings.concorrencia_llm):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        progress(i + 1, len(eventos), f"codificando {len(lote)} evento(s)…")
        respostas = chamar_em_paralelo(lote, _classificar, grau=settings.concorrencia_llm)

        # Persistência serial e NA ORDEM — ver `chamar_em_paralelo`.
        for evento, (valor, erro) in zip(lote, respostas, strict=True):
            i += 1
            agora = _agora()
            if erro is not None:
                if not isinstance(erro, LLMError | PromptError):
                    raise erro
                falha += 1
                audit.registrar(
                    conn, run_id=run_id, tier=3, provider=tier3.provider, model=tier3.model,
                    prompt_versao=prompt_versao, documento_id=evento.documento_id,
                    tokens_in=None, tokens_cache_read=None, tokens_out=None,
                    precos=tier3.preco_usd_por_milhao,
                    json_valido=False, latencia_ms=None, criado_em=agora,
                )
                progress(i + 1, len(eventos), f"evento {evento.evento_id} falhou: {erro}")
                continue
            resultado = cast("LLMResult[BaseModel]", valor)

            sucesso += 1
            llm_call_id = audit.registrar(
                conn, run_id=run_id, tier=3, provider=resultado.provider, model=resultado.model,
                prompt_versao=prompt_versao, documento_id=evento.documento_id,
                tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
                tokens_out=resultado.tokens_out, precos=tier3.preco_usd_por_milhao,
                json_valido=True, latencia_ms=resultado.latencia_ms, criado_em=agora,
            )
            custo = calcular_custo_usd(
                tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
                tokens_out=resultado.tokens_out, precos=tier3.preco_usd_por_milhao,
            )
            gasto_stage += custo or 0.0

            dado_b = cast("ResultadoCamadaBProtocol", resultado.dado)
            repo.inserir_avaliacao_pra(
                conn, evento_id=evento.evento_id, camada="B", estado=dado_b.estado,
                justificativa=dado_b.justificativa_estado,
                codificador_id=codificador_pipeline_id, confianca=dado_b.confianca,
                codebook_versao=codebook.versao, criado_em=agora,
                llm_call_id=llm_call_id, prompt_versao=prompt_versao,
                schema_versao="CamadaB:v2",
            )
            for r in dado_b.recursos:
                codificacao_id = repo.inserir_codificacao(
                    conn, evento_id=evento.evento_id, camada="B", valor=r.recurso, modo=r.modo,
                    subdimensao=r.subdimensao, codificador_id=codificador_pipeline_id,
                    confianca=dado_b.confianca, codebook_versao=codebook.versao, criado_em=agora,
                    llm_call_id=llm_call_id, prompt_versao=prompt_versao,
                    schema_versao="CamadaB:v2", estado="presente",
                    justificativa_modelo=r.justificativa,
                )
                # Mesmo contrato do Tier 2: o LLM cita, o código localiza. Um recurso da
                # Camada B sem span verificável fica sem proveniência, mas continua na fila
                # do humano — quem ratifica é que decide, e a codificação em si não se perde.
                posicao = localizar(evento.texto or "", r.span_evidencia.texto)
                if posicao is None:
                    spans_nao_localizados += 1
                else:
                    repo.inserir_codificacao_span(
                        conn, codificacao_id, documento_id=evento.documento_id,
                        span_inicio=posicao[0], span_fim=posicao[1],
                        citacao=r.span_evidencia.texto,
                    )
                recursos_propostos += 1
            progress(i + 1, len(eventos), f"evento {evento.evento_id}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": len(eventos), "sucesso": sucesso, "falha": falha,
            "recursos_propostos": recursos_propostos,
            "spans_nao_localizados": spans_nao_localizados,
        },
        concluido_em=_agora(),
    )
    return ResultadoPraB(
        total=len(eventos), sucesso=sucesso, falha=falha,
        recursos_propostos=recursos_propostos, custo_usd=gasto_stage, parada=parada,
    )


@dataclass
class ResultadoPraC:
    total: int
    sucesso: int
    falha: int
    capacidades_presentes: int
    custo_usd: float
    parada: Parada = None


def rodar_pra_c(
    conn: sqlite3.Connection,
    settings: Settings,
    *,
    limit: int | None = None,
    orcamento_mensal_usd: float | None = None,
    progress: ProgressCB = _sem_progresso,
    cancel: threading.Event = SEM_CANCELAMENTO,
) -> ResultadoPraC:
    if not settings.openrouter_api_key:
        raise EstagioError(
            "Nenhuma chave de acesso configurada para o serviço de leitura.",
            codigo="chave_ausente",
        )
    try:
        tier5 = resolver_tier(load_tiers(settings.tiers_path), 5)
    except RouterError as exc:
        raise EstagioError(f"tiers.yaml inválido: {exc}") from exc
    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        raise EstagioError(f"codebook.yaml inválido: {exc}") from exc

    campanhas = repo.campanhas_pendentes_camada_c(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage pra_c (limit={limit})", iniciado_em=_agora()
    )
    progress = _progresso_com_heartbeat(conn, run_id, "pra_c", progress)
    codificador_pipeline_id = f"pipeline:{tier5.provider}/{tier5.model}"
    repo.upsert_codificador(
        conn, id=codificador_pipeline_id, tipo="llm", rotulo=f"{tier5.provider}/{tier5.model}"
    )
    prompt_versao = versao_prompt_camada_c(
        codebook=codebook, prompts_dir=settings.prompts_dir, prompt_nome=tier5.prompt
    )

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    sucesso = 0
    falha = 0
    capacidades_presentes = 0
    parada: Parada = None

    def _classificar(campanha: repo.CampanhaCamadaCDB) -> object:
        return classificar_camada_c(
            codebook=codebook, alvo_descricao=campanha.alvo_descricao,
            paises=list(campanha.paises), evidencia_coordenacao=campanha.evidencia_coordenacao,
            evidencias=[
                {
                    "evento_id": e.evento_id, "documento_id": e.documento_id,
                    "fonte_slug": e.fonte_slug, "titulo": e.titulo, "texto": e.texto,
                }
                for e in campanha.evidencias
            ],
            alvo=tier5, prompt_nome=tier5.prompt,
            prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
            max_retries=tier5.max_retries,
        )

    i = -1
    for lote in lotes(campanhas, settings.concorrencia_llm):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        progress(i + 1, len(campanhas), f"codificando {len(lote)} campanha(s)…")
        respostas = chamar_em_paralelo(lote, _classificar, grau=settings.concorrencia_llm)

        # Persistência serial e NA ORDEM — ver `chamar_em_paralelo`.
        for campanha, (valor, erro) in zip(lote, respostas, strict=True):
            i += 1
            agora = _agora()
            if erro is not None:
                if not isinstance(erro, LLMError | PromptError):
                    raise erro
                falha += 1
                audit.registrar(
                    conn, run_id=run_id, tier=5, provider=tier5.provider, model=tier5.model,
                    prompt_versao=prompt_versao, documento_id=None, tokens_in=None,
                    tokens_cache_read=None, tokens_out=None,
                    precos=tier5.preco_usd_por_milhao,
                    json_valido=False, latencia_ms=None, criado_em=agora,
                )
                progress(
                    i + 1, len(campanhas), f"campanha {campanha.campanha_id} falhou: {erro}"
                )
                continue
            resultado = cast("LLMResult[BaseModel]", valor)

            sucesso += 1
            llm_call_id = audit.registrar(
                conn, run_id=run_id, tier=5, provider=resultado.provider, model=resultado.model,
                prompt_versao=prompt_versao, documento_id=None, tokens_in=resultado.tokens_in,
                tokens_cache_read=resultado.tokens_cache_read, tokens_out=resultado.tokens_out,
                precos=tier5.preco_usd_por_milhao, json_valido=True,
                latencia_ms=resultado.latencia_ms, criado_em=agora,
            )
            custo = calcular_custo_usd(
                tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
                tokens_out=resultado.tokens_out, precos=tier5.preco_usd_por_milhao,
            )
            gasto_stage += custo or 0.0

            dado_c = cast("ResultadoCamadaCProtocol", resultado.dado)
            estados = [c.estado for c in dado_c.capacidades]
            estado_geral = (
                "evidencia_contraditoria"
                if "evidencia_contraditoria" in estados
                else "nao_avaliavel"
                if all(estado == "nao_avaliavel" for estado in estados)
                else "avaliado"
            )
            repo.inserir_avaliacao_pra(
                conn, campanha_id=campanha.campanha_id, camada="C", estado=estado_geral,
                justificativa="Capacidades avaliadas individualmente com textos-fonte.",
                codificador_id=codificador_pipeline_id, confianca=dado_c.confianca,
                codebook_versao=codebook.versao, criado_em=agora,
                llm_call_id=llm_call_id, prompt_versao=prompt_versao,
                schema_versao="CamadaC:v2",
            )
            evidencias_por_id = {e.documento_id: e for e in campanha.evidencias}
            for c in dado_c.capacidades:
                codificacao_id = repo.inserir_codificacao(
                    conn, campanha_id=campanha.campanha_id, camada="C", valor=c.capacidade,
                    codificador_id=codificador_pipeline_id, confianca=dado_c.confianca,
                    codebook_versao=codebook.versao, criado_em=agora,
                    llm_call_id=llm_call_id, prompt_versao=prompt_versao,
                    schema_versao="CamadaC:v2", estado=c.estado,
                    justificativa_modelo=c.justificativa,
                )
                if c.estado == "presente":
                    capacidades_presentes += 1
                for span in c.spans_evidencia:
                    evidencia = evidencias_por_id.get(span.documento_id)
                    if evidencia is None:
                        continue
                    posicao = localizar(evidencia.texto, span.texto)
                    if posicao is None:
                        continue
                    repo.inserir_codificacao_span(
                        conn, codificacao_id, documento_id=span.documento_id,
                        span_inicio=posicao[0], span_fim=posicao[1], citacao=span.texto,
                    )
            progress(i + 1, len(campanhas), f"campanha {campanha.campanha_id}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": len(campanhas), "sucesso": sucesso, "falha": falha,
            "capacidades_presentes": capacidades_presentes,
        },
        concluido_em=_agora(),
    )
    return ResultadoPraC(
        total=len(campanhas), sucesso=sucesso, falha=falha,
        capacidades_presentes=capacidades_presentes, custo_usd=gasto_stage, parada=parada,
    )
