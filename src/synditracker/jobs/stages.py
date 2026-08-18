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
from synditracker.coding.codebook import CodebookError, load_codebook
from synditracker.coding.pra_classifier import (
    ResultadoCamadaBProtocol,
    ResultadoCamadaCProtocol,
    classificar_camada_b,
    classificar_camada_c,
)
from synditracker.db import repo
from synditracker.filter.gazetteer import GazetteerError, load_gazetteer
from synditracker.filter.tier0 import CompiledGazetteer
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier1_rss import ingest_fonte
from synditracker.ingest.tier2_listing import ingest_listagem
from synditracker.ingest.tier3_adapter import ingest_adapter
from synditracker.llm import audit
from synditracker.llm.audit import calcular_custo_usd
from synditracker.llm.client import LLMError, extract
from synditracker.llm.prompts import PromptError
from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.llm.schemas import ExtracaoEvento, TriagemResultado
from synditracker.models import Nivel, PlanoDeColeta
from synditracker.resolve.blocking import chave_bloco
from synditracker.resolve.entities import resolver_empresa, resolver_organizacao
from synditracker.settings import Settings

ProgressCB = Callable[[int, int, str], None]
Parada = Literal["cancelado", "orcamento"] | None

# Sentinela nunca setado — default de `cancel` para chamadas sem cancelamento (a CLI
# de terminal nunca precisa parar no meio, então nunca passa um Event real aqui).
SEM_CANCELAMENTO = threading.Event()


def _sem_progresso(atual: int, total: int, detalhe: str) -> None:
    pass


def _agora() -> str:
    return datetime.now(UTC).isoformat()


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

    fontes = repo.fontes_ativas_por_tier(conn, tier=tier)
    if fonte_slug is not None:
        fontes = [f for f in fontes if f.slug == fonte_slug]

    resultado = ResultadoIngest(tier=tier)
    run_id = repo.iniciar_run(conn, comando=f"ingest --tier {tier}", iniciado_em=_agora())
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
                    r1 = ingest_fonte(conn, f, fetcher)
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

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    sucesso = 0
    falha = 0
    parada: Parada = None

    for i, doc in enumerate(docs):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        contexto: dict[str, object] = {
            "idioma": doc.idioma, "titulo": doc.titulo, "texto": doc.texto or "",
        }
        agora = _agora()
        try:
            resultado = extract(
                TriagemResultado, contexto, tier1, prompt_nome=tier1.prompt,
                prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
                max_retries=tier1.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn, run_id=run_id, tier=1, provider=tier1.provider, model=tier1.model,
                prompt_versao=tier1.prompt, documento_id=doc.id, tokens_in=None,
                tokens_cache_read=None, tokens_out=None, precos=tier1.preco_usd_por_milhao,
                json_valido=False, latencia_ms=None, criado_em=agora,
            )
            progress(i + 1, len(docs), f"doc {doc.id} falhou: {exc}")
            continue

        sucesso += 1
        repo.marcar_tier1(
            conn, doc.id, relevante=resultado.dado.e_acao_sindical,
            confianca=resultado.dado.confianca,
        )
        audit.registrar(
            conn, run_id=run_id, tier=1, provider=resultado.provider, model=resultado.model,
            prompt_versao=tier1.prompt, documento_id=doc.id, tokens_in=resultado.tokens_in,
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

    progress(0, max(len(docs), 1), "carregando modelo de leitura de textos")
    gerador = GeradorEmbeddings(cache_dir=settings.data_dir / "embeddings_cache")
    store = NumpyVectorStore()
    for aberto in repo.eventos_abertos(conn):
        if aberto.data_evento:
            chave = chave_bloco(
                empresa_id=aberto.empresa_id, pais=aberto.pais, data_evento=aberto.data_evento
            )
            store.add(aberto.evento_id, aberto.vetor, bloco=chave)

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    novos = 0
    fundidos = 0
    sem_bloco = 0
    falha = 0
    parada: Parada = None

    for i, doc in enumerate(docs):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        contexto: dict[str, object] = {
            "idioma": doc.idioma, "titulo": doc.titulo, "texto": doc.texto or "",
        }
        agora = _agora()
        try:
            resultado = extract(
                ExtracaoEvento, contexto, tier2, prompt_nome=tier2.prompt,
                prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
                max_retries=tier2.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn, run_id=run_id, tier=2, provider=tier2.provider, model=tier2.model,
                prompt_versao=tier2.prompt, documento_id=doc.id, tokens_in=None,
                tokens_cache_read=None, tokens_out=None, precos=tier2.preco_usd_por_milhao,
                json_valido=False, latencia_ms=None, criado_em=agora,
            )
            progress(i + 1, len(docs), f"doc {doc.id} falhou: {exc}")
            continue

        extracao = resultado.dado
        audit.registrar(
            conn, run_id=run_id, tier=2, provider=resultado.provider, model=resultado.model,
            prompt_versao=tier2.prompt, documento_id=doc.id, tokens_in=resultado.tokens_in,
            tokens_cache_read=resultado.tokens_cache_read, tokens_out=resultado.tokens_out,
            precos=tier2.preco_usd_por_milhao, json_valido=True,
            latencia_ms=resultado.latencia_ms, criado_em=agora,
        )
        custo = calcular_custo_usd(
            tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
            tokens_out=resultado.tokens_out, precos=tier2.preco_usd_por_milhao,
        )
        gasto_stage += custo or 0.0

        data_bloco = extracao.data_evento or doc.data_pub
        vetor = gerador.embed(extracao.resumo)
        empresa_id = (
            resolver_empresa(conn, extracao.empresas_alvo[0]) if extracao.empresas_alvo else None
        )
        pais_principal = extracao.paises[0] if extracao.paises else None

        proposta = None
        if empresa_id is not None and pais_principal is not None and data_bloco:
            chave = chave_bloco(empresa_id=empresa_id, pais=pais_principal, data_evento=data_bloco)
            proposta = propor_vinculo(vetor, chave, store)

        if proposta is not None and proposta.evento_id_existente is not None:
            evento_id = proposta.evento_id_existente
            fundidos += 1
        else:
            evento_id = repo.inserir_evento(
                conn, tipo_repertorio=extracao.tipo_repertorio, data_inicio=extracao.data_evento,
                data_fim=extracao.data_evento, escala=None, criado_em=agora,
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
            organizacao_id = resolver_organizacao(conn, ator.nome, nivel=ator.nivel)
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
        )
        for span in extracao.spans_evidencia:
            repo.inserir_codificacao_span(
                conn, codificacao_id, documento_id=doc.id, span_inicio=span.inicio,
                span_fim=span.fim, citacao=span.texto,
            )
        progress(i + 1, len(docs), doc.titulo or f"doc {doc.id}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": len(docs), "novos": novos, "fundidos": fundidos,
            "sem_bloco": sem_bloco, "falha": falha,
        },
        concluido_em=_agora(),
    )
    return ResultadoTier2(
        total=len(docs), novos=novos, fundidos=fundidos, sem_bloco=sem_bloco,
        falha=falha, custo_usd=gasto_stage, parada=parada,
    )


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
    codificador_pipeline_id = f"pipeline:{tier3.provider}/{tier3.model}"
    repo.upsert_codificador(
        conn, id=codificador_pipeline_id, tipo="llm", rotulo=f"{tier3.provider}/{tier3.model}"
    )

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    sucesso = 0
    falha = 0
    recursos_propostos = 0
    parada: Parada = None

    for i, evento in enumerate(eventos):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        agora = _agora()
        try:
            resultado = classificar_camada_b(
                codebook=codebook, repertorio=evento.tipo_repertorio,
                atores=[{"nome": nome, "nivel": nivel} for nome, nivel in evento.atores],
                paises=list(evento.paises), texto=evento.texto, alvo=tier3,
                prompt_nome=tier3.prompt, prompts_dir=settings.prompts_dir,
                api_key=settings.openrouter_api_key, max_retries=tier3.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn, run_id=run_id, tier=3, provider=tier3.provider, model=tier3.model,
                prompt_versao=tier3.prompt, documento_id=evento.documento_id, tokens_in=None,
                tokens_cache_read=None, tokens_out=None, precos=tier3.preco_usd_por_milhao,
                json_valido=False, latencia_ms=None, criado_em=agora,
            )
            progress(i + 1, len(eventos), f"evento {evento.evento_id} falhou: {exc}")
            continue

        sucesso += 1
        audit.registrar(
            conn, run_id=run_id, tier=3, provider=resultado.provider, model=resultado.model,
            prompt_versao=tier3.prompt, documento_id=evento.documento_id,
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
        for r in dado_b.recursos:
            codificacao_id = repo.inserir_codificacao(
                conn, evento_id=evento.evento_id, camada="B", valor=r.recurso, modo=r.modo,
                subdimensao=r.subdimensao, codificador_id=codificador_pipeline_id,
                confianca=dado_b.confianca, codebook_versao=codebook.versao, criado_em=agora,
            )
            repo.inserir_codificacao_span(
                conn, codificacao_id, documento_id=evento.documento_id,
                span_inicio=r.span_evidencia.inicio, span_fim=r.span_evidencia.fim,
                citacao=r.span_evidencia.texto,
            )
            recursos_propostos += 1
        progress(i + 1, len(eventos), f"evento {evento.evento_id}")

    repo.finalizar_run(
        conn, run_id, status="cancelado" if parada else "concluido",
        metricas={
            "total": len(eventos), "sucesso": sucesso, "falha": falha,
            "recursos_propostos": recursos_propostos,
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
    codificador_pipeline_id = f"pipeline:{tier5.provider}/{tier5.model}"
    repo.upsert_codificador(
        conn, id=codificador_pipeline_id, tipo="llm", rotulo=f"{tier5.provider}/{tier5.model}"
    )

    gasto_inicial = repo.gasto_mes_atual(conn) if orcamento_mensal_usd is not None else 0.0
    gasto_stage = 0.0
    sucesso = 0
    falha = 0
    capacidades_presentes = 0
    parada: Parada = None

    for i, campanha in enumerate(campanhas):
        if cancel.is_set():
            parada = "cancelado"
            break
        if _checa_orcamento(gasto_inicial, gasto_stage, orcamento_mensal_usd):
            parada = "orcamento"
            break

        agora = _agora()
        try:
            resultado = classificar_camada_c(
                codebook=codebook, alvo_descricao=campanha.alvo_descricao,
                paises=list(campanha.paises), evidencia_coordenacao=campanha.evidencia_coordenacao,
                eventos_resumo=campanha.eventos_resumo, alvo=tier5, prompt_nome=tier5.prompt,
                prompts_dir=settings.prompts_dir, api_key=settings.openrouter_api_key,
                max_retries=tier5.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn, run_id=run_id, tier=5, provider=tier5.provider, model=tier5.model,
                prompt_versao=tier5.prompt, documento_id=None, tokens_in=None,
                tokens_cache_read=None, tokens_out=None, precos=tier5.preco_usd_por_milhao,
                json_valido=False, latencia_ms=None, criado_em=agora,
            )
            progress(i + 1, len(campanhas), f"campanha {campanha.campanha_id} falhou: {exc}")
            continue

        sucesso += 1
        audit.registrar(
            conn, run_id=run_id, tier=5, provider=resultado.provider, model=resultado.model,
            prompt_versao=tier5.prompt, documento_id=None, tokens_in=resultado.tokens_in,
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
        for c in dado_c.capacidades:
            if not c.presente:
                continue
            repo.inserir_codificacao(
                conn, campanha_id=campanha.campanha_id, camada="C", valor=c.capacidade,
                codificador_id=codificador_pipeline_id, confianca=dado_c.confianca,
                codebook_versao=codebook.versao, criado_em=agora,
            )
            capacidades_presentes += 1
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
