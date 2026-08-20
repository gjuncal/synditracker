"""Orquestrador da varredura semanal. IMPLEMENTACAO_DESCOBERTA.md §5.5, PRECOLETA.md §2/§8.

Mesmo padrão do resto do pipeline: `ingest` popula `documento`; `process --stage X`
classifica depois. `sweep` só popula `documento` (com `varredura_id`, já filtrado pelo
Tier 0-D de descoberta) e atualiza a fronteira — a decisão fila humana vs. reservatório é
do Sorter (M2.7, um `process --stage sort` futuro), que ainda não existe neste módulo.

Escopo desta versão (M2.6): sem LLM (o `orcamento_llm` é recebido e gravado, mas fica em
0 de uso até M2.7), sem bandit de verdade (frequência simples — ver discover/frontier.py),
sem indução de wrapper (M2.8, gateada). Documentos que reprovam o Tier 0-D **não são
persistidos** — custo zero é o ponto do Tier 0-D, guardar o que ele reprova anularia isso.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin

from lxml import html as lxml_html

from synditracker.db import repo
from synditracker.discover.frontier import Alvo, aplicar_backoff, registrar_resultado, selecionar
from synditracker.discover.gdelt import GdeltDoc, ProvedorBusca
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
    k_alvos: int = 50,
    dry_run: bool = False,
) -> ResultadoVarredura:
    agora = datetime.now(UTC)
    tier0d = CompiledGazetteer(gazetteer_descoberta, modo="descoberta")
    provedor: ProvedorBusca = provedor_busca or GdeltDoc()

    varredura_id = repo.iniciar_varredura(
        conn,
        run_id=run_id,
        iniciada_em=agora.isoformat(),
        orcamento_fetches=orcamento_fetches,
        orcamento_llm=orcamento_llm,
        orcamento_revisao=orcamento_revisao,
    )
    resultado = ResultadoVarredura(varredura_id=varredura_id)

    try:
        alvos = selecionar(conn, k=k_alvos, agora_iso=agora.isoformat())
        resultado.alvos_processados = len(alvos)

        if not dry_run:
            for alvo in alvos:
                if resultado.fetches >= orcamento_fetches:
                    break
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
                )
                registrar_resultado(
                    conn, alvo.id, sucessos=sucessos, agora_iso=datetime.now(UTC).isoformat()
                )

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
    except Exception:
        repo.finalizar_varredura(
            conn, varredura_id, status="erro", concluida_em=datetime.now(UTC).isoformat()
        )
        raise
    finally:
        if provedor_busca is None and isinstance(provedor, GdeltDoc):
            provedor.close()

    return resultado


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
) -> int:
    if alvo.modalidade == "consulta":
        candidatos = _candidatos_de_consulta(conn, alvo, provedor, r)
    else:
        candidatos = _candidatos_de_url(alvo, fetcher, r)

    sucessos = 0
    for url in candidatos:
        if r.fetches >= orcamento_fetches:
            break
        if _processar_candidato(conn, url, fetcher, tier0d, raw_base, varredura_id, r):
            sucessos += 1
    return sucessos


def _candidatos_de_consulta(
    conn: sqlite3.Connection, alvo: Alvo, provedor: ProvedorBusca, r: ResultadoVarredura
) -> list[str]:
    busca = provedor.buscar(alvo.chave, idioma=alvo.idioma, maxrecords=75, timespan="7d")
    r.fetches += 1
    if busca.status == "429":
        # NUNCA retry imediato (PRECOLETA.md §11) — marca backoff e penaliza o braço;
        # a varredura segue para outro alvo no loop de `executar()`.
        aplicar_backoff_em_alvo(conn, alvo)
        return []
    if busca.status != "ok":
        r.erros += 1
        return []
    r.candidatos += len(busca.artigos)
    return [a.url for a in busca.artigos]


def _candidatos_de_url(alvo: Alvo, fetcher: Fetcher, r: ResultadoVarredura) -> list[str]:
    # vertical/lateral/link_a_explorar: `alvo.chave` já é a URL concreta a buscar —
    # resolvida para URL antes de entrar na fronteira (frontier.registrar_alvo).
    resultado_fetch = fetcher.fetch(alvo.chave, etag=alvo.etag, last_modified=alvo.last_modified)
    r.fetches += 1
    if resultado_fetch.status != "ok" or resultado_fetch.body is None:
        r.erros += 1
        return []
    r.candidatos += 1

    try:
        doc = lxml_html.fromstring(resultado_fetch.body)
    except Exception:  # noqa: BLE001 — HTML malformado: trata a própria URL como item
        return [alvo.chave]

    if not parece_listagem(doc):
        return [alvo.chave]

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
    return links


def _processar_candidato(
    conn: sqlite3.Connection,
    url: str,
    fetcher: Fetcher,
    tier0d: CompiledGazetteer,
    raw_base: Path,
    varredura_id: int,
    r: ResultadoVarredura,
) -> bool:
    dominio = dominio_de(url)
    if not dominio:
        return False
    url_norm = canonicalizar(url)
    fonte_id = repo.upsert_fonte_descoberta(conn, dominio=dominio)

    if repo.documento_existe(conn, fonte_id=fonte_id, url_normalizada=url_norm):
        r.duplicados += 1
        return False

    resultado_fetch = fetcher.fetch(url)
    r.fetches += 1
    if resultado_fetch.status != "ok" or resultado_fetch.body is None:
        r.erros += 1
        return False

    corpo = resultado_fetch.body
    hash_ = content_hash(corpo)
    if repo.documento_existe(conn, fonte_id=fonte_id, content_hash=hash_):
        r.duplicados += 1
        return False

    extraido = extrair(corpo, url, e_listagem=False)
    passa = tier0d.passa(extraido.texto, extraido.titulo)
    if not passa.passou:
        return False  # Tier 0-D reprovou — custo zero, não persiste (não é "erro")

    r.passaram_tier0d += 1
    idioma = detectar(extraido.texto or extraido.titulo or "").idioma or "und"
    repo.atualizar_idioma_fonte_descoberta(conn, fonte_id, idioma)

    agora = datetime.now(UTC)
    caminho_bruto = arquivar(raw_base, dominio, hash_, agora, corpo)
    repo.inserir_documento(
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
    r.novos += 1
    return True


def aplicar_backoff_em_alvo(conn: sqlite3.Connection, alvo: Alvo) -> None:
    """Exposto separado de `_candidatos_de` porque backoff em 429 tem que ser visível e
    testável isoladamente (IMPLEMENTACAO_DESCOBERTA.md §9: "429 -> backoff + penaliza
    braço, SEM retry" é o caso de teste mais importante do módulo GDELT)."""
    ate = datetime.now(UTC).timestamp() + _BACKOFF_429_MINUTOS * 60
    ate_iso = datetime.fromtimestamp(ate, tz=UTC).isoformat()
    aplicar_backoff(conn, alvo.id, ate_iso=ate_iso)
