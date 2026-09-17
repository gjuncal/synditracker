"""Orquestrador da varredura semanal. IMPLEMENTACAO_DESCOBERTA.md §5.5, PRECOLETA.md §2/§8.

Mesmo padrão do resto do pipeline: `ingest` popula `documento`; `process --stage X`
classifica depois. `sweep` só popula `documento` (com `varredura_id`, já filtrado pelo
Tier 0-D de descoberta) e atualiza a fronteira — a decisão fila humana vs. reservatório é
do Sorter (M2.7, um `process --stage sort` futuro), que ainda não existe neste módulo.

M4 separa descoberta e processamento por uma fila persistente. O HTML integral de um
rejeitado não entra no banco: fica somente um trecho limitado, hash e motivo durante a
janela de auditoria. A política adaptativa continua desligada até o gate factual.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin

from lxml import html as lxml_html

from synditracker.db import repo
from synditracker.discover import budget, candidates, frontier
from synditracker.discover.bing import BingNews
from synditracker.discover.cascata import ProvedorEmCascata
from synditracker.discover.frontier import Alvo, aplicar_backoff, registrar_resultado, selecionar
from synditracker.discover.gdelt import ArtigoBusca, GdeltDoc, ProvedorBusca
from synditracker.discover.lateral import (
    extrair_links_saida,
    vale_como_alvo,
    vale_como_link,
)
from synditracker.discover.mediacloud import MediaCloud
from synditracker.discover.traducao import para_busca_simples
from synditracker.discover.vertical import inferir_padrao_caminho, montar_url_arquivo
from synditracker.extract.hashing import content_hash
from synditracker.extract.ladder import extrair
from synditracker.extract.lang import detectar
from synditracker.extract.structured import parece_listagem
from synditracker.filter.gazetteer import GazetteerDescobertaConfig
from synditracker.filter.tier0 import CompiledGazetteer
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.store_raw import arquivar
from synditracker.ingest.urlnorm import canonicalizar, dominio_de

_BACKOFF_429_MINUTOS = 15
MAX_CANDIDATOS_POR_CONSULTA = 75
MAX_PAGINAS_POR_DOMINIO = 3
TEMPO_MAXIMO_SEGUNDOS = 3600

# Tetos de crescimento da fronteira por varredura. A modalidade lateral existe para
# descobrir DOMÍNIO novo, não para copiar o grafo de links da web.
MAX_LATERAIS_POR_DOCUMENTO = 3
MAX_LATERAIS_POR_VARREDURA = 100


# `varredura_id` de uma execução de ensaio. Nunca corresponde a linha nenhuma no banco —
# é o que permite `--dry-run` devolver um `ResultadoVarredura` completo sem gravar nada.
VARREDURA_SIMULADA = 0



def _sem_progresso(atual: int, total: int, detalhe: str) -> None:
    pass


def _rotulo_do_alvo(alvo: Alvo) -> str:
    """O que a tela mostra enquanto o alvo é processado. Consulta é texto longo de
    operadores de busca — cortar é melhor que estourar a linha."""
    if alvo.modalidade == "consulta":
        return f"consulta ({alvo.idioma or '?'}): {alvo.chave[:48]}"
    return f"{alvo.modalidade}: {alvo.dominio or alvo.chave[:48]}"


def provedores_padrao(mediacloud_api_key: str | None = None) -> list[ProvedorBusca]:
    """Ordem da cascata, e o porquê de cada posição:

    1. **GDELT** — semântica mais rica (`theme:`, `near`, `repeat`, janela temporal) e a
       cauda longa da imprensa regional. Medido em 2026-08-26: numa consulta idêntica ao
       Bing, devolveu 40 jornais regionais australianos e ZERO domínios em comum.
    2. **Media Cloud** — curadoria acadêmica, citável, cota folgada (4.000/semana contra
       as ~50 de uma varredura). Só entra se houver chave.
    3. **Bing News** — índice comercial, a cabeça da imprensa nacional. Por último porque
       é endpoint não documentado de uma empresa que aposentou suas APIs de busca em
       ago/2025: funciona, mas não é contrato.
    """
    provedores: list[ProvedorBusca] = [GdeltDoc()]
    mc = MediaCloud(mediacloud_api_key)
    if mc.disponivel():
        provedores.append(mc)
    else:
        mc.close()
    provedores.append(BingNews())
    return provedores


@dataclass
class ResultadoVarredura:
    varredura_id: int
    alvos_processados: int = 0
    fetches: int = 0
    candidatos: int = 0
    passaram_tier0d: int = 0
    novos: int = 0
    duplicados: int = 0
    erros: int = 0
    fetches_sucesso: int = 0
    status_busca_atual: str | None = None
    # Qual provedor de busca de fato respondeu, e quem saiu de cena por 429. Uma
    # varredura que rodou inteira no provedor de reserva PRECISA dizer isso — senão o
    # número de documentos parece normal e o fato de a fonte principal estar fora passa
    # despercebido até alguém investigar por que o recall caiu.
    sucessos_por_provedor: dict[str, int] = field(default_factory=dict)
    provedores_suspensos: tuple[str, ...] = ()
    # Quanto a fronteira CRESCEU nesta execução. É a métrica que distingue "a varredura
    # rodou" de "a varredura aprendeu alguma coisa" — com a fronteira estática que
    # existia antes do item 3.1, estes dois seriam sempre zero.
    alvos_verticais_novos: int = 0
    alvos_laterais_novos: int = 0
    # Cancelada pelo usuário no meio: o que já entrou está gravado e a varredura fecha
    # como `concluida` mesmo assim — a fronteira registrou o que aprendeu até aqui, e
    # marcar como erro faria o painel reportar falha onde houve interrupção.
    cancelada: bool = False
    pendentes_fetch: int = 0
    retries_agendados: int = 0


def executar(
    conn: sqlite3.Connection,
    *,
    gazetteer_descoberta: GazetteerDescobertaConfig,
    fetcher: Fetcher,
    raw_base: Path,
    run_id: int | None,
    orcamento_fetches: int,
    orcamento_llm: int,
    orcamento_revisao: int,
    provedor_busca: ProvedorBusca | None = None,
    mediacloud_api_key: str | None = None,
    k_alvos: int = 50,
    dry_run: bool = False,
    progress: Callable[[int, int, str], None] = _sem_progresso,
    cancel: threading.Event | None = None,
) -> ResultadoVarredura:
    agora = datetime.now(UTC)
    tier0d = CompiledGazetteer(gazetteer_descoberta, modo="descoberta")
    provedor: ProvedorBusca = provedor_busca or ProvedorEmCascata(
        provedores_padrao(mediacloud_api_key)
    )

    # `--dry-run` NÃO grava. Achado em 2026-08-27 olhando o painel: a execução de ensaio
    # feita mais cedo tinha deixado uma linha em `varredura` com `status='concluida'` e
    # `fetches=0`, e a tela passou a reportar "Última varredura (concluída)" — ou seja,
    # um comando que promete "sem rede" fazia o painel afirmar que a descoberta global
    # já tinha rodado. `varredura=0` é justamente o indicador que distingue "nunca
    # rodou" de "rodou e não achou nada"; corrompê-lo com um ensaio é pior que não ter
    # o ensaio. A seleção de alvos (`selecionar`) é só leitura, então o dry-run continua
    # mostrando exatamente o que mostrava.
    varredura_id = (
        VARREDURA_SIMULADA
        if dry_run
        else repo.iniciar_varredura(
            conn,
            run_id=run_id,
            iniciada_em=agora.isoformat(),
            orcamento_fetches=orcamento_fetches,
            orcamento_llm=orcamento_llm,
            orcamento_revisao=orcamento_revisao,
        )
    )
    resultado = ResultadoVarredura(varredura_id=varredura_id)

    if not dry_run:
        budget.inicializar(
            conn,
            varredura_id,
            {
                "alvos": k_alvos,
                "candidatos_por_consulta": MAX_CANDIDATOS_POR_CONSULTA,
                "fetches": orcamento_fetches,
                "paginas_por_dominio": MAX_PAGINAS_POR_DOMINIO,
                "chamadas_llm": orcamento_llm,
                "custo_usd": 0,
                "tempo_segundos": TEMPO_MAXIMO_SEGUNDOS,
            },
            # Uma cascata já despachada pode descobrir que precisou de até dois
            # fallbacks. Esta é a única ultrapassagem aceita e fica registrada.
            tolerancias={"fetches": 2},
        )

    try:
        alvos = selecionar(conn, k=k_alvos, agora_iso=agora.isoformat())
        resultado.alvos_processados = len(alvos)

        if not dry_run:
            candidates.expirar_pendentes(conn, agora=datetime.now(UTC).isoformat())
            for indice, alvo in enumerate(alvos):
                if cancel is not None and cancel.is_set():
                    resultado.cancelada = True
                    break
                if resultado.fetches >= orcamento_fetches:
                    break
                if not budget.reservar(conn, varredura_id, "alvos", 1):
                    break
                budget.consumir(conn, varredura_id, "alvos", 1)
                iniciado = datetime.now(UTC)
                resultado.status_busca_atual = None
                antes = (
                    resultado.fetches, resultado.fetches_sucesso,
                    resultado.candidatos, resultado.duplicados,
                    resultado.erros, resultado.novos, resultado.passaram_tier0d,
                )
                progress(indice, len(alvos), _rotulo_do_alvo(alvo))
                repo.tocar_varredura(
                    conn, varredura_id, estagio="coletando", agora=iniciado.isoformat()
                )
                sucessos = _processar_alvo(
                    conn,
                    alvo,
                    fetcher,
                    provedor,
                    tier0d,
                    raw_base,
                    varredura_id,
                    resultado,
                    orcamento_fetches=orcamento_fetches,
                    cota_fetches=max(1, orcamento_fetches // max(1, len(alvos))),
                )
                registrar_resultado(
                    conn, alvo.id, sucessos=sucessos, agora_iso=datetime.now(UTC).isoformat()
                )
                concluido = datetime.now(UTC)
                _registrar_diagnostico_alvo(
                    conn, varredura_id, alvo, provedor, iniciado, concluido, antes, resultado
                )
                progress(indice + 1, len(alvos), f"{resultado.novos} documento(s) novo(s)")

            # Redistribui saldo não usado depois de todos os estratos terem recebido a
            # primeira cota. O fim do orçamento mantém a fila, nunca vira rejeição.
            for candidato in candidates.pendentes(
                conn, agora=datetime.now(UTC).isoformat()
            ):
                if cancel is not None and cancel.is_set():
                    resultado.cancelada = True
                    break
                if resultado.fetches >= orcamento_fetches:
                    break
                if _processar_candidato(
                    conn, candidato, fetcher, tier0d, raw_base, varredura_id, resultado
                ):
                    pass

            fila = conn.execute(
                """SELECT estado, COUNT(*) AS n FROM candidato_descoberta
                   WHERE estado IN ('aguardando_fetch','retry_agendado') GROUP BY estado"""
            ).fetchall()
            por_estado = {str(row["estado"]): int(row["n"]) for row in fila}
            resultado.pendentes_fetch = por_estado.get("aguardando_fetch", 0)
            resultado.retries_agendados = por_estado.get("retry_agendado", 0)

        if isinstance(provedor, ProvedorEmCascata):
            resultado.sucessos_por_provedor = dict(provedor.sucessos_por_provedor)
            resultado.provedores_suspensos = tuple(sorted(provedor.suspensos))

        if not dry_run:
            repo.atualizar_metricas_varredura(
                conn,
                varredura_id,
                fetches=resultado.fetches,
                chamadas_llm=0,
                tokens_economizados=0,
                novos_para_revisao=0,
            )
            repo.finalizar_varredura(
                conn, varredura_id, status="concluida", concluida_em=datetime.now(UTC).isoformat()
            )
            # Valores que dependem do Sorter (LLM/evento/fila) seguem explicitamente
            # parciais. A função lê o banco e pode rodar quantas vezes forem precisas.
            repo.finalizar_metricas_varredura(
                conn, varredura_id, agora=datetime.now(UTC).isoformat()
            )
    except Exception:
        if not dry_run:
            repo.finalizar_varredura(
                conn, varredura_id, status="erro", concluida_em=datetime.now(UTC).isoformat()
            )
        raise
    finally:
        # Só fecha o que ESTE módulo criou — provedor injetado é de quem injetou.
        if provedor_busca is None:
            fechar = getattr(provedor, "close", None)
            if callable(fechar):
                fechar()

    return resultado


def _registrar_diagnostico_alvo(
    conn: sqlite3.Connection,
    varredura_id: int,
    alvo: Alvo,
    provedor: ProvedorBusca,
    iniciado: datetime,
    concluido: datetime,
    antes: tuple[int, int, int, int, int, int, int],
    resultado: ResultadoVarredura,
) -> None:
    """Persiste uma observação do funil por consulta/alvo, sem texto de documentos."""
    fetches, sucessos_fetch, candidatos, duplicados, erros, novos, tier0 = antes
    provider = provedor.nome if alvo.modalidade == "consulta" else None
    tentativas: tuple[tuple[str, str, bool], ...] = ()
    if isinstance(provedor, ProvedorEmCascata):
        provider = provedor.ultimo_provedor_respondente
        tentativas = tuple(
            (tentativa.provedor, tentativa.status, tentativa.suspenso_apos)
            for tentativa in provedor.ultimas_tentativas
        )
    total_urls = max(0, resultado.candidatos - candidatos)
    duplicadas = max(0, resultado.duplicados - duplicados)
    erros_novos = max(0, resultado.erros - erros)
    _, pais = para_busca_simples(alvo.chave) if alvo.modalidade == "consulta" else ("", None)
    status = "ok"
    erro_tipo = None
    if resultado.status_busca_atual == "429":
        status = "limite_taxa"
        erro_tipo = "limite_taxa"
    elif resultado.status_busca_atual == "erro":
        status = "erro_provedor"
        erro_tipo = "provedor"
    elif erros_novos:
        status = "erro_fetch"
        erro_tipo = "fetch"
    diagnostico_id = repo.registrar_diagnostico_varredura(
        conn,
        varredura_id=varredura_id,
        alvo_id=alvo.id,
        provedor=provider,
        modalidade=alvo.modalidade,
        idioma=alvo.idioma,
        pais=pais,
        consulta_normalizada=alvo.chave if alvo.modalidade == "consulta" else None,
        iniciado_em=iniciado.isoformat(),
        concluido_em=concluido.isoformat(),
        status=status,
        latencia_ms=int((concluido - iniciado).total_seconds() * 1000),
        resultados_retornados=total_urls,
        urls_unicas=max(0, total_urls - duplicadas),
        urls_duplicadas=duplicadas,
        tentativas_fetch=max(0, resultado.fetches - fetches),
        fetches_sucesso=max(0, resultado.fetches_sucesso - sucessos_fetch),
        documentos_extraidos=max(0, resultado.novos - novos),
        aprovados_tier0=max(0, resultado.passaram_tier0d - tier0),
        erro_tipo=erro_tipo,
        provedor_suspenso=any(suspenso for _, _, suspenso in tentativas),
    )
    if tentativas:
        repo.registrar_tentativas_provedor(conn, diagnostico_id, tentativas)


def _processar_alvo(
    conn: sqlite3.Connection,
    alvo: Alvo,
    fetcher: Fetcher,
    provedor: ProvedorBusca,
    tier0d: CompiledGazetteer,
    raw_base: Path,
    varredura_id: int,
    r: ResultadoVarredura,
    *,
    orcamento_fetches: int,
    cota_fetches: int,
) -> int:
    if alvo.modalidade == "consulta":
        encontrados = _candidatos_de_consulta(
            conn, alvo, provedor, r, varredura_id=varredura_id
        )
    else:
        encontrados = _candidatos_de_url(
            conn, alvo, fetcher, r, varredura_id=varredura_id
        )

    provedor_respondente = (
        provedor.ultimo_provedor_respondente
        if isinstance(provedor, ProvedorEmCascata)
        else (provedor.nome if alvo.modalidade == "consulta" else None)
    )
    persistidos: list[candidates.Candidato] = []
    for posicao, artigo in enumerate(encontrados, start=1):
        candidato = candidates.registrar(
            conn,
            url=artigo.url,
            varredura_id=varredura_id,
            alvo_id=alvo.id,
            provedor=provedor_respondente,
            consulta_normalizada=alvo.chave if alvo.modalidade == "consulta" else None,
            idioma=artigo.idioma or alvo.idioma,
            regiao=alvo.regiao,
            modalidade=alvo.modalidade,
            prioridade=alvo.prioridade,
            posicao=posicao,
            titulo=artigo.titulo,
            snippet=None,
            agora=datetime.now(UTC).isoformat(),
        )
        if candidato is not None:
            persistidos.append(candidato)

    sucessos = 0
    fetches_inicio = r.fetches
    for candidato in persistidos:
        if r.fetches >= orcamento_fetches:
            break
        if r.fetches - fetches_inicio >= cota_fetches:
            break
        if _processar_candidato(
            conn, candidato, fetcher, tier0d, raw_base, varredura_id, r
        ):
            sucessos += 1
    return sucessos


def _candidatos_de_consulta(
    conn: sqlite3.Connection,
    alvo: Alvo,
    provedor: ProvedorBusca,
    r: ResultadoVarredura,
    *,
    varredura_id: int,
) -> list[ArtigoBusca]:
    # `idioma=None`: para alvo de consulta o `sourcelang:` já vem embutido em
    # `alvo.chave` (ver cli.py). Passá-lo aqui de novo duplicaria o filtro na query.
    # `alvo.idioma` continua gravado na fronteira como metadado de relatório.
    if not budget.reservar(conn, varredura_id, "fetches", 1):
        return []
    busca = provedor.buscar(
        alvo.chave, idioma=None, maxrecords=MAX_CANDIDATOS_POR_CONSULTA, timespan="7d"
    )
    r.status_busca_atual = busca.status
    n_tentativas = (
        len(provedor.ultimas_tentativas) if isinstance(provedor, ProvedorEmCascata) else 1
    )
    r.fetches += n_tentativas
    # Cascata pode gastar mais de uma tentativa. A tolerância é zero; tentativas além
    # da primeira precisam de reserva própria e param de ser contabilizadas se o saldo
    # acabou. Como o provedor é serial, o teto operacional continua em `r.fetches`.
    if n_tentativas > 1:
        for _ in range(n_tentativas - 1):
            if budget.reservar(conn, varredura_id, "fetches", 1):
                pass
    reservado = budget.saldo(conn, varredura_id, "fetches").reservado
    consumido = budget.saldo(conn, varredura_id, "fetches").consumido
    budget.consumir(conn, varredura_id, "fetches", min(float(n_tentativas), reservado - consumido))
    if busca.status == "429":
        # NUNCA retry imediato (PRECOLETA.md §11) — marca backoff e penaliza o braço;
        # a varredura segue para outro alvo no loop de `executar()`.
        aplicar_backoff_em_alvo(conn, alvo)
        return []
    if busca.status != "ok":
        r.erros += 1
        return []
    r.fetches_sucesso += 1
    r.candidatos += len(busca.artigos)
    return list(busca.artigos[:MAX_CANDIDATOS_POR_CONSULTA])


def _candidatos_de_url(
    conn: sqlite3.Connection,
    alvo: Alvo,
    fetcher: Fetcher,
    r: ResultadoVarredura,
    *,
    varredura_id: int,
) -> list[ArtigoBusca]:
    # vertical/lateral/link_a_explorar: `alvo.chave` já é a URL concreta a buscar —
    # resolvida para URL antes de entrar na fronteira (frontier.registrar_alvo).
    if not budget.reservar(conn, varredura_id, "fetches", 1):
        return []
    resultado_fetch = fetcher.fetch(alvo.chave, etag=alvo.etag, last_modified=alvo.last_modified)
    r.fetches += 1
    budget.consumir(conn, varredura_id, "fetches", 1)
    if resultado_fetch.status != "ok" or resultado_fetch.body is None:
        r.erros += 1
        return []
    r.fetches_sucesso += 1
    r.candidatos += 1

    try:
        doc = lxml_html.fromstring(resultado_fetch.body)
    except Exception:  # noqa: BLE001 — HTML malformado: trata a própria URL como item
        return [ArtigoBusca(alvo.chave, None, alvo.idioma, None, None)]

    if not parece_listagem(doc):
        return [ArtigoBusca(alvo.chave, None, alvo.idioma, None, None)]

    vistos: set[str] = set()
    links: list[str] = []
    for href in doc.xpath("//a/@href"):
        href_str = str(href).strip()
        if not href_str or href_str.startswith(("#", "javascript:", "mailto:")):
            continue
        absoluto = urljoin(alvo.chave, href_str)
        if absoluto not in vistos:
            vistos.add(absoluto)
            links.append(absoluto)
    return [ArtigoBusca(url, None, alvo.idioma, None, None) for url in links]


def _processar_candidato(
    conn: sqlite3.Connection,
    candidato: candidates.Candidato,
    fetcher: Fetcher,
    tier0d: CompiledGazetteer,
    raw_base: Path,
    varredura_id: int,
    r: ResultadoVarredura,
) -> bool:
    agora_iso = datetime.now(UTC).isoformat()
    reivindicado = candidates.reivindicar(
        conn,
        candidato.id,
        worker=f"sweep:{varredura_id}",
        agora=agora_iso,
    )
    if reivindicado is None:
        return False
    if not budget.reservar(conn, varredura_id, "fetches", 1):
        conn.execute(
            """UPDATE candidato_descoberta SET reivindicado_por = NULL,
               reivindicado_ate = NULL WHERE id = ?""",
            (candidato.id,),
        )
        return False
    tentativa_id = candidates.iniciar_tentativa_fetch(
        conn, candidato.id, varredura_id=varredura_id, agora=agora_iso
    )
    url = reivindicado.url_original
    dominio = dominio_de(url)
    if not dominio:
        budget.liberar(conn, varredura_id, "fetches", 1)
        return False
    url_norm = canonicalizar(url)
    fonte_id = repo.upsert_fonte_descoberta(conn, dominio=dominio)

    if repo.documento_existe(conn, fonte_id=fonte_id, url_normalizada=url_norm):
        r.duplicados += 1
        row = conn.execute(
            "SELECT id FROM documento WHERE fonte_id = ? AND url_normalizada = ?",
            (fonte_id, url_norm),
        ).fetchone()
        conn.execute(
            """UPDATE candidato_descoberta SET estado = 'duplicado_vinculado',
               documento_id = ?, reivindicado_por = NULL, reivindicado_ate = NULL,
               atualizado_em = ? WHERE id = ?""",
            (row["id"] if row else None, agora_iso, candidato.id),
        )
        candidates.concluir_tentativa(
            conn, tentativa_id, status="cancelada", agora=agora_iso, motivo="url_duplicada"
        )
        budget.liberar(conn, varredura_id, "fetches", 1)
        return False

    iniciado = datetime.now(UTC)
    resultado_fetch = fetcher.fetch(url)
    r.fetches += 1
    budget.consumir(conn, varredura_id, "fetches", 1)
    concluido = datetime.now(UTC)
    if resultado_fetch.status != "ok" or resultado_fetch.body is None:
        r.erros += 1
        estado = candidates.agendar_retry_ou_rejeitar(
            conn,
            candidato.id,
            agora=concluido.isoformat(),
            motivo=f"fetch:{resultado_fetch.status}",
        )
        if estado == "retry_agendado":
            r.retries_agendados += 1
        candidates.concluir_tentativa(
            conn,
            tentativa_id,
            status="erro_recuperavel" if estado == "retry_agendado" else "erro_final",
            agora=concluido.isoformat(),
            motivo=f"fetch:{resultado_fetch.status}",
            duracao_ms=int((concluido - iniciado).total_seconds() * 1000),
        )
        return False
    r.fetches_sucesso += 1

    corpo = resultado_fetch.body
    hash_ = content_hash(corpo)
    if repo.documento_existe(conn, fonte_id=fonte_id, content_hash=hash_):
        r.duplicados += 1
        row = conn.execute(
            "SELECT id FROM documento WHERE fonte_id = ? AND content_hash = ?",
            (fonte_id, hash_),
        ).fetchone()
        conn.execute(
            """UPDATE candidato_descoberta SET estado = 'duplicado_vinculado',
               documento_id = ?, insumo_hash = ?, reivindicado_por = NULL,
               reivindicado_ate = NULL, atualizado_em = ? WHERE id = ?""",
            (row["id"] if row else None, hash_, concluido.isoformat(), candidato.id),
        )
        candidates.concluir_tentativa(
            conn, tentativa_id, status="cancelada", agora=concluido.isoformat(),
            motivo="conteudo_duplicado",
        )
        return False

    extraido = extrair(corpo, url, e_listagem=False)
    passa = tier0d.passa(extraido.texto, extraido.titulo)
    if not passa.passou:
        candidates.registrar_rejeicao(
            conn,
            candidato.id,
            estado="rejeitado_tier0",
            motivo="tier0_sem_termo",
            titulo=extraido.titulo,
            texto=extraido.texto,
            insumo_hash=hash_,
            agora=concluido.isoformat(),
        )
        candidates.concluir_tentativa(
            conn, tentativa_id, status="rejeitado", agora=concluido.isoformat(),
            motivo="tier0_sem_termo",
        )
        return False

    r.passaram_tier0d += 1
    idioma = detectar(extraido.texto or extraido.titulo or "").idioma or "und"
    repo.atualizar_idioma_fonte_descoberta(conn, fonte_id, idioma)

    agora = datetime.now(UTC)
    caminho_bruto = arquivar(raw_base, dominio, hash_, agora, corpo)
    documento_id = repo.inserir_documento(
        conn,
        fonte_id=fonte_id,
        url_canonica=url,
        content_hash=hash_,
        titulo=extraido.titulo,
        texto=extraido.texto,
        data_pub=extraido.data_pub,
        idioma=idioma,
        coletado_em=agora.isoformat(),
        url_normalizada=url_norm,
        dominio=dominio,
        varredura_id=varredura_id,
        via_extracao=extraido.via if extraido.via != "nenhum" else None,
        html_bruto_path=str(caminho_bruto),
    )
    candidates.registrar_extracao(
        conn, candidato.id, documento_id=documento_id, idioma=idioma, agora=agora.isoformat()
    )
    candidates.concluir_tentativa(
        conn, tentativa_id, status="ok", agora=agora.isoformat(),
        duracao_ms=int((concluido - iniciado).total_seconds() * 1000),
    )
    r.novos += 1

    # Documento pagou: é aqui, e SÓ aqui, que a fronteira cresce. Rodar isto sobre
    # candidato reprovado transformaria o Tier 0-D num filtro que não filtra nada.
    _semear_fronteira(conn, url, dominio, corpo, r)
    return True


def _semear_fronteira(
    conn: sqlite3.Connection,
    url: str,
    dominio: str,
    corpo: bytes,
    r: ResultadoVarredura,
) -> None:
    """Cresce a fronteira a partir de um documento que passou o Tier 0-D.

    Item 3.1 do MELHORIAS_DESCOBERTA.md, e o defeito que ele corrige era grave:
    `discover/lateral.py` e `discover/vertical.py` existiam, tinham teste, e **nenhum dos
    dois era chamado em produção**. `registrar_alvo` só era chamado de `cli.py`, com as
    consultas geradas e as URLs de `sources.yaml` — a fronteira tinha 38 alvos fixos e
    nunca mudava. "Descoberta global" era, em execução, uma consulta recorrente a uma
    lista estática.

    Duas modalidades, com disciplinas diferentes:

    - **vertical** — infere o PADRÃO de caminho de arquivo do domínio que rendeu
      (`/noticias/2026/08/materia` -> `/noticias/{yyyy}/{mm}/`) e registra o arquivo do
      mês corrente. É fundo no que já funciona.
    - **lateral** — UM salto para domínio NOVO, nunca dois. Deduplicado por domínio, com
      teto por documento e por varredura, e sem rede social nem infraestrutura.

    Os tetos não são decoração: sem eles, 2.000 candidatos x 20 links de saída seriam
    40.000 alvos numa varredura, e a fronteira viraria fila que nunca é consumida.
    """
    agora = datetime.now(UTC)
    _semear_vertical(conn, url, dominio, agora, r)
    _semear_lateral(conn, url, corpo, agora, r)


def _semear_vertical(
    conn: sqlite3.Connection, url: str, dominio: str, agora: datetime, r: ResultadoVarredura
) -> None:
    padrao = inferir_padrao_caminho(url)
    if not padrao:
        return
    alvo = montar_url_arquivo(dominio, padrao, ano=agora.year, mes=agora.month)
    antes_de_registrar = frontier.contar_ativos(conn)
    frontier.registrar_alvo(
        # `tipo` vem do CHECK de `alvo_fronteira` no 003_descoberta.sql — o schema já
        # previa este vocabulário desde o M2.6, esperando exatamente por isto.
        conn, tipo="padrao_caminho", chave=alvo, modalidade="vertical",
        dominio=dominio, criado_em=agora.isoformat(),
    )
    # `registrar_alvo` é idempotente por chave: contar antes/depois é o jeito honesto de
    # saber se algo NOVO entrou, sem o módulo da fronteira ter que devolver isso.
    if frontier.contar_ativos(conn) > antes_de_registrar:
        r.alvos_verticais_novos += 1


def _semear_lateral(
    conn: sqlite3.Connection, url: str, corpo: bytes, agora: datetime, r: ResultadoVarredura
) -> None:
    if r.alvos_laterais_novos >= MAX_LATERAIS_POR_VARREDURA:
        return
    conhecidos = frontier.dominios_na_fronteira(conn)
    vistos_agora: set[str] = set()

    for link in extrair_links_saida(corpo, url):
        if len(vistos_agora) >= MAX_LATERAIS_POR_DOCUMENTO:
            break
        if r.alvos_laterais_novos >= MAX_LATERAIS_POR_VARREDURA:
            break
        novo_dominio = dominio_de(link)
        if (
            not novo_dominio
            or novo_dominio in conhecidos
            or novo_dominio in vistos_agora
            or not vale_como_alvo(novo_dominio)
            or not vale_como_link(link)
        ):
            continue
        vistos_agora.add(novo_dominio)
        frontier.registrar_alvo(
            conn, tipo="link_a_explorar", chave=link, modalidade="lateral",
            dominio=novo_dominio, criado_em=agora.isoformat(),
        )
        r.alvos_laterais_novos += 1


def aplicar_backoff_em_alvo(conn: sqlite3.Connection, alvo: Alvo) -> None:
    """Exposto separado de `_candidatos_de` porque backoff em 429 tem que ser visível e
    testável isoladamente (IMPLEMENTACAO_DESCOBERTA.md §9: "429 -> backoff + penaliza
    braço, SEM retry" é o caso de teste mais importante do módulo GDELT)."""
    ate = datetime.now(UTC).timestamp() + _BACKOFF_429_MINUTOS * 60
    ate_iso = datetime.fromtimestamp(ate, tz=UTC).isoformat()
    aplicar_backoff(conn, alvo.id, ate_iso=ate_iso)
