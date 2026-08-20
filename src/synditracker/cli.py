"""CLI de orquestração (Typer). IMPLEMENTATION_PLAN.md §6.

`init` e `doctor` são funcionais no M1. `ingest`/`process`/`review`/`export`/`eval` são
stubs que declaram a interface e falham de forma explícita — cada um é implementado no
milestone correspondente (§7), nunca fingido.
"""

from __future__ import annotations

import sqlite3
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NoReturn, cast

import typer
from rich.console import Console
from rich.table import Table

# O codebook e as mensagens da CLI são em pt-BR; o console do Windows costuma abrir em
# cp1252/cp850, que corrompe acentos e travessões. Forçar UTF-8 nos streams do processo.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")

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
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.db.repo import table_counts
from synditracker.discover.frontier import registrar_alvo
from synditracker.discover.queries import ConsultasError, load_consultas
from synditracker.discover.queries import gerar as gerar_consultas
from synditracker.discover.sweep import executar as executar_sweep
from synditracker.eval.harness import GoldEvento, avaliar_tier1, carregar_gold
from synditracker.extract.ladder import extrair as extrair_ladder
from synditracker.filter.gazetteer import GazetteerError, load_gazetteer, load_gazetteer_descoberta
from synditracker.filter.tier0 import CompiledGazetteer
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.registry import RegistryError, load_sources, sync_to_db
from synditracker.ingest.store_raw import ler as ler_bruto
from synditracker.ingest.tier1_rss import ingest_fonte
from synditracker.ingest.tier2_listing import ingest_listagem
from synditracker.ingest.tier3_adapter import ingest_adapter
from synditracker.ingest.urlnorm import dominio_de
from synditracker.llm import audit
from synditracker.llm.client import LLMError, extract
from synditracker.llm.prompts import PromptError
from synditracker.llm.router import RouterError, load_tiers, resolver_tier
from synditracker.llm.schemas import ExtracaoEvento, TriagemResultado
from synditracker.models import Nivel, PlanoDeColeta
from synditracker.resolve.blocking import chave_bloco
from synditracker.resolve.entities import (
    resolver_empresa,
    resolver_organizacao,
    seed_from_gazetteer,
)
from synditracker.settings import get_settings

app = typer.Typer(
    name="synditracker",
    help="Rastreador de ação sindical transnacional (PRA/FES).",
    no_args_is_help=True,
)
console = Console()


@app.command()
def init(
    config_dir: Path | None = typer.Option(
        None, "--config", help="Diretório de config (default: config/sindical)"
    ),
) -> None:
    """Cria o banco, aplica migrações e carrega o registro de fontes."""
    settings = get_settings()
    if config_dir is not None:
        settings.config_dir = config_dir

    conn = connect(settings.resolved_db_path)
    try:
        applied = apply_migrations(conn)
        if applied:
            console.print(f"[green]Migrações aplicadas:[/green] {applied}")
        else:
            console.print("[dim]Banco já está na versão mais recente.[/dim]")

        try:
            sources = load_sources(settings.sources_path)
            n = sync_to_db(conn, sources)
            console.print(f"[green]Fontes sincronizadas:[/green] {n}")
        except RegistryError as exc:
            console.print(f"[yellow]Aviso — registro de fontes não sincronizado:[/yellow] {exc}")

        try:
            gazetteer_config = load_gazetteer(settings.gazetteer_path)
            seed_from_gazetteer(conn, gazetteer_config)
            console.print(
                f"[green]Entidades canônicas semeadas:[/green] "
                f"{len(gazetteer_config.empresas)} empresas, "
                f"{len(gazetteer_config.sindicatos_atores)} organizações"
            )
        except GazetteerError as exc:
            console.print(f"[yellow]Aviso — gazetteer não semeado:[/yellow] {exc}")
    finally:
        conn.close()

    console.print(f"[bold green]OK[/bold green] — banco em {settings.resolved_db_path}")


@app.command()
def doctor() -> None:
    """Diagnóstico: banco, config, chaves de API. Primeiro comando a rodar quando algo quebra."""
    settings = get_settings()
    table = Table(title="synditracker doctor")
    table.add_column("Verificação")
    table.add_column("Estado")

    if settings.resolved_db_path.exists():
        conn = connect(settings.resolved_db_path)
        try:
            counts = table_counts(conn)
            resumo = ", ".join(f"{k}={v}" for k, v in counts.items())
            table.add_row("Banco de dados", f"[green]OK[/green] — {resumo}")
        except Exception as exc:  # noqa: BLE001 — diagnóstico deve reportar, não explodir
            table.add_row("Banco de dados", f"[red]ERRO[/red] — {exc}")
        finally:
            conn.close()
    else:
        table.add_row("Banco de dados", "[yellow]ausente[/yellow] — rode `synditracker init`")

    try:
        sources = load_sources(settings.sources_path)
        ativas = sum(1 for f in sources.fontes if f.ativa)
        table.add_row(
            "sources.yaml", f"[green]OK[/green] — {len(sources.fontes)} fontes ({ativas} ativas)"
        )
    except RegistryError as exc:
        table.add_row("sources.yaml", f"[red]ERRO[/red] — {exc}")

    try:
        codebook = load_codebook(settings.codebook_path)
        estado = "ratificado" if codebook.granularidade_decidida else "[yellow]scaffold[/yellow]"
        table.add_row("codebook.yaml", f"[green]OK[/green] — versão {codebook.versao} ({estado})")
    except CodebookError as exc:
        table.add_row("codebook.yaml", f"[red]ERRO[/red] — {exc}")

    try:
        gazetteer_config = load_gazetteer(settings.gazetteer_path)
        n_empresas = len(gazetteer_config.empresas)
        n_atores = len(gazetteer_config.sindicatos_atores)
        n_verbos = sum(len(v) for v in gazetteer_config.verbos_acao.values())
        table.add_row(
            "gazetteer.yaml",
            f"[green]OK[/green] — {n_empresas} empresas, {n_atores} atores, {n_verbos} verbos",
        )
    except GazetteerError as exc:
        table.add_row("gazetteer.yaml", f"[red]ERRO[/red] — {exc}")

    try:
        descoberta_config = load_gazetteer_descoberta(settings.gazetteer_descoberta_path)
        n_atores_d = len(descoberta_config.sindicatos_atores)
        n_genericos = sum(len(v) for v in descoberta_config.termos_genericos.values())
        table.add_row(
            "gazetteer_descoberta.yaml",
            f"[green]OK[/green] — {n_atores_d} atores, {n_genericos} termos genéricos",
        )
    except GazetteerError as exc:
        table.add_row("gazetteer_descoberta.yaml", f"[red]ERRO[/red] — {exc}")

    try:
        tiers_config = load_tiers(settings.tiers_path)
        resumo_tiers = ", ".join(
            f"{n}={t.provider}/{t.model}" for n, t in sorted(tiers_config.tiers.items())
        )
        table.add_row("tiers.yaml", f"[green]OK[/green] — {resumo_tiers}")
    except RouterError as exc:
        table.add_row("tiers.yaml", f"[red]ERRO[/red] — {exc}")

    for nome, valor in (
        ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
        ("DEEPSEEK_API_KEY", settings.deepseek_api_key),
    ):
        estado = "[green]definida[/green]" if valor else "[dim]não definida[/dim]"
        table.add_row(f"synditracker_{nome.lower()}", estado)

    console.print(table)


@app.command()
def ingest(
    tier: int = typer.Option(..., help="Tier de ingestão (1-5)"),
    fonte: str | None = typer.Option(None, help="Slug de uma fonte específica"),
    desde: str | None = typer.Option(
        None, help="Backfill: YYYY-MM-DD. Sem isso, Tier 2/3 usam a janela de `plano.janela_dias`."
    ),
) -> None:
    """Coleta documentos. Tier 1 (RSS/Atom, M2), Tier 2 (sitemap/listagem) e Tier 3
    (adaptador por site) implementados — ver IMPLEMENTACAO_DESCOBERTA.md."""
    if tier not in (1, 2, 3):
        console.print(
            f"[yellow]`ingest --tier {tier}` ainda não implementado[/yellow] — Tiers 1, 2 e 3 "
            "existem até agora. Ver IMPLEMENTACAO_DESCOBERTA.md."
        )
        raise typer.Exit(code=1)

    settings = get_settings()
    sources = load_sources(settings.sources_path)
    defaults = sources.defaults

    desde_data: date | None = None
    if desde is not None:
        try:
            desde_data = date.fromisoformat(desde)
        except ValueError as exc:
            console.print(f"[red]--desde inválido (esperado YYYY-MM-DD):[/red] {exc}")
            raise typer.Exit(code=1) from exc

    conn = connect(settings.resolved_db_path)
    fontes = repo.fontes_ativas_por_tier(conn, tier=tier)
    if fonte is not None:
        fontes = [f for f in fontes if f.slug == fonte]
        if not fontes:
            console.print(
                f"[red]Fonte '{fonte}' não encontrada entre as ativas do Tier {tier}.[/red]"
            )
            conn.close()
            raise typer.Exit(code=1)

    run_id = repo.iniciar_run(conn, comando=f"ingest --tier {tier}", iniciado_em=_agora())

    table = Table(title=f"ingest --tier {tier}")
    for coluna in ("Fonte", "Status", "Itens", "Novos", "Dup.", "Vazios", "Erros"):
        table.add_column(coluna)

    fontes_metricas: dict[str, dict[str, object]] = {}
    try:
        with Fetcher(
            user_agent=defaults.user_agent,
            respeitar_robots=defaults.respeitar_robots,
            rate_limit_rps=defaults.rate_limit_rps,
        ) as fetcher:
            for f in fontes:
                if tier == 1:
                    r1 = ingest_fonte(conn, f, fetcher)
                    table.add_row(
                        r1.fonte_slug,
                        _status_fmt(r1.status),
                        str(r1.itens_no_feed),
                        str(r1.novos),
                        str(r1.duplicados),
                        str(r1.vazios),
                        str(r1.erros_item) + (f" ({r1.erro})" if r1.erro else ""),
                    )
                    fontes_metricas[r1.fonte_slug] = {
                        "status": r1.status,
                        "itens": r1.itens_no_feed,
                        "novos": r1.novos,
                        "duplicados": r1.duplicados,
                        "vazios": r1.vazios,
                        "erros_item": r1.erros_item,
                    }
                    continue

                plano = _plano_de_fonte(f, console)
                if plano is None:
                    continue
                if tier == 2:
                    r2 = ingest_listagem(
                        conn,
                        f,
                        plano,
                        fetcher,
                        raw_base=settings.raw_data_dir,
                        desde=desde_data,
                    )
                    table.add_row(
                        r2.fonte_slug,
                        _status_fmt(r2.status),
                        str(r2.itens_na_listagem),
                        str(r2.novos),
                        str(r2.duplicados),
                        str(r2.vazios),
                        str(r2.erros_item) + (f" ({r2.erro})" if r2.erro else ""),
                    )
                    fontes_metricas[r2.fonte_slug] = {
                        "status": r2.status,
                        "itens": r2.itens_na_listagem,
                        "novos": r2.novos,
                        "duplicados": r2.duplicados,
                        "fora_do_filtro": r2.fora_do_filtro,
                        "fora_da_janela": r2.fora_da_janela,
                        "vazios": r2.vazios,
                        "erros_item": r2.erros_item,
                        "paginas_lidas": r2.paginas_lidas,
                    }
                else:  # tier == 3
                    r3 = ingest_adapter(
                        conn,
                        f,
                        plano,
                        fetcher,
                        raw_base=settings.raw_data_dir,
                        desde=desde_data,
                    )
                    table.add_row(
                        r3.fonte_slug,
                        _status_fmt(r3.status),
                        str(r3.itens_descobertos),
                        str(r3.novos),
                        str(r3.duplicados),
                        str(r3.vazios),
                        str(r3.erros_item) + (f" ({r3.erro})" if r3.erro else ""),
                    )
                    fontes_metricas[r3.fonte_slug] = {
                        "status": r3.status,
                        "itens": r3.itens_descobertos,
                        "novos": r3.novos,
                        "duplicados": r3.duplicados,
                        "vazios": r3.vazios,
                        "erros_item": r3.erros_item,
                    }
        metricas: dict[str, object] = {"fontes": fontes_metricas}
        repo.finalizar_run(
            conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora()
        )
    except Exception as exc:  # noqa: BLE001 — run precisa fechar com status de erro, não travar
        repo.finalizar_run(
            conn, run_id, status="erro", metricas={"erro": str(exc)}, concluido_em=_agora()
        )
        conn.close()
        raise
    conn.close()
    console.print(table)


def _status_fmt(status: str) -> str:
    return status if status == "ok" else f"[yellow]{status}[/yellow]"


def _plano_de_fonte(f: repo.FonteDB, console_: Console) -> PlanoDeColeta | None:
    """`fonte.plano` é JSON serializado por `ingest/registry.py` a partir de
    `sources.yaml`. `'{}'` (fonte sem plano configurado) é reportado, não fingido."""
    import json

    bruto = json.loads(f.plano) if f.plano else {}
    if not bruto:
        console_.print(
            f"[yellow]Fonte '{f.slug}' sem `plano` em sources.yaml — pulando.[/yellow]"
        )
        return None
    try:
        return PlanoDeColeta.model_validate(bruto)
    except Exception as exc:  # noqa: BLE001 — reporta e pula, não derruba o run inteiro
        console_.print(f"[red]Fonte '{f.slug}' com plano inválido:[/red] {exc}")
        return None


@app.command()
def reextract(
    fonte: str | None = typer.Option(None, help="Slug de uma fonte específica"),
    dominio: str | None = typer.Option(None, help="Filtrar por domínio"),
) -> None:
    """Reextrai título/data/texto a partir do HTML bruto arquivado — sem rede.
    IMPLEMENTACAO_DESCOBERTA.md §7.3 (loop de desenvolvimento normal do Tier 2/3)."""
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    documentos = repo.documentos_com_bruto(conn, fonte_slug=fonte, dominio=dominio)

    if not documentos:
        console.print("[yellow]Nenhum documento com HTML bruto arquivado encontrado.[/yellow]")
        conn.close()
        return

    reprocessados = 0
    falhas = 0
    for doc in documentos:
        try:
            corpo = ler_bruto(settings.raw_data_dir, doc.html_bruto_path)
        except OSError as exc:
            console.print(f"[red]doc {doc.id} ({doc.html_bruto_path}):[/red] {exc}")
            falhas += 1
            continue
        resultado = extrair_ladder(corpo, doc.url_canonica)
        repo.atualizar_extracao_documento(
            conn,
            doc.id,
            titulo=resultado.titulo,
            texto=resultado.texto,
            data_pub=resultado.data_pub,
            via_extracao=resultado.via if resultado.via != "nenhum" else None,
        )
        reprocessados += 1

    conn.close()
    console.print(f"Reextraídos: {reprocessados}, falhas de leitura: {falhas}.")


@app.command()
def sweep(
    orcamento_fetches: int = typer.Option(2000, help="Teto de fetches na execução"),
    orcamento_llm: int = typer.Option(0, help="Reservado para M2.7 — sem uso ainda"),
    orcamento_revisao: int = typer.Option(30, help="Reservado para M2.7 — sem uso ainda"),
    k_alvos: int = typer.Option(50, help="Quantos alvos da fronteira processar"),
    dry_run: bool = typer.Option(False, help="Só seleciona e mostra os alvos, sem rede"),
) -> None:
    """Varredura semanal de descoberta global. PRECOLETA.md, IMPLEMENTACAO_DESCOBERTA.md.

    Semeia a fronteira (consultas do codebook + domínios já ativos em sources.yaml) e
    processa até `k_alvos`, respeitando `orcamento_fetches`. Documentos que passam o
    Tier 0-D de descoberta entram em `documento`; a classificação fila-humana vs.
    reservatório é do Sorter (M2.7, ainda não implementado — ver task tracking)."""
    settings = get_settings()

    try:
        gazetteer_descoberta = load_gazetteer_descoberta(settings.gazetteer_descoberta_path)
    except GazetteerError as exc:
        console.print(f"[red]gazetteer_descoberta.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        consultas_config = load_consultas(settings.consultas_path)
    except ConsultasError as exc:
        console.print(f"[red]consultas.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    conn = connect(settings.resolved_db_path)
    agora = _agora()

    consultas = gerar_consultas(
        consultas_config, termos_genericos=gazetteer_descoberta.termos_genericos, rodada=0
    )
    for consulta in consultas:
        registrar_alvo(
            conn,
            tipo="consulta",
            chave=consulta.texto,
            modalidade="consulta",
            idioma=consulta.idioma,
            criado_em=agora,
        )
    try:
        sources = load_sources(settings.sources_path)
        for f in sources.fontes:
            if not f.ativa:
                continue
            registrar_alvo(
                conn,
                tipo="dominio",
                chave=str(f.url),
                modalidade="vertical",
                dominio=dominio_de(str(f.url)),
                idioma=f.idioma,
                criado_em=agora,
            )
    except RegistryError:
        pass  # sources.yaml é opcional para a varredura — consultas já bastam para semear

    run_id = repo.iniciar_run(conn, comando="sweep", iniciado_em=agora)
    try:
        with Fetcher(user_agent="SyndiTracker/0.1 (varredura; ver .env.example)") as fetcher:
            resultado = executar_sweep(
                conn,
                gazetteer_descoberta=gazetteer_descoberta,
                fetcher=fetcher,
                raw_base=settings.raw_data_dir,
                run_id=run_id,
                orcamento_fetches=orcamento_fetches,
                orcamento_llm=orcamento_llm,
                orcamento_revisao=orcamento_revisao,
                k_alvos=k_alvos,
                dry_run=dry_run,
            )
        repo.finalizar_run(
            conn,
            run_id,
            status="concluido",
            metricas={
                "alvos_processados": resultado.alvos_processados,
                "fetches": resultado.fetches,
                "candidatos": resultado.candidatos,
                "passaram_tier0d": resultado.passaram_tier0d,
                "novos": resultado.novos,
                "duplicados": resultado.duplicados,
                "erros": resultado.erros,
            },
            concluido_em=_agora(),
        )
    except Exception as exc:  # noqa: BLE001 — run precisa fechar com status de erro
        repo.finalizar_run(
            conn, run_id, status="erro", metricas={"erro": str(exc)}, concluido_em=_agora()
        )
        conn.close()
        raise
    conn.close()

    table = Table(title="sweep")
    table.add_column("Métrica")
    table.add_column("Valor")
    table.add_row("Alvos processados", str(resultado.alvos_processados))
    table.add_row("Fetches", str(resultado.fetches))
    table.add_row("Candidatos vistos", str(resultado.candidatos))
    table.add_row("Passaram Tier 0-D", str(resultado.passaram_tier0d))
    table.add_row("Documentos novos", str(resultado.novos))
    table.add_row("Duplicados", str(resultado.duplicados))
    table.add_row("Erros", str(resultado.erros))
    console.print(table)
    if dry_run:
        console.print("[dim]--dry-run: nenhum fetch de item nem gravação foi feito.[/dim]")


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@app.command()
def process(
    stage: str = typer.Option(
        ..., help="tier0 | tier1 | tier2 | campaign | pra_b | pra_c"
    ),
    limit: int | None = typer.Option(None),
) -> None:
    """Roda um estágio da cascata. tier0 (M3), tier1 (M4), tier2 (M5), campaign (M6) e
    pra_b/pra_c (Camadas B/C — proposta por LLM, humano sempre ratifica) implementados."""
    if stage == "tier0":
        _process_tier0(limit)
    elif stage == "tier1":
        _process_tier1(limit)
    elif stage == "tier2":
        _process_tier2(limit)
    elif stage == "campaign":
        _process_campaign()
    elif stage == "pra_b":
        _process_pra_b(limit)
    elif stage == "pra_c":
        _process_pra_c(limit)
    else:
        console.print(
            f"[yellow]`process --stage {stage}` ainda não implementado[/yellow] — só "
            "tier0, tier1, tier2, campaign, pra_b e pra_c existem até agora. "
            "Ver IMPLEMENTATION_PLAN.md §7 e DESIGN.md §6."
        )
        raise typer.Exit(code=1)


def _process_tier0(limit: int | None) -> None:
    settings = get_settings()
    gazetteer_config = load_gazetteer(settings.gazetteer_path)
    compiled = CompiledGazetteer(gazetteer_config)

    conn = connect(settings.resolved_db_path)
    docs = repo.documentos_pendentes_tier0(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage tier0 (limit={limit})", iniciado_em=_agora()
    )

    por_fonte: dict[str, dict[str, int]] = {}
    frequencia_termos: dict[str, int] = {}
    passaram = 0
    for doc in docs:
        resultado = compiled.passa(doc.texto, doc.titulo)
        repo.marcar_tier0(conn, doc.id, passou=resultado.passou)
        if resultado.passou:
            passaram += 1
        stats = por_fonte.setdefault(doc.fonte_slug, {"total": 0, "passaram": 0})
        stats["total"] += 1
        stats["passaram"] += int(resultado.passou)
        for termo in resultado.todos_os_termos():
            frequencia_termos[termo] = frequencia_termos.get(termo, 0) + 1

    total = len(docs)
    taxa_descarte = 1 - (passaram / total) if total else 0.0
    metricas: dict[str, object] = {
        "total": total,
        "passaram": passaram,
        "taxa_descarte": round(taxa_descarte, 4),
        "por_fonte": por_fonte,
        "frequencia_termos": frequencia_termos,
    }
    repo.finalizar_run(conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora())
    conn.close()

    table = Table(title="process --stage tier0")
    table.add_column("Fonte")
    table.add_column("Total")
    table.add_column("Passaram")
    table.add_column("Descarte")
    for slug, stats in sorted(por_fonte.items()):
        descarte_fonte = 1 - (stats["passaram"] / stats["total"]) if stats["total"] else 0.0
        table.add_row(slug, str(stats["total"]), str(stats["passaram"]), f"{descarte_fonte:.0%}")
    console.print(table)
    console.print(
        f"Total: {total} documentos, {passaram} passaram, "
        f"descarte geral = {taxa_descarte:.1%}"
    )


def _process_tier1(limit: int | None) -> None:
    settings = get_settings()
    if not settings.deepseek_api_key:
        console.print(
            "[red]DEEPSEEK_API_KEY não definida[/red] — configure "
            "SYNDITRACKER_DEEPSEEK_API_KEY (ver .env.example) antes de rodar "
            "`process --stage tier1`. Rode `synditracker doctor` para conferir."
        )
        raise typer.Exit(code=1)

    try:
        tier1 = resolver_tier(load_tiers(settings.tiers_path), 1)
    except RouterError as exc:
        console.print(f"[red]tiers.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    conn = connect(settings.resolved_db_path)
    docs = repo.documentos_pendentes_tier1(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage tier1 (limit={limit})", iniciado_em=_agora()
    )

    sucesso = 0
    falha = 0
    for doc in docs:
        contexto: dict[str, object] = {
            "idioma": doc.idioma,
            "titulo": doc.titulo,
            "texto": doc.texto or "",
        }
        agora = _agora()
        try:
            resultado = extract(
                TriagemResultado,
                contexto,
                tier1,
                prompt_nome=tier1.prompt,
                prompts_dir=settings.prompts_dir,
                api_key=settings.deepseek_api_key,
                max_retries=tier1.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn,
                run_id=run_id,
                tier=1,
                provider=tier1.provider,
                model=tier1.model,
                prompt_versao=tier1.prompt,
                documento_id=doc.id,
                tokens_in=None,
                tokens_cache_read=None,
                tokens_out=None,
                precos=tier1.preco_usd_por_milhao,
                json_valido=False,
                latencia_ms=None,
                criado_em=agora,
            )
            console.print(f"[red]doc {doc.id} falhou:[/red] {exc}")
            continue

        sucesso += 1
        repo.marcar_tier1(
            conn,
            doc.id,
            relevante=resultado.dado.e_acao_sindical,
            confianca=resultado.dado.confianca,
        )
        audit.registrar(
            conn,
            run_id=run_id,
            tier=1,
            provider=resultado.provider,
            model=resultado.model,
            prompt_versao=tier1.prompt,
            documento_id=doc.id,
            tokens_in=resultado.tokens_in,
            tokens_cache_read=resultado.tokens_cache_read,
            tokens_out=resultado.tokens_out,
            precos=tier1.preco_usd_por_milhao,
            json_valido=True,
            latencia_ms=resultado.latencia_ms,
            criado_em=agora,
        )

    metricas: dict[str, object] = {"total": len(docs), "sucesso": sucesso, "falha": falha}
    repo.finalizar_run(conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora())
    conn.close()
    console.print(f"Tier 1: {len(docs)} documentos, {sucesso} processados, {falha} falharam.")


def _process_tier2(limit: int | None) -> None:
    settings = get_settings()
    if not settings.deepseek_api_key:
        console.print(
            "[red]DEEPSEEK_API_KEY não definida[/red] — configure "
            "SYNDITRACKER_DEEPSEEK_API_KEY (ver .env.example) antes de rodar "
            "`process --stage tier2`. Rode `synditracker doctor` para conferir."
        )
        raise typer.Exit(code=1)

    try:
        tier2 = resolver_tier(load_tiers(settings.tiers_path), 2)
    except RouterError as exc:
        console.print(f"[red]tiers.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        console.print(f"[red]codebook.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    conn = connect(settings.resolved_db_path)
    docs = repo.documentos_pendentes_tier2(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage tier2 (limit={limit})", iniciado_em=_agora()
    )

    console.print("[dim]Carregando modelo de embeddings (local, sem chave)...[/dim]")
    gerador = GeradorEmbeddings(cache_dir=settings.data_dir / "embeddings_cache")
    store = NumpyVectorStore()
    for aberto in repo.eventos_abertos(conn):
        if aberto.data_evento:
            chave = chave_bloco(
                empresa_id=aberto.empresa_id, pais=aberto.pais, data_evento=aberto.data_evento
            )
            store.add(aberto.evento_id, aberto.vetor, bloco=chave)

    novos = 0
    fundidos = 0
    sem_bloco = 0
    falha = 0
    for doc in docs:
        contexto: dict[str, object] = {
            "idioma": doc.idioma,
            "titulo": doc.titulo,
            "texto": doc.texto or "",
        }
        agora = _agora()
        try:
            resultado = extract(
                ExtracaoEvento,
                contexto,
                tier2,
                prompt_nome=tier2.prompt,
                prompts_dir=settings.prompts_dir,
                api_key=settings.deepseek_api_key,
                max_retries=tier2.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn,
                run_id=run_id,
                tier=2,
                provider=tier2.provider,
                model=tier2.model,
                prompt_versao=tier2.prompt,
                documento_id=doc.id,
                tokens_in=None,
                tokens_cache_read=None,
                tokens_out=None,
                precos=tier2.preco_usd_por_milhao,
                json_valido=False,
                latencia_ms=None,
                criado_em=agora,
            )
            console.print(f"[red]doc {doc.id} falhou:[/red] {exc}")
            continue

        extracao = resultado.dado
        audit.registrar(
            conn,
            run_id=run_id,
            tier=2,
            provider=resultado.provider,
            model=resultado.model,
            prompt_versao=tier2.prompt,
            documento_id=doc.id,
            tokens_in=resultado.tokens_in,
            tokens_cache_read=resultado.tokens_cache_read,
            tokens_out=resultado.tokens_out,
            precos=tier2.preco_usd_por_milhao,
            json_valido=True,
            latencia_ms=resultado.latencia_ms,
            criado_em=agora,
        )

        data_bloco = extracao.data_evento or doc.data_pub
        vetor = gerador.embed(extracao.resumo)
        evento_id: int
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
                conn,
                tipo_repertorio=extracao.tipo_repertorio,
                data_inicio=extracao.data_evento,
                data_fim=extracao.data_evento,
                escala=None,
                criado_em=agora,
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

        # Camada A proposta pelo pipeline (CLAUDE.md decisão travada #4: codificacao é
        # tabela de fatos, não coluna) — a UI de revisão (M7) lê isto para pré-preencher
        # a tela de Evento e mostrar os spans de evidência destacados no texto.
        codificador_pipeline_id = f"pipeline:{resultado.provider}/{resultado.model}"
        repo.upsert_codificador(
            conn,
            id=codificador_pipeline_id,
            tipo="llm",
            rotulo=f"{resultado.provider}/{resultado.model}",
        )
        codificacao_id = repo.inserir_codificacao(
            conn,
            evento_id=evento_id,
            camada="A",
            valor=extracao.tipo_repertorio,
            codificador_id=codificador_pipeline_id,
            confianca=extracao.confianca,
            codebook_versao=codebook.versao,
            criado_em=agora,
        )
        for span in extracao.spans_evidencia:
            repo.inserir_codificacao_span(
                conn,
                codificacao_id,
                documento_id=doc.id,
                span_inicio=span.inicio,
                span_fim=span.fim,
                citacao=span.texto,
            )

    metricas: dict[str, object] = {
        "total": len(docs),
        "novos": novos,
        "fundidos": fundidos,
        "sem_bloco": sem_bloco,
        "falha": falha,
    }
    repo.finalizar_run(conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora())
    conn.close()
    console.print(
        f"Tier 2: {len(docs)} documentos — {novos} eventos novos, {fundidos} juntados a "
        f"eventos existentes, {sem_bloco} sem empresa/país/data para blocar, {falha} falharam."
    )


def _nome_de_alvo(conn: sqlite3.Connection, alvo: ChaveAlvo) -> str:
    if alvo.tipo == "empresa":
        row = conn.execute("SELECT nome FROM empresa WHERE id = ?", (alvo.empresa_id,)).fetchone()
        return str(row["nome"]) if row is not None else f"empresa #{alvo.empresa_id}"
    if alvo.tipo == "setor":
        return f"Setor: {alvo.setor}"
    if alvo.tipo == "estado":
        return f"Estado: {alvo.pais}"
    return "Alvo não identificado"


def _process_campaign() -> None:
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    run_id = repo.iniciar_run(conn, comando="process --stage campaign", iniciado_em=_agora())

    eventos_db = repo.eventos_para_campanha(conn)
    eventos = [
        EventoParaCampanha(
            evento_id=e.evento_id,
            alvo=ChaveAlvo(
                tipo=cast("TipoAlvo", e.alvo_tipo),
                empresa_id=e.alvo_empresa_id,
                setor=e.alvo_setor,
                pais=e.alvo_pais,
            ),
            data_inicio=e.data_inicio,
            paises=frozenset(e.paises),
            atores=frozenset(
                AtorDoEvento(organizacao_id=oid, nivel=cast(Nivel, nivel))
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
            conn,
            tipo=proposta.alvo.tipo,
            empresa_id=proposta.alvo.empresa_id,
            setor=proposta.alvo.setor,
            pais=proposta.alvo.pais,
        )
        campanha_id = repo.inserir_campanha(
            conn,
            nome=nome,
            alvo_empresa_id=proposta.alvo.empresa_id if proposta.alvo.tipo == "empresa" else None,
            alvo_id=alvo_id,
            corpo_coordenador_id=proposta.corpo_coordenador_id,
            evidencia_coordenacao=proposta.evidencia_coordenacao,
        )
        for evento_id in proposta.evento_ids:
            repo.vincular_campanha_evento(conn, campanha_id, evento_id)

    metricas: dict[str, object] = {
        "eventos_considerados": len(eventos),
        "campanhas_propostas": len(propostas),
        "com_coordenador": sum(1 for p in propostas if p.corpo_coordenador_id is not None),
        "sem_coordenador": sum(1 for p in propostas if p.corpo_coordenador_id is None),
    }
    repo.finalizar_run(conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora())
    conn.close()

    table = Table(title="process --stage campaign")
    table.add_column("Período")
    table.add_column("Países")
    table.add_column("Eventos")
    table.add_column("Corpo coordenador")
    for proposta in propostas:
        coord = (
            str(proposta.corpo_coordenador_id)
            if proposta.corpo_coordenador_id is not None
            else "[yellow]nenhum — possível coincidência[/yellow]"
        )
        table.add_row(
            f"{proposta.data_inicio}..{proposta.data_fim}",
            ", ".join(proposta.paises),
            str(len(proposta.evento_ids)),
            coord,
        )
    console.print(table)
    console.print(
        f"{len(propostas)} campanha(s) proposta(s) de {len(eventos)} evento(s) considerado(s)."
    )


def _process_pra_b(limit: int | None) -> None:
    """Camada B (recurso de poder) proposta por LLM, nível de evento. DESIGN.md §6:
    "Camadas B e C sempre com humano na alça" — isto insere `codificacao` com
    `codificador_id='pipeline:...'`, nunca ratifica. A UI de revisão já mostra essas
    linhas na lista de Camada B do evento, com botão de remover."""
    settings = get_settings()
    if not settings.deepseek_api_key:
        console.print(
            "[red]DEEPSEEK_API_KEY não definida[/red] — configure "
            "SYNDITRACKER_DEEPSEEK_API_KEY (ver .env.example) antes de rodar "
            "`process --stage pra_b`. Rode `synditracker doctor` para conferir."
        )
        raise typer.Exit(code=1)

    try:
        tier3 = resolver_tier(load_tiers(settings.tiers_path), 3)
    except RouterError as exc:
        console.print(f"[red]tiers.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        console.print(f"[red]codebook.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    conn = connect(settings.resolved_db_path)
    eventos = repo.eventos_pendentes_camada_b(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage pra_b (limit={limit})", iniciado_em=_agora()
    )

    codificador_pipeline_id = f"pipeline:{tier3.provider}/{tier3.model}"
    repo.upsert_codificador(
        conn, id=codificador_pipeline_id, tipo="llm", rotulo=f"{tier3.provider}/{tier3.model}"
    )

    sucesso = 0
    falha = 0
    recursos_propostos = 0
    for evento in eventos:
        agora = _agora()
        try:
            resultado = classificar_camada_b(
                codebook=codebook,
                repertorio=evento.tipo_repertorio,
                atores=[{"nome": nome, "nivel": nivel} for nome, nivel in evento.atores],
                paises=list(evento.paises),
                texto=evento.texto,
                alvo=tier3,
                prompt_nome=tier3.prompt,
                prompts_dir=settings.prompts_dir,
                api_key=settings.deepseek_api_key,
                max_retries=tier3.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn, run_id=run_id, tier=3, provider=tier3.provider, model=tier3.model,
                prompt_versao=tier3.prompt, documento_id=evento.documento_id,
                tokens_in=None, tokens_cache_read=None, tokens_out=None,
                precos=tier3.preco_usd_por_milhao, json_valido=False, latencia_ms=None,
                criado_em=agora,
            )
            console.print(f"[red]evento {evento.evento_id} falhou:[/red] {exc}")
            continue

        sucesso += 1
        audit.registrar(
            conn, run_id=run_id, tier=3, provider=resultado.provider, model=resultado.model,
            prompt_versao=tier3.prompt, documento_id=evento.documento_id,
            tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
            tokens_out=resultado.tokens_out, precos=tier3.preco_usd_por_milhao,
            json_valido=True, latencia_ms=resultado.latencia_ms, criado_em=agora,
        )

        dado_b = cast(ResultadoCamadaBProtocol, resultado.dado)
        for r in dado_b.recursos:
            codificacao_id = repo.inserir_codificacao(
                conn, evento_id=evento.evento_id, camada="B", valor=r.recurso, modo=r.modo,
                subdimensao=r.subdimensao, codificador_id=codificador_pipeline_id,
                confianca=dado_b.confianca, codebook_versao=codebook.versao,
                criado_em=agora,
            )
            repo.inserir_codificacao_span(
                conn, codificacao_id, documento_id=evento.documento_id,
                span_inicio=r.span_evidencia.inicio, span_fim=r.span_evidencia.fim,
                citacao=r.span_evidencia.texto,
            )
            recursos_propostos += 1

    metricas: dict[str, object] = {
        "total": len(eventos), "sucesso": sucesso, "falha": falha,
        "recursos_propostos": recursos_propostos,
    }
    repo.finalizar_run(conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora())
    conn.close()
    console.print(
        f"Camada B: {len(eventos)} eventos, {sucesso} processados ({recursos_propostos} "
        f"recursos propostos), {falha} falharam. Revisar em /eventos/<id> antes de contar "
        "como codificação final."
    )


def _process_pra_c(limit: int | None) -> None:
    """Camada C (capacidades de coordenação) proposta por LLM, nível de campanha —
    "só faz sentido no nível de Campanha" (DESIGN.md §6). Mesma disciplina do Camada B:
    propõe, nunca ratifica."""
    settings = get_settings()
    if not settings.deepseek_api_key:
        console.print(
            "[red]DEEPSEEK_API_KEY não definida[/red] — configure "
            "SYNDITRACKER_DEEPSEEK_API_KEY (ver .env.example) antes de rodar "
            "`process --stage pra_c`. Rode `synditracker doctor` para conferir."
        )
        raise typer.Exit(code=1)

    try:
        tier5 = resolver_tier(load_tiers(settings.tiers_path), 5)
    except RouterError as exc:
        console.print(f"[red]tiers.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    try:
        codebook = load_codebook(settings.codebook_path)
    except CodebookError as exc:
        console.print(f"[red]codebook.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    conn = connect(settings.resolved_db_path)
    campanhas = repo.campanhas_pendentes_camada_c(conn, limit=limit)
    run_id = repo.iniciar_run(
        conn, comando=f"process --stage pra_c (limit={limit})", iniciado_em=_agora()
    )

    codificador_pipeline_id = f"pipeline:{tier5.provider}/{tier5.model}"
    repo.upsert_codificador(
        conn, id=codificador_pipeline_id, tipo="llm", rotulo=f"{tier5.provider}/{tier5.model}"
    )

    sucesso = 0
    falha = 0
    capacidades_presentes = 0
    for campanha in campanhas:
        agora = _agora()
        try:
            resultado = classificar_camada_c(
                codebook=codebook,
                alvo_descricao=campanha.alvo_descricao,
                paises=list(campanha.paises),
                evidencia_coordenacao=campanha.evidencia_coordenacao,
                eventos_resumo=campanha.eventos_resumo,
                alvo=tier5,
                prompt_nome=tier5.prompt,
                prompts_dir=settings.prompts_dir,
                api_key=settings.deepseek_api_key,
                max_retries=tier5.max_retries,
            )
        except (LLMError, PromptError) as exc:
            falha += 1
            audit.registrar(
                conn, run_id=run_id, tier=5, provider=tier5.provider, model=tier5.model,
                prompt_versao=tier5.prompt, documento_id=None,
                tokens_in=None, tokens_cache_read=None, tokens_out=None,
                precos=tier5.preco_usd_por_milhao, json_valido=False, latencia_ms=None,
                criado_em=agora,
            )
            console.print(f"[red]campanha {campanha.campanha_id} falhou:[/red] {exc}")
            continue

        sucesso += 1
        audit.registrar(
            conn, run_id=run_id, tier=5, provider=resultado.provider, model=resultado.model,
            prompt_versao=tier5.prompt, documento_id=None,
            tokens_in=resultado.tokens_in, tokens_cache_read=resultado.tokens_cache_read,
            tokens_out=resultado.tokens_out, precos=tier5.preco_usd_por_milhao,
            json_valido=True, latencia_ms=resultado.latencia_ms, criado_em=agora,
        )

        dado_c = cast(ResultadoCamadaCProtocol, resultado.dado)
        for c in dado_c.capacidades:
            if not c.presente:
                continue  # só a presença é gravada — ausência não vira linha na tabela
            repo.inserir_codificacao(
                conn, campanha_id=campanha.campanha_id, camada="C", valor=c.capacidade,
                codificador_id=codificador_pipeline_id, confianca=dado_c.confianca,
                codebook_versao=codebook.versao, criado_em=agora,
            )
            capacidades_presentes += 1

    metricas: dict[str, object] = {
        "total": len(campanhas), "sucesso": sucesso, "falha": falha,
        "capacidades_presentes": capacidades_presentes,
    }
    repo.finalizar_run(conn, run_id, status="concluido", metricas=metricas, concluido_em=_agora())
    conn.close()
    console.print(
        f"Camada C: {len(campanhas)} campanhas, {sucesso} processadas "
        f"({capacidades_presentes} capacidades marcadas presentes), {falha} falharam. "
        "Revisar em /campanhas/<id> antes de contar como codificação final."
    )


@app.command()
def review(
    codificador: str | None = typer.Option(
        None, help="ID do codificador humano, ex.: humano:gja (default: humano:<usuário do SO>)"
    ),
    host: str | None = typer.Option(None, help="default: settings.review_host (127.0.0.1)"),
    port: int | None = typer.Option(None, help="default: settings.review_port (8420)"),
) -> None:
    """Sobe a UI de revisão local (FastAPI+HTMX). IMPLEMENTATION_PLAN.md §7 M7."""
    import getpass

    import uvicorn

    from synditracker.review.app import create_app

    settings = get_settings()
    if not settings.resolved_db_path.exists():
        console.print(
            "[red]Banco não encontrado[/red] — rode `synditracker init` primeiro."
        )
        raise typer.Exit(code=1)

    codificador_id = codificador or f"humano:{getpass.getuser()}"
    codificador_rotulo = codificador_id.split(":", 1)[-1]

    try:
        app_review = create_app(
            settings, codificador_id=codificador_id, codificador_rotulo=codificador_rotulo
        )
    except CodebookError as exc:
        console.print(f"[red]codebook.yaml inválido:[/red] {exc}")
        raise typer.Exit(code=1) from exc

    host_final = host or settings.review_host
    port_final = port or settings.review_port
    console.print(
        f"[bold green]UI de revisão em[/bold green] http://{host_final}:{port_final} "
        f"[dim](codificador: {codificador_id})[/dim]"
    )
    uvicorn.run(app_review, host=host_final, port=port_final, log_level="warning")


@app.command()
def export(
    fmt: str = typer.Option("csv", "--format", help="csv | json"),
    out: Path = typer.Option(Path("./export/")),
) -> None:
    """Exporta o dataset com proveniência e nota de viés. Implementado no M8."""
    _not_implemented("export", "M8")


@app.command(name="eval")
def eval_cmd(
    gold: Path = typer.Option(Path("gold/")),
    stage: str = typer.Option("tier1", help="só tier1 existe até agora (M4)"),
) -> None:
    """Compara o pipeline contra o gold standard (IMPLEMENTATION_PLAN.md §7 M0/M4)."""
    if stage != "tier1":
        console.print(f"[yellow]`eval --stage {stage}` ainda não implementado[/yellow] — só tier1.")
        raise typer.Exit(code=1)

    eventos = carregar_gold(gold)
    if not eventos:
        console.print(
            f"[yellow]Gold vazio em {gold}/eventos/[/yellow] — a Fase 0 (M0) ainda não "
            "fechou (IMPLEMENTATION_PLAN.md §7 M0 / §10 bloqueio 1). Nada para avaliar."
        )
        raise typer.Exit(code=1)

    settings = get_settings()
    if not settings.deepseek_api_key:
        console.print(
            f"[yellow]Gold tem {len(eventos)} eventos, mas DEEPSEEK_API_KEY não está "
            "definida[/yellow] — configure para rodar a avaliação de verdade."
        )
        raise typer.Exit(code=1)

    tier1 = resolver_tier(load_tiers(settings.tiers_path), 1)

    def _classificar(evento: GoldEvento) -> bool:
        resultado = extract(
            TriagemResultado,
            {
                "idioma": evento.documento_idioma,
                "titulo": evento.documento_titulo,
                "texto": evento.documento_texto,
            },
            tier1,
            prompt_nome=tier1.prompt,
            prompts_dir=settings.prompts_dir,
            api_key=settings.deepseek_api_key,
            max_retries=tier1.max_retries,
        )
        return resultado.dado.e_acao_sindical

    relatorio = avaliar_tier1(eventos, _classificar)
    if relatorio.recall is not None:
        console.print(
            f"Tier 1 vs. gold: {relatorio.corretos}/{relatorio.total} corretos "
            f"(recall={relatorio.recall:.1%})"
        )
    if relatorio.falhas:
        console.print(f"[yellow]Falhas:[/yellow] {', '.join(relatorio.falhas)}")


def _not_implemented(comando: str, milestone: str) -> NoReturn:
    console.print(
        f"[yellow]`{comando}` ainda não implementado[/yellow] — planejado para {milestone} "
        "(ver IMPLEMENTATION_PLAN.md §7)."
    )
    raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
