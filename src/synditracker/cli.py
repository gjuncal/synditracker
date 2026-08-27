"""CLI de orquestração (Typer). IMPLEMENTATION_PLAN.md §6.

`init` e `doctor` são funcionais no M1. `ingest`/`process`/`review`/`export`/`eval` são
stubs que declaram a interface e falham de forma explícita — cada um é implementado no
milestone correspondente (§7), nunca fingido.
"""

from __future__ import annotations

import sys
import threading
import time
from datetime import UTC, date, datetime
from pathlib import Path
from typing import NoReturn

import typer
from rich.console import Console
from rich.table import Table

# O codebook e as mensagens da CLI são em pt-BR; o console do Windows costuma abrir em
# cp1252/cp850, que corrompe acentos e travessões. Forçar UTF-8 nos streams do processo.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        if hasattr(_stream, "reconfigure"):
            _stream.reconfigure(encoding="utf-8")

from synditracker.coding.codebook import CodebookError, load_codebook
from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.db.repo import table_counts
from synditracker.discover.frontier import registrar_alvo
from synditracker.discover.gdelt import sourcelang_para
from synditracker.discover.queries import ConsultasError, load_consultas
from synditracker.discover.queries import gerar as gerar_consultas
from synditracker.discover.sweep import executar as executar_sweep
from synditracker.eval.harness import GoldEvento, carregar_gold
from synditracker.extract.ladder import extrair as extrair_ladder
from synditracker.filter.gazetteer import GazetteerError, load_gazetteer, load_gazetteer_descoberta
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.registry import RegistryError, load_sources, sync_to_db
from synditracker.ingest.store_raw import ler as ler_bruto
from synditracker.ingest.urlnorm import dominio_de
from synditracker.jobs import stages
from synditracker.jobs.agendador import normalizar_intervalo as agendador_normalizar_intervalo
from synditracker.jobs.runner import JobState
from synditracker.jobs.stages import EstagioError
from synditracker.llm.client import extract
from synditracker.llm.router import RouterError, TierConfig, load_tiers, resolver_tier
from synditracker.llm.schemas import ExtracaoEvento, TriagemResultado
from synditracker.resolve.entities import seed_from_gazetteer
from synditracker.settings import Settings, get_settings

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
def doctor(
    testar_provedores: bool = typer.Option(
        False,
        "--testar-provedores",
        help="Manda uma consulta real a cada provedor de busca e reporta o que responde.",
    ),
) -> None:
    """Diagnóstico: banco, config, chaves de API. Primeiro comando a rodar quando algo quebra.

    Sem `--testar-provedores` não toca a rede — é checagem de configuração, e um doctor
    que depende de internet mente sobre a causa quando a internet é o problema."""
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

    provedores = ["gdelt", "bing"]
    if settings.mediacloud_api_key:
        provedores.insert(1, "mediacloud")
    table.add_row(
        "Provedores de busca (sweep)",
        f"[green]{' -> '.join(provedores)}[/green]"
        + ("" if settings.mediacloud_api_key else " [dim](sem chave do Media Cloud)[/dim]"),
    )

    for nome, valor in (
        ("ANTHROPIC_API_KEY", settings.anthropic_api_key),
        ("DEEPSEEK_API_KEY", settings.deepseek_api_key),
        ("OPENROUTER_API_KEY", settings.openrouter_api_key),
        ("MEDIACLOUD_API_KEY", settings.mediacloud_api_key),
    ):
        estado = "[green]definida[/green]" if valor else "[dim]não definida[/dim]"
        table.add_row(f"synditracker_{nome.lower()}", estado)

    console.print(table)

    if testar_provedores:
        _testar_provedores_de_busca(settings)


def _testar_provedores_de_busca(settings: Settings) -> None:
    """Consulta real, um provedor por vez. Existe porque a sessão de 2026-08-26 mostrou
    que provedor de busca falha de formas que a configuração não revela: o GDELT respondeu
    2 de 11 braços (429 e handshake TLS de até 52 s), e três defeitos sobreviveram meses
    justamente por nunca terem tocado a API real (MELHORIAS_DESCOBERTA.md §4c)."""
    import time

    from synditracker.discover.sweep import provedores_padrao

    consulta = 'repeat2:"sindicato" (greve OR paralisação)'
    tabela = Table(title="provedores de busca — consulta real")
    for coluna in ("Provedor", "Status", "Artigos", "Tempo", "Detalhe"):
        tabela.add_column(coluna)

    provedores = provedores_padrao(settings.mediacloud_api_key)
    try:
        for i, provedor in enumerate(provedores):
            if i:
                time.sleep(5)  # o GDELT pede uma requisição a cada 5 s
            inicio = time.monotonic()
            resultado = provedor.buscar(consulta, idioma="pt", maxrecords=10, timespan="30d")
            cor = {"ok": "green", "429": "yellow"}.get(resultado.status, "red")
            tabela.add_row(
                provedor.nome,
                f"[{cor}]{resultado.status}[/{cor}]",
                str(len(resultado.artigos)),
                f"{time.monotonic() - inicio:.1f}s",
                (resultado.erro or "")[:60],
            )
    finally:
        for provedor in provedores:
            fechar = getattr(provedor, "close", None)
            if callable(fechar):
                fechar()

    console.print(tabela)
    if not settings.mediacloud_api_key:
        console.print(
            "[dim]Media Cloud fora da lista: sem chave. "
            "Ver MELHORIAS_DESCOBERTA.md §4e para habilitar.[/dim]"
        )


@app.command()
def ingest(
    tier: int = typer.Option(..., help="Tier de ingestão (1-5)"),
    fonte: str | None = typer.Option(None, help="Slug de uma fonte específica"),
    desde: str | None = typer.Option(
        None, help="Backfill: YYYY-MM-DD. Sem isso, Tier 2/3 usam a janela de `plano.janela_dias`."
    ),
    respeitar_cadencia: bool = typer.Option(
        False,
        "--respeitar-cadencia",
        help="Pula fonte cujo `cadencia_h` ainda não venceu (o que a coleta automática faz).",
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

    if desde is not None:
        try:
            date.fromisoformat(desde)
        except ValueError as exc:
            console.print(f"[red]--desde inválido (esperado YYYY-MM-DD):[/red] {exc}")
            raise typer.Exit(code=1) from exc

    if fonte is not None:
        conn = connect(settings.resolved_db_path)
        existe = any(f.slug == fonte for f in repo.fontes_ativas_por_tier(conn, tier=tier))
        conn.close()
        if not existe:
            console.print(
                f"[red]Fonte '{fonte}' não encontrada entre as ativas do Tier {tier}.[/red]"
            )
            raise typer.Exit(code=1)

    conn = connect(settings.resolved_db_path)
    try:
        resultado = stages.rodar_ingest(
            conn, settings, tier=tier, fonte_slug=fonte, desde=desde,
            respeitar_cadencia=respeitar_cadencia,
        )
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()

    for aviso in resultado.avisos:
        console.print(f"[yellow]{aviso}[/yellow]")

    table = Table(title=f"ingest --tier {tier}")
    for coluna in ("Fonte", "Status", "Itens", "Novos", "Dup.", "Vazios", "Erros"):
        table.add_column(coluna)
    for r in resultado.fontes:
        table.add_row(
            r.fonte_slug,
            _status_fmt(r.status),
            str(r.itens),
            str(r.novos),
            str(r.duplicados),
            str(r.vazios),
            str(r.erros_item) + (f" ({r.erro})" if r.erro else ""),
        )
    console.print(table)


def _status_fmt(status: str) -> str:
    return status if status == "ok" else f"[yellow]{status}[/yellow]"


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

    # A rodada vem do histórico, não é fixa: `gerar_consultas` rotaciona
    # `rotacao_paises` por rodada, e com `rodada=0` fixo o template que usa
    # `sourcecountry:{pais}` consultava o Brasil e mais nada, para sempre.
    rodada = repo.contar_varreduras(conn)
    consultas = gerar_consultas(
        consultas_config, termos_genericos=gazetteer_descoberta.termos_genericos, rodada=rodada
    )
    for consulta in consultas:
        # A chave carrega o `sourcelang:` porque `alvo_fronteira.chave` é UNIQUE e é o
        # texto da consulta. Sem isso, dois idiomas cujo braço tem o MESMO texto colidem
        # e só um sobrevive — medido em 2026-08-26: 13 dos 91 braços gerados repetem o
        # texto entre idiomas (`repeat2:"sindicato" (boicote OR ...)` sai igual em pt e
        # es, porque "sindicato" é termo genérico nos dois). `gdelt.buscar` monta
        # exatamente a mesma string final; só mudou onde ela é montada.
        codigo = sourcelang_para(consulta.idioma)
        registrar_alvo(
            conn,
            tipo="consulta",
            chave=f"{consulta.texto} sourcelang:{codigo}" if codigo else consulta.texto,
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
                mediacloud_api_key=settings.mediacloud_api_key,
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
    crescimento = resultado.alvos_verticais_novos + resultado.alvos_laterais_novos
    table.add_row(
        "Fronteira cresceu",
        (f"[green]+{crescimento}[/green]" if crescimento else "[yellow]+0[/yellow]")
        + f" (vertical {resultado.alvos_verticais_novos}, "
        f"lateral {resultado.alvos_laterais_novos})",
    )
    if resultado.sucessos_por_provedor:
        table.add_row(
            "Respostas por provedor",
            ", ".join(f"{k}={v}" for k, v in sorted(resultado.sucessos_por_provedor.items())),
        )
    if resultado.provedores_suspensos:
        table.add_row(
            "Provedores fora (429)",
            f"[yellow]{', '.join(resultado.provedores_suspensos)}[/yellow]",
        )
    console.print(table)
    if dry_run:
        console.print("[dim]--dry-run: nenhum fetch de item nem gravação foi feito.[/dim]")


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@app.command()
def process(
    stage: str = typer.Option(
        ..., help="tier0 | tier1 | tier2 | sort | campaign | pra_b | pra_c"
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
    elif stage == "sort":
        _process_sort(limit)
    elif stage == "campaign":
        _process_campaign()
    elif stage == "pra_b":
        _process_pra_b(limit)
    elif stage == "pra_c":
        _process_pra_c(limit)
    else:
        console.print(
            f"[yellow]`process --stage {stage}` ainda não implementado[/yellow] — só "
            "tier0, tier1, tier2, sort, campaign, pra_b e pra_c existem até agora. "
            "Ver IMPLEMENTATION_PLAN.md §7 e DESIGN.md §6."
        )
        raise typer.Exit(code=1)


def _print_estagio_error(exc: EstagioError) -> None:
    if exc.codigo == "chave_ausente":
        console.print(
            f"[red]{exc}[/red] Configure SYNDITRACKER_OPENROUTER_API_KEY (ver .env.example) "
            "antes de rodar este estágio. Rode `synditracker doctor` para conferir."
        )
    else:
        console.print(f"[red]{exc}[/red]")


def _process_tier0(limit: int | None) -> None:
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    try:
        r = stages.rodar_tier0(conn, settings, limit=limit)
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()

    table = Table(title="process --stage tier0")
    table.add_column("Fonte")
    table.add_column("Total")
    table.add_column("Passaram")
    table.add_column("Descarte")
    for slug, stats in sorted(r.por_fonte.items()):
        descarte_fonte = 1 - (stats["passaram"] / stats["total"]) if stats["total"] else 0.0
        table.add_row(slug, str(stats["total"]), str(stats["passaram"]), f"{descarte_fonte:.0%}")
    console.print(table)
    console.print(
        f"Total: {r.total} documentos, {r.passaram} passaram, "
        f"descarte geral = {r.taxa_descarte:.1%}"
    )


def _process_tier1(limit: int | None) -> None:
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    try:
        r = stages.rodar_tier1(conn, settings, limit=limit)
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()
    console.print(f"Tier 1: {r.total} documentos, {r.sucesso} processados, {r.falha} falharam.")


def _process_tier2(limit: int | None) -> None:
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    console.print("[dim]Carregando modelo de embeddings (local, sem chave)...[/dim]")
    try:
        r = stages.rodar_tier2(conn, settings, limit=limit)
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()
    console.print(
        f"Tier 2: {r.total} documentos — {r.novos} eventos novos, {r.fundidos} juntados a "
        f"eventos existentes, {r.sem_bloco} sem empresa/país/data para blocar, {r.falha} falharam."
    )


def _process_campaign() -> None:
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    r = stages.rodar_campaign(conn, settings)
    conn.close()

    table = Table(title="process --stage campaign")
    table.add_column("Período")
    table.add_column("Países")
    table.add_column("Eventos")
    table.add_column("Corpo coordenador")
    for p in r.propostas:
        coord = (
            str(p.corpo_coordenador_id)
            if p.corpo_coordenador_id is not None
            else "[yellow]nenhum — possível coincidência[/yellow]"
        )
        table.add_row(p.periodo, p.paises, str(p.n_eventos), coord)
    console.print(table)
    console.print(
        f"{r.campanhas_propostas} campanha(s) proposta(s) de {r.eventos_considerados} "
        f"evento(s) considerado(s)."
    )


def _process_sort(limit: int | None) -> None:
    """Sorter sobre documento de VARREDURA — taxonomia global do codebook, não a peneira
    Amazon do Tier 0. É o estágio que faz a descoberta ir a algum lugar: antes dele,
    `sweep` gravava e nada lia.

    Imprime o CANÁRIO ao fim (decisão travada nº 9). Sem ele, o seletor apodrece em
    silêncio: uma taxa de `outro` subindo significa que o Sorter deixou de reconhecer as
    categorias e está empurrando a diferença para a fila humana — que é o recurso escasso
    do projeto, não a folga."""
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    try:
        r = stages.rodar_sort(conn, settings, limit=limit)
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()

    tabela = Table(title="process --stage sort")
    tabela.add_column("Métrica")
    tabela.add_column("Valor", justify="right")
    tabela.add_row("Documentos de varredura", str(r.total))
    tabela.add_row("São ação sindical", str(r.acao_sindical))
    tabela.add_row("Descartados (não é ação sindical)", str(r.descartados))
    tabela.add_row("Falharam", str(r.falha))
    for destino in ("humano", "novidade", "proposto", "incerto"):
        if destino in r.por_rota:
            tabela.add_row(f"  → {destino}", str(r.por_rota[destino]))
    tabela.add_row("Custo", f"US$ {r.custo_usd:.4f}")
    console.print(tabela)

    taxa = r.taxa_outro
    if taxa is None:
        return
    if taxa > stages.LIMIAR_CANARIO_OUTRO:
        console.print(
            f"[yellow]CANÁRIO: {taxa:.0%} dos documentos com ação sindical caíram em "
            f"'outro'[/yellow] (limiar {stages.LIMIAR_CANARIO_OUTRO:.0%}). O Sorter está "
            "mandando para a fila humana mais do que o projeto revisa. Causa provável: "
            "vocabulário do codebook não cobre o que a varredura está trazendo — ver os "
            "clusters de novidade antes de aumentar o volume."
        )
    else:
        console.print(f"[dim]Canário de novidade: {taxa:.0%} (limiar "
                      f"{stages.LIMIAR_CANARIO_OUTRO:.0%}) — dentro do esperado.[/dim]")
    if r.novidade_sem_descricao:
        console.print(
            f"[yellow]{r.novidade_sem_descricao} evento(s) em 'outro' sem "
            "`descricao_do_tipo`[/yellow] — a detecção de novidade fica sem matéria-prima."
        )


def _process_pra_b(limit: int | None) -> None:
    """Camada B (recurso de poder) proposta por LLM, nível de evento. DESIGN.md §6:
    "Camadas B e C sempre com humano na alça" — isto insere `codificacao` com
    `codificador_id='pipeline:...'`, nunca ratifica. A UI de revisão já mostra essas
    linhas na lista de Camada B do evento, com botão de remover."""
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    try:
        r = stages.rodar_pra_b(conn, settings, limit=limit)
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()
    console.print(
        f"Camada B: {r.total} eventos, {r.sucesso} processados ({r.recursos_propostos} "
        f"recursos propostos), {r.falha} falharam. Revisar em /eventos/<id> antes de contar "
        "como codificação final."
    )


def _process_pra_c(limit: int | None) -> None:
    """Camada C (capacidades de coordenação) proposta por LLM, nível de campanha —
    "só faz sentido no nível de Campanha" (DESIGN.md §6). Mesma disciplina do Camada B:
    propõe, nunca ratifica."""
    settings = get_settings()
    conn = connect(settings.resolved_db_path)
    try:
        r = stages.rodar_pra_c(conn, settings, limit=limit)
    except EstagioError as exc:
        _print_estagio_error(exc)
        conn.close()
        raise typer.Exit(code=1) from exc
    conn.close()
    console.print(
        f"Camada C: {r.total} campanhas, {r.sucesso} processadas "
        f"({r.capacidades_presentes} capacidades marcadas presentes), {r.falha} falharam. "
        "Revisar em /campanhas/<id> antes de contar como codificação final."
    )


def _rodar_cadeia_uma_vez(settings: Settings, *, respeitar_cadencia: bool) -> JobState:
    """Roda a cadeia inteira na thread atual (sem JobManager: no terminal não há
    segunda coisa acontecendo) e devolve o estado final para quem for imprimir."""
    from synditracker.jobs import pipeline

    estado = JobState(titulo="Coleta automática", etapas=pipeline.etapas_iniciais())
    pipeline.rodar_cadeia_rotina(
        estado, threading.Event(), settings, respeitar_cadencia=respeitar_cadencia
    )
    if estado.status == "rodando":  # a cadeia só deixa 'rodando' se saiu por caminho feliz
        estado.status = "concluido"
    return estado


def _print_ciclo(estado: JobState) -> None:
    table = Table(title=f"{estado.titulo} — {estado.status}")
    for coluna in ("Etapa", "Situação", "Resultado"):
        table.add_column(coluna)
    for e in estado.etapas:
        table.add_row(e.rotulo, _status_fmt("ok" if e.status == "concluida" else e.status),
                      e.detalhe or "—")
    console.print(table)
    console.print(f"[dim]Custo do ciclo: US$ {estado.custo_usd:.4f}[/dim]")
    for aviso in estado.avisos:
        console.print(f"[yellow]{aviso}[/yellow]")
    if estado.erro:
        console.print(f"[red]{estado.erro}[/red]")


@app.command()
def auto(
    once: bool = typer.Option(
        False, "--once", help="Roda um ciclo e sai — a forma para Agendador de Tarefas/cron."
    ),
    intervalo_h: int = typer.Option(
        6, "--intervalo-h", help="Em modo contínuo: horas entre um ciclo e o próximo (1 a 168)."
    ),
    ignorar_cadencia: bool = typer.Option(
        False,
        "--ignorar-cadencia",
        help="Coleta de TODA fonte ativa, vencida ou não. Use só para forçar um ciclo.",
    ),
) -> None:
    """Coleta automática no terminal: roda a cadeia de rotina inteira (coletar →
    peneirar → triar → extrair → agrupar → codificar) sozinha.

    Equivalente headless do botão "Buscar novidades" e da coleta automática da UI web,
    para quem prefere agendar por fora (Agendador de Tarefas do Windows, cron) em vez
    de deixar o programa aberto.

    Por padrão respeita a `cadencia_h` de cada fonte, então rodar `--once` de hora em
    hora não significa bater de hora em hora em todo mundo — cada fonte só é buscada
    quando a frequência que ela declarou venceu. É isso que torna seguro agendar isto
    num intervalo curto.
    """
    settings = get_settings()
    respeitar = not ignorar_cadencia

    if once:
        estado = _rodar_cadeia_uma_vez(settings, respeitar_cadencia=respeitar)
        _print_ciclo(estado)
        raise typer.Exit(code=1 if estado.status == "erro" else 0)

    horas = agendador_normalizar_intervalo(intervalo_h)
    if horas != intervalo_h:
        console.print(f"[yellow]--intervalo-h ajustado para {horas} (limites: 1 a 168).[/yellow]")
    console.print(
        f"[bold green]Coleta automática ligada[/bold green] — um ciclo a cada {horas} h. "
        "[dim]Ctrl+C para parar.[/dim]"
    )
    try:
        while True:
            console.print(f"[dim]— ciclo em {_agora()} —[/dim]")
            estado = _rodar_cadeia_uma_vez(settings, respeitar_cadencia=respeitar)
            _print_ciclo(estado)
            if estado.erro_codigo == "orcamento":
                # Não encerra: o teto é mensal e a virada do mês destrava sozinha.
                console.print("[yellow]Teto mensal alcançado — seguindo em espera.[/yellow]")
            time.sleep(horas * 3600)
    except KeyboardInterrupt:
        console.print()
        console.print("[dim]Coleta automática interrompida.[/dim]")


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
def start(
    host: str | None = typer.Option(None, help="default: settings.review_host (127.0.0.1)"),
    port: int | None = typer.Option(None, help="default: settings.review_port (8420)"),
    abrir_navegador: bool = typer.Option(
        True, "--abrir-navegador/--sem-navegador", help="Abre o navegador sozinho ao subir"
    ),
) -> None:
    """O que o launcher (SyndiTracker.bat/.command) chama — cria o banco na primeira
    vez sem exigir `init` manual, sobe a UI web e abre o navegador direto no
    assistente de primeira execução quando ainda não há chave configurada. Plano de
    UI web, fase 1: "duplo clique → navegador aberto"."""
    import getpass
    import threading
    import webbrowser

    import uvicorn

    from synditracker.review.app import create_app

    settings = get_settings()
    primeira_vez = not settings.resolved_db_path.exists()
    if primeira_vez:
        conn = connect(settings.resolved_db_path)
        try:
            apply_migrations(conn)
            try:
                sync_to_db(conn, load_sources(settings.sources_path))
            except RegistryError as exc:
                console.print(f"[yellow]Registro de fontes não sincronizado:[/yellow] {exc}")
            try:
                seed_from_gazetteer(conn, load_gazetteer(settings.gazetteer_path))
            except GazetteerError as exc:
                console.print(f"[yellow]Vocabulário de filtro não carregado:[/yellow] {exc}")
        finally:
            conn.close()
        console.print("[dim]Primeira execução — banco criado.[/dim]")

    codificador_id = f"humano:{getpass.getuser()}"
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
    url = f"http://{host_final}:{port_final}"
    destino = "/comecar" if primeira_vez or not settings.openrouter_api_key else "/"

    if abrir_navegador:
        threading.Timer(1.2, lambda: webbrowser.open(url + destino)).start()

    console.print(f"[bold green]SyndiTracker rodando em[/bold green] {url}{destino}")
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
    stage: str = typer.Option("tier1", help="tier1 | tier2"),
    concorrencia: int | None = typer.Option(
        None, help="Chamadas simultâneas; default: SYNDITRACKER_CONCORRENCIA_LLM."
    ),
) -> None:
    """Compara o pipeline contra o gold standard (IMPLEMENTATION_PLAN.md §7 M0/M4).

    `--stage tier2` mede o que o CLAUDE.md manda medir e não presumir: aderência a
    schema JSON e acerto de categoria do modelo barato.
    """
    if stage not in {"tier1", "tier2"}:
        console.print(f"[yellow]`eval --stage {stage}` não existe[/yellow] — use tier1 ou tier2.")
        raise typer.Exit(code=1)

    eventos = carregar_gold(gold)
    if not eventos:
        console.print(
            f"[yellow]Gold vazio em {gold}/eventos/[/yellow] — a Fase 0 (M0) ainda não "
            "fechou (IMPLEMENTATION_PLAN.md §7 M0 / §10 bloqueio 1). Nada para avaliar."
        )
        raise typer.Exit(code=1)

    settings = get_settings()
    if not settings.openrouter_api_key:
        console.print(
            f"[yellow]Gold tem {len(eventos)} eventos, mas OPENROUTER_API_KEY não está "
            "definida[/yellow] — configure para rodar a avaliação de verdade."
        )
        raise typer.Exit(code=1)

    grau = concorrencia or settings.concorrencia_llm
    tiers = load_tiers(settings.tiers_path)

    if stage == "tier1":
        _eval_tier1(eventos, settings, resolver_tier(tiers, 1), grau)
    else:
        _eval_tier2(eventos, settings, resolver_tier(tiers, 2), grau)


def _eval_tier1(
    eventos: list[GoldEvento], settings: Settings, tier1: TierConfig, grau: int
) -> None:
    from synditracker.eval.harness import avaliar_tier1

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
            api_key=settings.openrouter_api_key,
            max_retries=tier1.max_retries,
        )
        return resultado.dado.e_acao_sindical

    relatorio = avaliar_tier1(eventos, _classificar, concorrencia=grau)
    if relatorio.recall is not None:
        console.print(
            f"Tier 1 vs. gold: {relatorio.corretos}/{relatorio.total} corretos "
            f"(recall={relatorio.recall:.1%})"
        )
    if relatorio.discordancias:
        console.print(f"[yellow]Discordou do gold:[/yellow] {', '.join(relatorio.discordancias)}")
    _imprimir_erros(relatorio.erros)


def _eval_tier2(
    eventos: list[GoldEvento], settings: Settings, tier2: TierConfig, grau: int
) -> None:
    from synditracker.eval.harness import avaliar_tier2

    com_esperado = [e for e in eventos if e.tier2_esperado is not None]
    if not com_esperado:
        console.print("[yellow]Nenhum evento do gold tem `tier2_esperado`.[/yellow]")
        raise typer.Exit(code=1)

    def _extrair(evento: GoldEvento) -> ExtracaoEvento:
        resultado = extract(
            ExtracaoEvento,
            {
                "idioma": evento.documento_idioma,
                "titulo": evento.documento_titulo,
                "texto": evento.documento_texto,
            },
            tier2,
            prompt_nome=tier2.prompt,
            prompts_dir=settings.prompts_dir,
            api_key=settings.openrouter_api_key,
            max_retries=tier2.max_retries,
        )
        return resultado.dado

    relatorio = avaliar_tier2(com_esperado, _extrair, concorrencia=grau)

    tabela = Table(title=f"Tier 2 vs. gold ({relatorio.total} eventos)")
    tabela.add_column("Campo")
    tabela.add_column("Acertos", justify="right")
    tabela.add_column("Taxa", justify="right")
    if relatorio.aderencia_schema is not None:
        tabela.add_row(
            "[bold]JSON válido (aderência a schema)[/bold]",
            f"{relatorio.extraidos}/{relatorio.total}",
            f"{relatorio.aderencia_schema:.1%}",
        )
    for campo in relatorio.campos:
        taxa = campo.taxa
        cor = "green" if taxa is not None and taxa >= 0.8 else "yellow"
        tabela.add_row(
            campo.campo,
            f"{campo.acertos}/{campo.comparaveis}",
            f"[{cor}]{taxa:.1%}[/{cor}]" if taxa is not None else "—",
        )
    console.print(tabela)

    if relatorio.confusao_repertorio:
        confusao = Table(title="Camada A — onde errou a categoria")
        for coluna in ("Esperado", "Previsto", "n"):
            confusao.add_column(coluna)
        for esperado, previsto, n in relatorio.confusao_repertorio:
            confusao.add_row(esperado, previsto, str(n))
        console.print(confusao)

    _imprimir_erros(relatorio.erros)
    idiomas = {e.documento_idioma for e in com_esperado}
    if idiomas == {"en"}:
        console.print(
            "[dim]Aviso de cobertura: os 30 documentos do gold são todos em inglês. "
            "O risco de qualidade multilíngue declarado no CLAUDE.md NÃO é medido "
            "aqui.[/dim]"
        )


def _imprimir_erros(erros: tuple[tuple[str, str], ...]) -> None:
    """Erro de chamada é diagnóstico separado de discordância — ver `avaliar_tier1`."""
    if not erros:
        return
    console.print(f"[red]{len(erros)} chamada(s) não completaram:[/red]")
    for evento_id, mensagem in erros:
        console.print(f"  [red]{evento_id}[/red]: {mensagem}")


def _not_implemented(comando: str, milestone: str) -> NoReturn:
    console.print(
        f"[yellow]`{comando}` ainda não implementado[/yellow] — planejado para {milestone} "
        "(ver IMPLEMENTATION_PLAN.md §7)."
    )
    raise typer.Exit(code=1)


if __name__ == "__main__":
    app()
