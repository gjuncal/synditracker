"""Funções de acesso ao banco. Sem ORM — o schema é o contrato, não uma classe Python."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

import numpy as np

from synditracker.sample.qa import ItemSorteado

_DOMAIN_TABLES = (
    "fonte",
    "documento",
    "organizacao",
    "empresa",
    "evento",
    "campanha",
    "codificacao",
    "run",
    "llm_call",
)


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    """Usado por `synditracker doctor` para reportar o estado do banco."""
    counts: dict[str, int] = {}
    for table in _DOMAIN_TABLES:
        row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()  # noqa: S608
        counts[table] = row["n"]
    return counts


def upsert_fonte(
    conn: sqlite3.Connection,
    *,
    slug: str,
    url: str,
    publisher: str,
    idioma: str,
    tier: int,
    nivel: str | None,
    pais: str | None,
    cadencia_h: int,
    ativa: bool = True,
    plano: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO fonte (slug, url, publisher, idioma, tier, nivel, pais, cadencia_h, ativa,
                            plano, estado_descoberta)
        VALUES (:slug, :url, :publisher, :idioma, :tier, :nivel, :pais, :cadencia_h, :ativa,
                COALESCE(:plano, '{}'), :estado_descoberta)
        ON CONFLICT(slug) DO UPDATE SET
          url = excluded.url,
          publisher = excluded.publisher,
          idioma = excluded.idioma,
          tier = excluded.tier,
          nivel = excluded.nivel,
          pais = excluded.pais,
          cadencia_h = excluded.cadencia_h,
          ativa = excluded.ativa,
          estado_descoberta = CASE
            WHEN fonte.estado_descoberta IN ('candidata','em_teste','aprovada')
              THEN excluded.estado_descoberta
            ELSE fonte.estado_descoberta END,
          plano = excluded.plano
        """,
        {
            "slug": slug,
            "url": url,
            "publisher": publisher,
            "idioma": idioma,
            "tier": tier,
            "nivel": nivel,
            "pais": pais,
            "cadencia_h": cadencia_h,
            "ativa": int(ativa),
            "plano": plano,
            "estado_descoberta": "ativa" if ativa else "candidata",
        },
    )


@dataclass(frozen=True)
class FonteDB:
    id: int
    slug: str
    url: str
    publisher: str
    idioma: str
    tier: int
    etag: str | None
    last_modified: str | None
    plano: str = "{}"
    cadencia_h: int = 24
    ultimo_fetch: str | None = None


def fontes_ativas_por_tier(
    conn: sqlite3.Connection, tier: int, *, vencidas_em: str | None = None
) -> list[FonteDB]:
    """`vencidas_em` (ISO-8601 UTC) liga o respeito à `cadencia_h`: só volta fonte cujo
    `ultimo_fetch` já ficou mais velho que a própria cadência, ou que nunca foi buscada.

    Ficou desligado por default de propósito. Quem digita `ingest` no terminal, ou
    clica "Buscar novidades", está pedindo AGORA — sobrepor isso com a cadência seria
    o botão mentir. A cadência é a política da coleta desassistida (jobs/agendador.py),
    onde ninguém está pedindo nada e a única defesa contra bater de hora em hora num
    feed que publica uma vez por dia é esta.

    A comparação é em `julianday`, não em string: `ultimo_fetch` é gravado por
    `datetime.now(UTC).isoformat()`, que traz microssegundos e sufixo de fuso, e um
    `<=` textual contra um limite formatado erraria por causa da largura diferente do
    campo. `julianday` normaliza os dois lados (verificado: parseia tanto
    `...T07:37:31.700355+00:00` quanto `...T10:00:00`) e devolve NULL no que não
    parseia — daí o `IS NULL` explícito, senão uma data corrompida excluiria a fonte
    da coleta para sempre, em silêncio.
    """
    sql = (
        "SELECT id, slug, url, publisher, idioma, tier, etag, last_modified, plano, "
        "cadencia_h, ultimo_fetch FROM fonte WHERE tier = ? AND ativa = 1"
    )
    params: list[object] = [tier]
    if vencidas_em is not None:
        sql += (
            " AND (ultimo_fetch IS NULL OR julianday(ultimo_fetch) IS NULL"
            " OR julianday(?) - julianday(ultimo_fetch) >= cadencia_h / 24.0)"
        )
        params.append(vencidas_em)
    rows = conn.execute(sql + " ORDER BY slug", params).fetchall()
    return [
        FonteDB(
            id=row["id"],
            slug=row["slug"],
            url=row["url"],
            publisher=row["publisher"],
            idioma=row["idioma"],
            tier=row["tier"],
            etag=row["etag"],
            last_modified=row["last_modified"],
            plano=row["plano"],
            cadencia_h=row["cadencia_h"],
            ultimo_fetch=row["ultimo_fetch"],
        )
        for row in rows
    ]


def atualizar_cache_fonte(
    conn: sqlite3.Connection,
    fonte_id: int,
    *,
    etag: str | None,
    last_modified: str | None,
    ultimo_fetch: str,
) -> None:
    conn.execute(
        "UPDATE fonte SET etag = ?, last_modified = ?, ultimo_fetch = ? WHERE id = ?",
        (etag, last_modified, ultimo_fetch, fonte_id),
    )


def documento_existe(
    conn: sqlite3.Connection,
    *,
    fonte_id: int,
    url_canonica: str | None = None,
    content_hash: str | None = None,
    url_normalizada: str | None = None,
) -> bool:
    """Dedup: por URL (barato, evita refetch), por hash de conteúdo (exata, definitiva),
    ou por URL normalizada (Tier 2 — pega variantes `?utm_source=`/`/amp/`/barra final
    que `url_canonica` sozinha não resolve; ver ingest/urlnorm.py)."""
    if url_canonica is not None:
        row = conn.execute(
            "SELECT 1 FROM documento WHERE fonte_id = ? AND url_canonica = ? LIMIT 1",
            (fonte_id, url_canonica),
        ).fetchone()
        if row is not None:
            return True
    if content_hash is not None:
        row = conn.execute(
            "SELECT 1 FROM documento WHERE fonte_id = ? AND content_hash = ? LIMIT 1",
            (fonte_id, content_hash),
        ).fetchone()
        if row is not None:
            return True
    if url_normalizada is not None:
        row = conn.execute(
            "SELECT 1 FROM documento WHERE fonte_id = ? AND url_normalizada = ? LIMIT 1",
            (fonte_id, url_normalizada),
        ).fetchone()
        if row is not None:
            return True
    return False


def inserir_documento(
    conn: sqlite3.Connection,
    *,
    fonte_id: int,
    url_canonica: str,
    content_hash: str,
    titulo: str | None,
    texto: str | None,
    data_pub: str | None,
    idioma: str,
    coletado_em: str,
    url_normalizada: str | None = None,
    dominio: str | None = None,
    varredura_id: int | None = None,
    via_extracao: str | None = None,
    html_bruto_path: str | None = None,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO documento
          (fonte_id, url_canonica, content_hash, titulo, texto, data_pub, idioma, coletado_em,
           url_normalizada, dominio, varredura_id, via_extracao, html_bruto_path)
        VALUES (:fonte_id, :url_canonica, :content_hash, :titulo, :texto, :data_pub, :idioma,
                :coletado_em, :url_normalizada, :dominio, :varredura_id, :via_extracao,
                :html_bruto_path)
        """,
        {
            "fonte_id": fonte_id,
            "url_canonica": url_canonica,
            "content_hash": content_hash,
            "titulo": titulo,
            "texto": texto,
            "data_pub": data_pub,
            "idioma": idioma,
            "coletado_em": coletado_em,
            "url_normalizada": url_normalizada,
            "dominio": dominio,
            "varredura_id": varredura_id,
            "via_extracao": via_extracao,
            "html_bruto_path": html_bruto_path,
        },
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


@dataclass(frozen=True)
class DocumentoBrutoDB:
    id: int
    fonte_slug: str
    url_canonica: str
    html_bruto_path: str


def documentos_com_bruto(
    conn: sqlite3.Connection, *, fonte_slug: str | None = None, dominio: str | None = None
) -> list[DocumentoBrutoDB]:
    """Base do `reextract` (IMPLEMENTACAO_DESCOBERTA.md §11): reprocessar a escada de
    extração sem rede, a partir do HTML arquivado por `ingest/store_raw.py`."""
    sql = (
        "SELECT d.id, f.slug AS fonte_slug, d.url_canonica, d.html_bruto_path "
        "FROM documento d JOIN fonte f ON f.id = d.fonte_id "
        "WHERE d.html_bruto_path IS NOT NULL"
    )
    params: list[object] = []
    if fonte_slug is not None:
        sql += " AND f.slug = ?"
        params.append(fonte_slug)
    if dominio is not None:
        sql += " AND d.dominio = ?"
        params.append(dominio)
    rows = conn.execute(sql, params).fetchall()
    return [
        DocumentoBrutoDB(
            id=row["id"],
            fonte_slug=row["fonte_slug"],
            url_canonica=row["url_canonica"],
            html_bruto_path=row["html_bruto_path"],
        )
        for row in rows
    ]


def atualizar_extracao_documento(
    conn: sqlite3.Connection,
    documento_id: int,
    *,
    titulo: str | None,
    texto: str | None,
    data_pub: str | None,
    via_extracao: str | None,
) -> None:
    conn.execute(
        "UPDATE documento SET titulo = ?, texto = ?, data_pub = ?, via_extracao = ? WHERE id = ?",
        (titulo, texto, data_pub, via_extracao, documento_id),
    )


def upsert_fonte_descoberta(conn: sqlite3.Connection, *, dominio: str) -> int:
    """Fonte "virtual" auto-criada para um domínio achado pela varredura — nunca
    ratificada manualmente, por isso `ativa=False` (não entra em `ingest --tier N`
    normal). `tier=4`: DESIGN.md §3 já cataloga GDELT como Tier 4 "APIs/bases
    estruturadas"; estender o bucket para descoberta em geral é a aproximação mais
    honesta disponível, não uma classificação precisa de cada domínio."""
    slug = f"descoberta:{dominio}"
    conn.execute(
        """
        INSERT INTO fonte
          (slug, url, publisher, idioma, tier, cadencia_h, ativa, estado_descoberta,
           descoberta_via)
        VALUES (:slug, :url, :publisher, 'und', 4, 168, 0, 'candidata', 'sweep')
        ON CONFLICT(slug) DO NOTHING
        """,
        {"slug": slug, "url": f"https://{dominio}/", "publisher": dominio},
    )
    row = conn.execute("SELECT id FROM fonte WHERE slug = ?", (slug,)).fetchone()
    assert row is not None
    return int(row["id"])


def atualizar_idioma_fonte_descoberta(conn: sqlite3.Connection, fonte_id: int, idioma: str) -> None:
    """Só refina o `idioma='und'` inicial — nunca sobrescreve um idioma já detectado,
    porque uma varredura incremental não deve fazer a fonte "esquecer" idioma."""
    conn.execute(
        "UPDATE fonte SET idioma = ? WHERE id = ? AND idioma = 'und'", (idioma, fonte_id)
    )


def iniciar_varredura(
    conn: sqlite3.Connection,
    *,
    run_id: int | None,
    iniciada_em: str,
    orcamento_fetches: int,
    orcamento_llm: int,
    orcamento_revisao: int,
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO varredura
          (run_id, iniciada_em, heartbeat_em, ultimo_estagio, orcamento_fetches,
           orcamento_llm, orcamento_revisao)
        VALUES (?, ?, ?, 'iniciada', ?, ?, ?)
        """,
        (run_id, iniciada_em, iniciada_em, orcamento_fetches, orcamento_llm, orcamento_revisao),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def atualizar_metricas_varredura(
    conn: sqlite3.Connection,
    varredura_id: int,
    *,
    fetches: int,
    chamadas_llm: int,
    tokens_economizados: int = 0,
    novos_para_revisao: int = 0,
) -> None:
    conn.execute(
        """
        UPDATE varredura
        SET fetches = ?, chamadas_llm = ?, tokens_economizados = ?, novos_para_revisao = ?
        WHERE id = ?
        """,
        (fetches, chamadas_llm, tokens_economizados, novos_para_revisao, varredura_id),
    )


def finalizar_varredura(
    conn: sqlite3.Connection, varredura_id: int, *, status: str, concluida_em: str
) -> None:
    conn.execute(
        """UPDATE varredura SET status = ?, estado_execucao = ?, concluida_em = ?,
           heartbeat_em = ? WHERE id = ?""",
        (status, "concluida" if status == "concluida" else "erro", concluida_em,
         concluida_em, varredura_id),
    )


def tocar_varredura(
    conn: sqlite3.Connection, varredura_id: int, *, estagio: str, agora: str
) -> None:
    """Heartbeat explícito: uma execução caída não volta a parecer ativa para sempre."""
    conn.execute(
        """UPDATE varredura SET heartbeat_em = ?, ultimo_estagio = ?
           WHERE id = ? AND estado_execucao <> 'interrompida'""",
        (agora, estagio, varredura_id),
    )


def recuperar_varreduras_orfas(
    conn: sqlite3.Connection, *, agora: str, ttl_segundos: int = 3600
) -> int:
    """Marca trabalho sem heartbeat como interrompido, preservando seu último estágio."""
    cursor = conn.execute(
        """UPDATE varredura
           SET status = 'erro', estado_execucao = 'interrompida', estado_metricas = 'parcial',
               concluida_em = COALESCE(concluida_em, ?)
           WHERE status = 'rodando' AND estado_execucao = 'rodando'
             AND (heartbeat_em IS NULL OR julianday(heartbeat_em) IS NULL
                  OR julianday(?) - julianday(heartbeat_em) > ? / 86400.0)""",
        (agora, agora, ttl_segundos),
    )
    return cursor.rowcount


def registrar_diagnostico_varredura(
    conn: sqlite3.Connection,
    *,
    varredura_id: int,
    alvo_id: int | None,
    provedor: str | None,
    modalidade: str,
    idioma: str | None,
    pais: str | None,
    consulta_normalizada: str | None,
    iniciado_em: str,
    concluido_em: str,
    status: str,
    latencia_ms: int,
    resultados_retornados: int,
    urls_unicas: int,
    urls_duplicadas: int,
    tentativas_fetch: int,
    fetches_sucesso: int,
    documentos_extraidos: int,
    aprovados_tier0: int,
    erro_tipo: str | None = None,
    retry: int = 0,
    provedor_suspenso: bool = False,
) -> int:
    cursor = conn.execute(
        """INSERT INTO diagnostico_varredura
           (varredura_id, alvo_id, provedor, modalidade, idioma, pais, consulta_normalizada,
            iniciado_em, concluido_em, status, latencia_ms, resultados_retornados,
            urls_unicas, urls_duplicadas, tentativas_fetch, fetches_sucesso,
            documentos_extraidos, aprovados_tier0, erro_tipo, retry, provedor_suspenso)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (varredura_id, alvo_id, provedor, modalidade, idioma, pais, consulta_normalizada,
         iniciado_em, concluido_em, status, latencia_ms, resultados_retornados,
         urls_unicas, urls_duplicadas, tentativas_fetch, fetches_sucesso,
         documentos_extraidos, aprovados_tier0, erro_tipo, retry, int(provedor_suspenso)),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def registrar_tentativas_provedor(
    conn: sqlite3.Connection,
    diagnostico_id: int,
    tentativas: tuple[tuple[str, str, bool], ...],
) -> None:
    conn.executemany(
        """INSERT INTO diagnostico_tentativa_provedor
           (diagnostico_id, ordem, provedor, status, suspenso_apos)
           VALUES (?, ?, ?, ?, ?)""",
        (
            (diagnostico_id, ordem, provedor, status, int(suspenso))
            for ordem, (provedor, status, suspenso) in enumerate(tentativas, start=1)
        ),
    )


@dataclass(frozen=True)
class MetricasVarredura:
    documentos: int
    classificados: int
    eventos: int
    campanhas: int
    rejeicoes: int
    chamadas_llm: int
    tokens_economizados: int
    tokens_cache_lidos: int
    novos_para_revisao: int
    aguardando_revisao: int
    custo_usd: float
    duracao_ms: int
    estado: str


def finalizar_metricas_varredura(
    conn: sqlite3.Connection, varredura_id: int, *, agora: str
) -> MetricasVarredura:
    """Recalcula métricas a partir do banco; portanto é seguro repetir em retry.

    A coleta só conhece fetches. Chamadas LLM e eventos nascem em estágios posteriores,
    logo estes valores não podem ser "fechados" no fim de `sweep`.
    """
    row = conn.execute(
        """SELECT
             (SELECT COUNT(*) FROM documento WHERE varredura_id = v.id) AS documentos,
             (SELECT COUNT(*) FROM documento WHERE varredura_id = v.id
                AND tier1_relevante IS NOT NULL) AS classificados,
             (SELECT COUNT(*) FROM documento WHERE varredura_id = v.id
                AND tier0_passou = 0) AS rejeicoes,
             (SELECT COUNT(DISTINCT d.evento_id) FROM documento d WHERE d.varredura_id = v.id
                AND d.evento_id IS NOT NULL) AS eventos,
             (SELECT COUNT(*) FROM evento e
                WHERE e.varredura_origem_id = v.id) AS eventos_criados,
             (SELECT COUNT(DISTINCT ce.campanha_id) FROM documento d
                JOIN campanha_evento ce ON ce.evento_id = d.evento_id
                WHERE d.varredura_id = v.id) AS campanhas_relacionadas,
             (SELECT COUNT(*) FROM campanha c
                WHERE c.varredura_origem_id = v.id) AS campanhas_criadas,
             (SELECT COUNT(*) FROM llm_call l JOIN documento d ON d.id = l.documento_id
                WHERE d.varredura_id = v.id) AS chamadas,
             (SELECT COALESCE(SUM(l.tokens_cache_read), 0) FROM llm_call l
                JOIN documento d ON d.id = l.documento_id WHERE d.varredura_id = v.id) AS cache,
             v.tokens_economizados AS economizados,
             (SELECT COALESCE(SUM(l.custo_usd), 0) FROM llm_call l JOIN documento d
                ON d.id = l.documento_id WHERE d.varredura_id = v.id) AS custo,
             (SELECT COUNT(*) FROM evento e WHERE e.varredura_origem_id = v.id
                AND e.status_verificacao = 'proposto') AS revisao,
             (SELECT COUNT(*) FROM documento
                WHERE varredura_id = v.id AND tier1_relevante IS NULL) AS pendentes,
             v.iniciada_em, v.estado_execucao, v.ultimo_estagio,
             v.metricas_finalizadas_em,
             MAX(0, COALESCE(
               CAST((julianday(COALESCE(v.metricas_finalizadas_em, ?))
                     - julianday(v.iniciada_em)) * 86400000 AS INTEGER),
               v.duracao_ms, 0
             )) AS duracao
           FROM varredura v WHERE v.id = ?""",
        (agora, varredura_id),
    ).fetchone()
    if row is None:
        raise ValueError(f"varredura inexistente: {varredura_id}")
    final = int(row["pendentes"] or 0) == 0 and row["estado_execucao"] == "concluida"
    estado = "final" if final else "parcial"
    finalizada_em = (row["metricas_finalizadas_em"] or agora) if final else None
    duracao_ms = int(row["duracao"])
    ultimo_estagio = (
        row["ultimo_estagio"]
        if row["estado_execucao"] == "interrompida"
        else ("finalizado" if final else "aguardando_classificacao")
    )
    revisao_atual = int(row["revisao"])
    revisao_produzida = int(row["eventos_criados"])
    conn.execute(
        """UPDATE varredura SET chamadas_llm = ?, tokens_cache_lidos = ?,
           novos_para_revisao = ?, aguardando_revisao = ?,
           documentos_extraidos = ?, documentos_classificados = ?,
           eventos_criados = ?, campanhas_criadas = ?, campanhas_relacionadas = ?,
           rejeicoes = ?, custo_usd = ?,
           duracao_ms = ?, estado_metricas = ?, metricas_finalizadas_em = ?,
           ultimo_estagio = ?, heartbeat_em = ?
           WHERE id = ?""",
        (row["chamadas"], row["cache"], revisao_produzida, revisao_atual, row["documentos"],
         row["classificados"], row["eventos_criados"], row["campanhas_criadas"],
         row["campanhas_relacionadas"], row["rejeicoes"],
         row["custo"], duracao_ms, estado, finalizada_em, ultimo_estagio, agora, varredura_id),
    )
    return MetricasVarredura(
        documentos=int(row["documentos"]),
        classificados=int(row["classificados"]),
        eventos=int(row["eventos"]),
        campanhas=int(row["campanhas_relacionadas"]),
        rejeicoes=int(row["rejeicoes"]),
        chamadas_llm=int(row["chamadas"]),
        tokens_economizados=int(row["economizados"]),
        tokens_cache_lidos=int(row["cache"]),
        novos_para_revisao=revisao_produzida,
        aguardando_revisao=revisao_atual,
        custo_usd=float(row["custo"]),
        duracao_ms=duracao_ms,
        estado=estado,
    )


def finalizar_metricas_varreduras_pendentes(conn: sqlite3.Connection, *, agora: str) -> None:
    for row in conn.execute("SELECT id FROM varredura WHERE estado_metricas = 'parcial'"):
        finalizar_metricas_varredura(conn, int(row["id"]), agora=agora)


def varreduras_com_metricas_pendentes(conn: sqlite3.Connection) -> list[int]:
    return [
        int(row["id"])
        for row in conn.execute(
            "SELECT id FROM varredura WHERE estado_metricas = 'parcial' ORDER BY id"
        )
    ]


def varreduras_prontas_para_finalizar(conn: sqlite3.Connection) -> list[int]:
    """Parciais cujo processamento acabou; usadas para retry no startup."""
    return [
        int(row["id"])
        for row in conn.execute(
            """SELECT v.id FROM varredura v
               WHERE v.estado_metricas = 'parcial' AND v.estado_execucao = 'concluida'
                 AND NOT EXISTS (
                   SELECT 1 FROM documento d
                   WHERE d.varredura_id = v.id AND d.tier1_relevante IS NULL
                 )
               ORDER BY v.id"""
        )
    ]


@dataclass(frozen=True)
class RendimentoVarredura:
    """Quanto as varreduras ANTERIORES renderam de fato. É o que permite a tela estimar
    custo e adequação do orçamento com número medido em vez de chute."""

    execucoes: int
    alvos: int
    fetches: int
    documentos: int

    @property
    def fetches_por_alvo(self) -> float | None:
        return (self.fetches / self.alvos) if self.alvos else None

    @property
    def documentos_por_alvo(self) -> float | None:
        return (self.documentos / self.alvos) if self.alvos else None


def rendimento_varreduras(
    conn: sqlite3.Connection, *, limite: int = 10
) -> RendimentoVarredura | None:
    """Agrega as métricas das últimas execuções de `sweep`.

    **Execução com `fetches = 0` é ignorada** — é `--dry-run` (que não toca a rede) ou
    uma execução em que todos os provedores estavam suspensos por 429. Incluí-las
    puxaria o rendimento para baixo e a tela subestimaria o custo, que é o erro na
    direção pior: o usuário planeja com um número e leva outro."""
    linhas = conn.execute(
        "SELECT metricas FROM run WHERE comando = 'sweep' AND metricas IS NOT NULL "
        "ORDER BY id DESC LIMIT ?",
        (limite,),
    ).fetchall()
    execucoes = alvos = fetches = documentos = 0
    for linha in linhas:
        try:
            m = json.loads(linha["metricas"])
        except (json.JSONDecodeError, TypeError):
            continue
        if not isinstance(m, dict) or not m.get("fetches"):
            continue
        execucoes += 1
        alvos += int(m.get("alvos_processados", 0) or 0)
        fetches += int(m.get("fetches", 0) or 0)
        documentos += int(m.get("novos", 0) or 0)
    if not execucoes or not alvos:
        return None
    return RendimentoVarredura(
        execucoes=execucoes, alvos=alvos, fetches=fetches, documentos=documentos
    )


def contar_varreduras(conn: sqlite3.Connection) -> int:
    """Quantas varreduras já foram iniciadas — é o número da RODADA para
    `discover/queries.gerar`, que rotaciona `rotacao_paises` por rodada.

    Derivar do histórico em vez de guardar um contador próprio: uma tabela a menos, e
    o número fica coerente com o que aconteceu de fato mesmo se alguém apagar linhas.
    Antes disso, `cli.py` passava `rodada=0` fixo e `paises[0 % 20]` devolvia o Brasil
    para sempre — 19 dos 20 países da rotação nunca eram consultados.
    """
    row = conn.execute("SELECT COUNT(*) AS n FROM varredura").fetchone()
    return int(row["n"])


def iniciar_run(conn: sqlite3.Connection, comando: str, iniciado_em: str) -> int:
    anterior = conn.execute(
        "SELECT id, status, tentativa FROM run WHERE comando = ? ORDER BY id DESC LIMIT 1",
        (comando,),
    ).fetchone()
    e_retry = anterior is not None and anterior["status"] in {"erro", "interrompido"}
    retry_de = int(anterior["id"]) if e_retry else None
    tentativa = int(anterior["tentativa"]) + 1 if e_retry else 1
    cursor = conn.execute(
        """INSERT INTO run
           (comando, iniciado_em, status, heartbeat_em, ultimo_estagio,
            retry_de_run_id, tentativa)
           VALUES (?, ?, 'rodando', ?, 'iniciada', ?, ?)""",
        (comando, iniciado_em, iniciado_em, retry_de, tentativa),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def tocar_run(conn: sqlite3.Connection, run_id: int, *, estagio: str, agora: str) -> None:
    """Atualiza somente uma tentativa viva; nunca ressuscita uma finalizada."""
    conn.execute(
        "UPDATE run SET heartbeat_em = ?, ultimo_estagio = ? "
        "WHERE id = ? AND status = 'rodando'",
        (agora, estagio, run_id),
    )


def recuperar_runs_orfaos(
    conn: sqlite3.Connection, *, agora: str, ttl_segundos: int = 3600
) -> int:
    cursor = conn.execute(
        """UPDATE run
           SET status = 'interrompido', concluido_em = COALESCE(concluido_em, ?)
           WHERE status = 'rodando'
             AND (heartbeat_em IS NULL OR julianday(heartbeat_em) IS NULL
                  OR julianday(?) - julianday(heartbeat_em) > ? / 86400.0)""",
        (agora, agora, ttl_segundos),
    )
    return cursor.rowcount


def finalizar_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    metricas: dict[str, object],
    concluido_em: str,
) -> None:
    conn.execute(
        """UPDATE run SET status = ?, metricas = ?, concluido_em = ?,
           heartbeat_em = ?, ultimo_estagio = 'finalizada' WHERE id = ?""",
        (status, json.dumps(metricas, ensure_ascii=False), concluido_em, concluido_em, run_id),
    )


@dataclass(frozen=True)
class DocumentoDB:
    id: int
    fonte_slug: str
    titulo: str | None
    texto: str | None
    idioma: str
    data_pub: str | None = None
    varredura_id: int | None = None


def _documentos_com_filtro(
    conn: sqlite3.Connection,
    *,
    condicao: str,
    limit: int | None,
    parametros: tuple[object, ...] = (),
) -> list[DocumentoDB]:
    sql = (
        "SELECT d.id, f.slug AS fonte_slug, d.titulo, d.texto, d.idioma, d.data_pub, "
        "d.varredura_id "
        "FROM documento d JOIN fonte f ON f.id = d.fonte_id "
        f"WHERE {condicao} ORDER BY d.id"  # noqa: S608 — condicao é constante interna, não input
    )
    params = parametros
    if limit is not None:
        sql += " LIMIT ?"
        params += (limit,)
    rows = conn.execute(sql, params).fetchall()
    return [
        DocumentoDB(
            id=row["id"],
            fonte_slug=row["fonte_slug"],
            titulo=row["titulo"],
            texto=row["texto"],
            idioma=row["idioma"],
            data_pub=row["data_pub"],
            varredura_id=row["varredura_id"],
        )
        for row in rows
    ]


def documentos_pendentes_tier0(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[DocumentoDB]:
    """Só documento de ROTINA (`varredura_id IS NULL`).

    O Tier 0 usa `gazetteer.yaml`, a peneira restrita à vertical Amazon. Documento
    vindo da varredura global já passou pelo Tier 0-D (bem mais largo) e pertence ao
    Sorter — que existe (`sort/`) mas ainda não tem estágio que o chame. Sem este
    filtro, o Tier 0 reprovava esses documentos em silêncio, e desde a coleta
    automática (2026-08-26) isso passou a acontecer SOZINHO: o ciclo roda o Tier 0 sem
    ninguém pedir e apaga o resultado de uma varredura sem erro visível.

    A consequência de excluí-los é intencional: eles ficam com `tier0_passou IS NULL`
    até `process --stage sort` existir. Parado e visível é melhor que processado pelo
    filtro errado.
    """
    return _documentos_com_filtro(
        conn, condicao="d.tier0_passou IS NULL AND d.varredura_id IS NULL", limit=limit
    )


def marcar_tier0(conn: sqlite3.Connection, documento_id: int, *, passou: bool) -> None:
    conn.execute(
        "UPDATE documento SET tier0_passou = ? WHERE id = ?", (int(passou), documento_id)
    )


def documentos_pendentes_tier1(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[DocumentoDB]:
    return _documentos_com_filtro(
        conn,
        condicao="d.tier0_passou = 1 AND d.tier1_relevante IS NULL",
        limit=limit,
    )


def documentos_pendentes_sort(
    conn: sqlite3.Connection,
    *,
    limit: int | None = None,
    varredura_id: int | None = None,
) -> list[DocumentoDB]:
    """O espelho de `documentos_pendentes_tier0`: só documento de VARREDURA.

    Os dois filtros juntos particionam a fila sem sobreposição e sem buraco — rotina vai
    para o Tier 0 (peneira Amazon), varredura vem para cá (Sorter, taxonomia global do
    codebook). Antes desta função existir, o lado da varredura ficava parado para
    sempre: `sweep` gravava com `tier0_passou IS NULL` e nenhum estágio lia."""
    condicao = "d.tier0_passou IS NULL AND d.varredura_id IS NOT NULL"
    parametros: tuple[object, ...] = ()
    if varredura_id is not None:
        condicao += " AND d.varredura_id = ?"
        parametros = (varredura_id,)
    return _documentos_com_filtro(
        conn, condicao=condicao, limit=limit, parametros=parametros
    )


def marcar_sort(
    conn: sqlite3.Connection,
    documento_id: int,
    *,
    e_acao_sindical: bool,
    confianca: float,
) -> None:
    """Grava o veredito do Sorter nas MESMAS colunas do caminho de rotina.

    `tier0_passou` e `tier1_relevante` recebem o mesmo valor de propósito: para um
    documento de varredura, o Sorter faz numa chamada o que rotina faz em duas (peneira
    + triagem). Reaproveitar as colunas mantém o funil de `repo.funil_geral` somando
    documento de rotina e de descoberta sem precisar de um segundo funil paralelo —
    que divergiria."""
    conn.execute(
        "UPDATE documento SET tier0_passou = ?, tier1_relevante = ?, tier1_confianca = ? "
        "WHERE id = ?",
        (int(e_acao_sindical), int(e_acao_sindical), confianca, documento_id),
    )


def reivindicar_documento_sort(
    conn: sqlite3.Connection,
    documento_id: int,
    *,
    run_id: int,
    agora: str,
    ttl_segundos: int,
) -> bool:
    """Reserva uma unidade sem manter transação aberta durante a chamada à LLM."""
    cursor = conn.execute(
        """UPDATE documento
           SET sort_reivindicado_por_run_id = ?, sort_reivindicado_em = ?
           WHERE id = ? AND varredura_id IS NOT NULL AND tier1_relevante IS NULL
             AND (
               sort_reivindicado_por_run_id IS NULL
               OR NOT EXISTS (
                 SELECT 1 FROM run r
                 WHERE r.id = documento.sort_reivindicado_por_run_id
                   AND r.status = 'rodando'
                   AND r.heartbeat_em IS NOT NULL
                   AND julianday(r.heartbeat_em) IS NOT NULL
                   AND julianday(?) - julianday(r.heartbeat_em) <= ? / 86400.0
               )
             )""",
        (run_id, agora, documento_id, agora, ttl_segundos),
    )
    return cursor.rowcount == 1


def liberar_reivindicacao_sort(
    conn: sqlite3.Connection, documento_id: int, *, run_id: int
) -> None:
    conn.execute(
        """UPDATE documento
           SET sort_reivindicado_por_run_id = NULL, sort_reivindicado_em = NULL
           WHERE id = ? AND sort_reivindicado_por_run_id = ? AND tier1_relevante IS NULL""",
        (documento_id, run_id),
    )


def liberar_reivindicacoes_sort_run(conn: sqlite3.Connection, *, run_id: int) -> None:
    conn.execute(
        """UPDATE documento
           SET sort_reivindicado_por_run_id = NULL, sort_reivindicado_em = NULL
           WHERE sort_reivindicado_por_run_id = ? AND tier1_relevante IS NULL""",
        (run_id,),
    )


def marcar_sort_reivindicado(
    conn: sqlite3.Connection,
    documento_id: int,
    *,
    run_id: int,
    e_acao_sindical: bool,
    confianca: float,
) -> bool:
    """Marca a unidade somente se esta execução ainda possui a reivindicação."""
    cursor = conn.execute(
        """UPDATE documento
           SET tier0_passou = ?, tier1_relevante = ?, tier1_confianca = ?,
               sort_reivindicado_por_run_id = NULL, sort_reivindicado_em = NULL
           WHERE id = ? AND tier1_relevante IS NULL
             AND sort_reivindicado_por_run_id = ?""",
        (int(e_acao_sindical), int(e_acao_sindical), confianca, documento_id, run_id),
    )
    return cursor.rowcount == 1


def definir_alvo_evento(conn: sqlite3.Connection, evento_id: int, alvo_id: int) -> None:
    """Liga o evento ao `alvo` polimórfico (PRECOLETA.md §6.2).

    `evento.alvo_id` existe desde o M2.7 e, como `rota`, **nunca foi escrito por
    ninguém** — o Tier 2 de rotina só sabe gravar empresa, via `evento_alvo`. Para a
    descoberta global isso não serve: boa parte da ação sindical do mundo não tem
    empresa nomeada (greve setorial, queixa contra um Estado), e jogar fora o
    `tipo='setor'`/`'estado'` que o Sorter extraiu deixaria esses eventos sem alvo
    nenhum — que é a decisão travada nº 7 alterada sendo desfeita na prática."""
    conn.execute("UPDATE evento SET alvo_id = ? WHERE id = ?", (alvo_id, evento_id))


def marcar_roteamento_evento(
    conn: sqlite3.Connection,
    evento_id: int,
    *,
    rota: str,
    confianca_crua: float,
    confianca_calibrada: float,
    vertical_foco: bool,
) -> None:
    """Preenche as colunas que o M2.7 criou em `evento` e que, até a onda 3.2, **nenhum
    código jamais escreveu** — `confianca_crua`, `confianca_calibrada`, `rota` e
    `vertical_foco` existiam no schema desde 2026-08 esperando por este estágio.

    A rota é uma decisão operacional e não prova quem produziu a categoria. Desde a
    migração 012, `v_proveniencia` deriva a autoria da codificação A vigente e mantém
    este campo em eixo separado no painel."""
    conn.execute(
        "UPDATE evento SET rota = ?, confianca_crua = ?, confianca_calibrada = ?, "
        "vertical_foco = ? WHERE id = ?",
        (rota, confianca_crua, confianca_calibrada, int(vertical_foco), evento_id),
    )


def marcar_tier1(
    conn: sqlite3.Connection, documento_id: int, *, relevante: bool, confianca: float
) -> None:
    conn.execute(
        "UPDATE documento SET tier1_relevante = ?, tier1_confianca = ? WHERE id = ?",
        (int(relevante), confianca, documento_id),
    )


def documentos_pendentes_tier2(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[DocumentoDB]:
    return _documentos_com_filtro(
        conn,
        condicao="d.tier1_relevante = 1 AND d.evento_id IS NULL",
        limit=limit,
    )


def inserir_evento(
    conn: sqlite3.Connection,
    *,
    tipo_repertorio: str,
    data_inicio: str | None,
    data_fim: str | None,
    escala: str | None,
    criado_em: str,
    criado_por: str,
    varredura_origem_id: int | None = None,
) -> int:
    parametros = (
        tipo_repertorio,
        data_inicio,
        data_fim,
        escala,
        criado_em,
        criado_por,
    )
    if varredura_origem_id is None:
        # Compatibilidade necessária para inspecionar/semear uma base anterior à
        # migração 012 durante o ensaio de upgrade.
        cursor = conn.execute(
            """INSERT INTO evento
               (tipo_repertorio, data_inicio, data_fim, escala,
                status_verificacao, criado_em, criado_por)
               VALUES (?, ?, ?, ?, 'proposto', ?, ?)""",
            parametros,
        )
    else:
        cursor = conn.execute(
            """INSERT INTO evento
               (tipo_repertorio, data_inicio, data_fim, escala,
                status_verificacao, criado_em, criado_por, varredura_origem_id)
               VALUES (?, ?, ?, ?, 'proposto', ?, ?, ?)""",
            (*parametros, varredura_origem_id),
        )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def adicionar_evento_local(conn: sqlite3.Connection, evento_id: int, *, pais: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO evento_local (evento_id, pais) VALUES (?, ?)", (evento_id, pais)
    )


def adicionar_evento_ator(
    conn: sqlite3.Connection, evento_id: int, organizacao_id: int, *, papel: str | None = None
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO evento_ator (evento_id, organizacao_id, papel) VALUES (?, ?, ?)",
        (evento_id, organizacao_id, papel),
    )


def adicionar_evento_alvo(conn: sqlite3.Connection, evento_id: int, empresa_id: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO evento_alvo (evento_id, empresa_id) VALUES (?, ?)",
        (evento_id, empresa_id),
    )


def vincular_documento_evento(conn: sqlite3.Connection, documento_id: int, evento_id: int) -> None:
    conn.execute("UPDATE documento SET evento_id = ? WHERE id = ?", (evento_id, documento_id))


def salvar_embedding(
    conn: sqlite3.Connection, documento_id: int, *, modelo: str, vetor: np.ndarray
) -> None:
    vetor32 = vetor.astype(np.float32)
    conn.execute(
        "INSERT OR REPLACE INTO embedding (documento_id, modelo, dim, vetor) VALUES (?, ?, ?, ?)",
        (documento_id, modelo, vetor32.shape[0], vetor32.tobytes()),
    )


@dataclass(frozen=True)
class EventoAbertoDB:
    evento_id: int
    empresa_id: int
    pais: str
    data_evento: str | None
    vetor: np.ndarray


def eventos_abertos(conn: sqlite3.Connection) -> list[EventoAbertoDB]:
    """Eventos 'proposto' com empresa-alvo, local e embedding salvos — candidatos a
    receber um documento novo via clusterização incremental (cluster/events.py).

    Simplificação documentada: um evento pode ter mais de um `evento_alvo`/
    `evento_local`; para blocagem usamos só o primeiro de cada (MIN por id), não todas
    as combinações. Refinar isso é trabalho de milestone futuro, não bloqueia o M5.
    """
    rows = conn.execute(
        """
        SELECT e.id AS evento_id, e.data_inicio,
               (SELECT ea.empresa_id FROM evento_alvo ea
                WHERE ea.evento_id = e.id ORDER BY ea.empresa_id LIMIT 1) AS empresa_id,
               (SELECT el.pais FROM evento_local el
                WHERE el.evento_id = e.id ORDER BY el.pais LIMIT 1) AS pais,
               em.vetor
        FROM evento e
        JOIN documento d ON d.evento_id = e.id
        JOIN embedding em ON em.documento_id = d.id
        WHERE e.status_verificacao = 'proposto'
        GROUP BY e.id
        """
    ).fetchall()
    resultado = []
    for row in rows:
        if row["empresa_id"] is None or row["pais"] is None:
            continue
        resultado.append(
            EventoAbertoDB(
                evento_id=row["evento_id"],
                empresa_id=row["empresa_id"],
                pais=row["pais"],
                data_evento=row["data_inicio"],
                vetor=np.frombuffer(row["vetor"], dtype=np.float32),
            )
        )
    return resultado


def resolver_alvo(
    conn: sqlite3.Connection,
    *,
    tipo: str,
    empresa_id: int | None = None,
    setor: str | None = None,
    pais: str | None = None,
) -> int:
    """`alvo` polimórfico (PRECOLETA.md §6.2) — idempotente por `chave`. `tipo='nenhum'`
    é um sentinela singleton: todo evento sem alvo identificável compartilha a MESMA
    linha (não precisam de identidade distinta entre si)."""
    if tipo == "empresa":
        assert empresa_id is not None
        chave = f"empresa:{empresa_id}"
    elif tipo == "setor":
        assert setor is not None
        chave = f"setor:{setor}"
    elif tipo == "estado":
        assert pais is not None
        chave = f"estado:{pais}"
    else:
        chave = "nenhum"
    conn.execute(
        """
        INSERT INTO alvo (tipo, empresa_id, setor, pais, chave)
        VALUES (:tipo, :empresa_id, :setor, :pais, :chave)
        ON CONFLICT(chave) DO NOTHING
        """,
        {"tipo": tipo, "empresa_id": empresa_id, "setor": setor, "pais": pais, "chave": chave},
    )
    row = conn.execute("SELECT id FROM alvo WHERE chave = ?", (chave,)).fetchone()
    assert row is not None
    return int(row["id"])


@dataclass(frozen=True)
class EventoCampanhaDB:
    evento_id: int
    alvo_tipo: str
    alvo_empresa_id: int | None
    alvo_setor: str | None
    alvo_pais: str | None
    data_inicio: str
    paises: tuple[str, ...]
    atores: tuple[tuple[int, str], ...]  # (organizacao_id, nivel)


def eventos_para_campanha(conn: sqlite3.Connection) -> list[EventoCampanhaDB]:
    """Candidatos ao agrupamento de campaign/link.py: eventos com alvo e data
    conhecidos, ainda não vinculados a nenhuma campanha.

    Alvo polimórfico (PRECOLETA.md §6.2): `evento.alvo_id`, quando setado, define o
    alvo (empresa/setor/estado) via a tabela `alvo`. Eventos legados — todo o backlog
    do M6, criado por `_process_tier2` antes desta mudança — não têm `alvo_id`;
    resolvem alvo do jeito de sempre, via `evento_alvo`/`empresa_id`. Nenhuma migração
    de dado existente foi necessária; os dois caminhos coexistem."""
    rows = conn.execute(
        """
        SELECT DISTINCT e.id AS evento_id, e.data_inicio,
          a.tipo AS alvo_tipo_novo, a.empresa_id AS alvo_empresa_novo,
          a.setor AS alvo_setor, a.pais AS alvo_pais,
          (SELECT ea.empresa_id FROM evento_alvo ea WHERE ea.evento_id = e.id
             ORDER BY ea.empresa_id LIMIT 1) AS alvo_empresa_legado
        FROM evento e
        LEFT JOIN alvo a ON a.id = e.alvo_id
        WHERE e.data_inicio IS NOT NULL
          AND e.id NOT IN (SELECT evento_id FROM campanha_evento)
          AND (e.alvo_id IS NOT NULL
               OR EXISTS (SELECT 1 FROM evento_alvo ea WHERE ea.evento_id = e.id))
        """
    ).fetchall()

    resultado: list[EventoCampanhaDB] = []
    for row in rows:
        if row["alvo_tipo_novo"] is not None:
            alvo_tipo = row["alvo_tipo_novo"]
            alvo_empresa_id = row["alvo_empresa_novo"]
            alvo_setor = row["alvo_setor"]
            alvo_pais = row["alvo_pais"]
        else:
            alvo_tipo = "empresa"
            alvo_empresa_id = row["alvo_empresa_legado"]
            alvo_setor = None
            alvo_pais = None

        paises = tuple(
            r["pais"]
            for r in conn.execute(
                "SELECT pais FROM evento_local WHERE evento_id = ?", (row["evento_id"],)
            ).fetchall()
        )
        atores = tuple(
            (r["organizacao_id"], r["nivel"])
            for r in conn.execute(
                "SELECT ea.organizacao_id, o.nivel FROM evento_ator ea "
                "JOIN organizacao o ON o.id = ea.organizacao_id WHERE ea.evento_id = ?",
                (row["evento_id"],),
            ).fetchall()
        )
        resultado.append(
            EventoCampanhaDB(
                evento_id=row["evento_id"],
                alvo_tipo=alvo_tipo,
                alvo_empresa_id=alvo_empresa_id,
                alvo_setor=alvo_setor,
                alvo_pais=alvo_pais,
                data_inicio=row["data_inicio"],
                paises=paises,
                atores=atores,
            )
        )
    return resultado


def inserir_campanha(
    conn: sqlite3.Connection,
    *,
    nome: str,
    corpo_coordenador_id: int | None,
    evidencia_coordenacao: str,
    alvo_empresa_id: int | None = None,
    alvo_id: int | None = None,
    varredura_origem_id: int | None = None,
) -> int:
    """`e_transnacional` nunca é passado aqui — fica NULL até ratificação humana (M7),
    nunca escrito pelo pipeline (IMPLEMENTATION_PLAN.md §3.2).

    `alvo_empresa_id` (legado) e `alvo_id` (polimórfico, PRECOLETA.md §6.2) coexistem:
    a UI de revisão (M7) ainda lê só `alvo_empresa_id`/`alvo_empresa_nome` — atualizar
    os templates para setor/estado fica fora do escopo desta mudança. Uma campanha com
    alvo tipo='empresa' grava os dois; setor/estado gravam só `alvo_id`, e a UI mostra
    "sem empresa" até os templates serem atualizados — degradado, não quebrado."""
    cursor = conn.execute(
        """
        INSERT INTO campanha
          (nome, alvo_empresa_id, alvo_id, corpo_coordenador_id, evidencia_coordenacao,
           status_verificacao, varredura_origem_id)
        VALUES (?, ?, ?, ?, ?, 'proposto', ?)
        """,
        (
            nome,
            alvo_empresa_id,
            alvo_id,
            corpo_coordenador_id,
            evidencia_coordenacao,
            varredura_origem_id,
        ),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def varredura_origem_comum_eventos(
    conn: sqlite3.Connection, evento_ids: tuple[int, ...]
) -> int | None:
    """Retorna a origem apenas quando todos os eventos compartilham uma varredura."""
    if not evento_ids:
        return None
    placeholders = ", ".join("?" for _ in evento_ids)
    row = conn.execute(
        f"""SELECT COUNT(*) AS total, COUNT(varredura_origem_id) AS com_origem,
                   MIN(varredura_origem_id) AS menor, MAX(varredura_origem_id) AS maior
            FROM evento WHERE id IN ({placeholders})""",  # noqa: S608 — placeholders internos
        evento_ids,
    ).fetchone()
    if row["total"] != len(set(evento_ids)) or row["com_origem"] != row["total"]:
        return None
    if row["menor"] != row["maior"]:
        return None
    return int(row["menor"])


def vincular_campanha_evento(conn: sqlite3.Connection, campanha_id: int, evento_id: int) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO campanha_evento (campanha_id, evento_id, ratificado) "
        "VALUES (?, ?, 0)",
        (campanha_id, evento_id),
    )


# ═══════════════════════ UI de revisão + confiabilidade (M7) ═══════════════════════
# IMPLEMENTATION_PLAN.md §7 M7 / §3.2. Regra atravessadora: só este módulo, chamado a
# partir de review/routes/ com codificador_id de tipo 'humano', escreve
# status_verificacao='ratificado'/'rejeitado' ou campanha.e_transnacional.


def upsert_codificador(conn: sqlite3.Connection, *, id: str, tipo: str, rotulo: str) -> None:
    conn.execute(
        """
        INSERT INTO codificador (id, tipo, rotulo) VALUES (:id, :tipo, :rotulo)
        ON CONFLICT(id) DO UPDATE SET rotulo = excluded.rotulo
        """,
        {"id": id, "tipo": tipo, "rotulo": rotulo},
    )


def inserir_codificacao(
    conn: sqlite3.Connection,
    *,
    camada: str,
    valor: str,
    codificador_id: str,
    codebook_versao: str,
    criado_em: str,
    evento_id: int | None = None,
    campanha_id: int | None = None,
    modo: str | None = None,
    subdimensao: str | None = None,
    confianca: float | None = None,
    nota: str | None = None,
    llm_call_id: int | None = None,
    prompt_versao: str | None = None,
    schema_versao: str | None = None,
    estado: str = "presente",
    justificativa_modelo: str | None = None,
) -> int:
    """Camadas A/B ancoram em `evento_id`; Camada C ancora em `campanha_id`
    (CHECK constraint do 001_init.sql — violar isso levanta sqlite3.IntegrityError).

    `subdimensao` é o refinamento opcional da Camada B decidido no M0 (granularidade
    híbrida — ver codebook.yaml `confiabilidade.granularidade`): sempre None fora da
    Camada B; dentro dela, None quando o texto não permite a precisão.

    `nota` é o PORQUÊ da codificação, escrito pelo revisor (migração 007). Fica None
    para codificação de pipeline — o modelo já registra a evidência dele em
    `codificacao_span`, e uma justificativa gerada por LLM em campo de nota humana
    embaralharia as duas proveniências, que é justamente o que a decisão travada nº 4
    (`Codificacao` como tabela) existe para manter separado."""
    cursor = conn.execute(
        """
        INSERT INTO codificacao
          (evento_id, campanha_id, camada, valor, modo, subdimensao, codificador_id,
           confianca, codebook_versao, criado_em, nota, llm_call_id, prompt_versao,
           schema_versao, estado, justificativa_modelo)
        VALUES (:evento_id, :campanha_id, :camada, :valor, :modo, :subdimensao,
                :codificador_id, :confianca, :codebook_versao, :criado_em, :nota,
                :llm_call_id, :prompt_versao, :schema_versao, :estado,
                :justificativa_modelo)
        """,
        {
            "evento_id": evento_id,
            "campanha_id": campanha_id,
            "camada": camada,
            "valor": valor,
            "modo": modo,
            "subdimensao": subdimensao,
            "codificador_id": codificador_id,
            "confianca": confianca,
            "codebook_versao": codebook_versao,
            "criado_em": criado_em,
            "nota": nota,
            "llm_call_id": llm_call_id,
            "prompt_versao": prompt_versao,
            "schema_versao": schema_versao,
            "estado": estado,
            "justificativa_modelo": justificativa_modelo,
        },
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def inserir_avaliacao_pra(
    conn: sqlite3.Connection,
    *,
    camada: str,
    estado: str,
    justificativa: str,
    codificador_id: str,
    confianca: float,
    codebook_versao: str,
    criado_em: str,
    llm_call_id: int,
    prompt_versao: str,
    schema_versao: str,
    evento_id: int | None = None,
    campanha_id: int | None = None,
) -> int:
    """Marca uma unidade como processada mesmo quando nenhuma classe positiva existe."""
    cursor = conn.execute(
        """
        INSERT INTO avaliacao_pra
          (evento_id, campanha_id, camada, estado, justificativa, codificador_id,
           confianca, codebook_versao, criado_em, llm_call_id, prompt_versao,
           schema_versao)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            evento_id,
            campanha_id,
            camada,
            estado,
            justificativa,
            codificador_id,
            confianca,
            codebook_versao,
            criado_em,
            llm_call_id,
            prompt_versao,
            schema_versao,
        ),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


@dataclass(frozen=True)
class AvaliacaoPRADB:
    estado: str
    justificativa: str
    codificador_id: str
    confianca: float | None


def avaliacoes_pra(
    conn: sqlite3.Connection,
    *,
    camada: str,
    evento_id: int | None = None,
    campanha_id: int | None = None,
) -> list[AvaliacaoPRADB]:
    coluna, unidade_id = (
        ("evento_id", evento_id) if evento_id is not None else ("campanha_id", campanha_id)
    )
    if unidade_id is None:
        raise ValueError("informe evento_id ou campanha_id")
    rows = conn.execute(
        f"""SELECT estado, justificativa, codificador_id, confianca
            FROM avaliacao_pra WHERE {coluna} = ? AND camada = ?
            ORDER BY criado_em""",  # noqa: S608 — coluna é constante interna
        (unidade_id, camada),
    ).fetchall()
    return [
        AvaliacaoPRADB(
            estado=row["estado"], justificativa=row["justificativa"],
            codificador_id=row["codificador_id"], confianca=row["confianca"],
        )
        for row in rows
    ]


def inserir_codificacao_span(
    conn: sqlite3.Connection,
    codificacao_id: int,
    *,
    documento_id: int,
    span_inicio: int,
    span_fim: int,
    citacao: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO codificacao_span (codificacao_id, documento_id, span_inicio, span_fim, citacao)
        VALUES (?, ?, ?, ?, ?)
        """,
        (codificacao_id, documento_id, span_inicio, span_fim, citacao),
    )


def remover_codificacao(conn: sqlite3.Connection, codificacao_id: int) -> None:
    conn.execute("DELETE FROM codificacao WHERE id = ?", (codificacao_id,))


@dataclass(frozen=True)
class SpanDB:
    documento_id: int
    span_inicio: int
    span_fim: int
    citacao: str | None


@dataclass(frozen=True)
class CodificacaoDB:
    id: int
    camada: str
    valor: str
    modo: str | None
    subdimensao: str | None
    codificador_id: str
    codificador_tipo: str
    confianca: float | None
    codebook_versao: str
    criado_em: str
    nota: str | None
    estado: str
    justificativa_modelo: str | None
    spans: tuple[SpanDB, ...]


def _codificacoes(
    conn: sqlite3.Connection, *, coluna: str, unidade_id: int, camada: str | None
) -> list[CodificacaoDB]:
    sql = (
        "SELECT c.id, c.camada, c.valor, c.modo, c.subdimensao, c.codificador_id, "
        "cd.tipo AS codificador_tipo, c.confianca, c.codebook_versao, c.criado_em, c.nota, "
        "c.estado, c.justificativa_modelo "
        "FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id "
        f"WHERE c.{coluna} = ?"  # noqa: S608 — coluna é constante interna, não input do usuário
    )
    params: list[object] = [unidade_id]
    if camada is not None:
        sql += " AND c.camada = ?"
        params.append(camada)
    sql += " ORDER BY c.criado_em"
    rows = conn.execute(sql, params).fetchall()
    resultado = []
    for row in rows:
        spans = conn.execute(
            "SELECT documento_id, span_inicio, span_fim, citacao FROM codificacao_span "
            "WHERE codificacao_id = ? ORDER BY id",
            (row["id"],),
        ).fetchall()
        resultado.append(
            CodificacaoDB(
                id=row["id"],
                camada=row["camada"],
                valor=row["valor"],
                modo=row["modo"],
                subdimensao=row["subdimensao"],
                codificador_id=row["codificador_id"],
                codificador_tipo=row["codificador_tipo"],
                confianca=row["confianca"],
                codebook_versao=row["codebook_versao"],
                criado_em=row["criado_em"],
                nota=row["nota"],
                estado=row["estado"],
                justificativa_modelo=row["justificativa_modelo"],
                spans=tuple(
                    SpanDB(
                        documento_id=s["documento_id"],
                        span_inicio=s["span_inicio"],
                        span_fim=s["span_fim"],
                        citacao=s["citacao"],
                    )
                    for s in spans
                ),
            )
        )
    return resultado


def codificacoes_de_evento(
    conn: sqlite3.Connection, evento_id: int, *, camada: str | None = None
) -> list[CodificacaoDB]:
    return _codificacoes(conn, coluna="evento_id", unidade_id=evento_id, camada=camada)


def codificacoes_de_campanha(
    conn: sqlite3.Connection, campanha_id: int, *, camada: str | None = None
) -> list[CodificacaoDB]:
    return _codificacoes(conn, coluna="campanha_id", unidade_id=campanha_id, camada=camada)


@dataclass(frozen=True)
class FilaEventoDB:
    evento_id: int
    tipo_repertorio: str
    data_inicio: str | None
    n_documentos: int
    n_paises: int
    confianca_pipeline: float | None
    prioridade: float


def fila_eventos(conn: sqlite3.Connection, *, limit: int | None = None) -> list[FilaEventoDB]:
    """Fila ordenada por (confiança × impacto) — IMPLEMENTATION_PLAN.md §7 M7, tela 1.

    Confiança = média da confiança que o pipeline (codificador tipo='llm') atribuiu à
    Camada A do evento; 0.5 (neutro) quando o pipeline ainda não codificou nada.
    Impacto = 3×países distintos + documentos vinculados — o projeto valoriza sinal de
    transnacionalidade acima de volume (CLAUDE.md, foco do projeto).
    """
    rows = conn.execute(
        """
        SELECT e.id, e.tipo_repertorio, e.data_inicio,
          (SELECT COUNT(*) FROM documento d WHERE d.evento_id = e.id) AS n_documentos,
          (SELECT COUNT(DISTINCT pais) FROM evento_local WHERE evento_id = e.id) AS n_paises,
          (SELECT AVG(c.confianca) FROM codificacao c
             JOIN codificador cd ON cd.id = c.codificador_id
             WHERE c.evento_id = e.id AND c.camada = 'A' AND cd.tipo = 'llm') AS confianca
        FROM evento e
        WHERE e.status_verificacao = 'proposto'
        """
    ).fetchall()
    resultado = []
    for row in rows:
        confianca = row["confianca"] if row["confianca"] is not None else 0.5
        impacto = row["n_paises"] * 3 + row["n_documentos"]
        resultado.append(
            FilaEventoDB(
                evento_id=row["id"],
                tipo_repertorio=row["tipo_repertorio"],
                data_inicio=row["data_inicio"],
                n_documentos=row["n_documentos"],
                n_paises=row["n_paises"],
                confianca_pipeline=row["confianca"],
                prioridade=confianca * impacto,
            )
        )
    resultado.sort(key=lambda f: f.prioridade, reverse=True)
    return resultado[:limit] if limit is not None else resultado


@dataclass(frozen=True)
class FilaCampanhaDB:
    campanha_id: int
    nome: str
    n_eventos: int
    n_paises: int
    tem_coordenador: bool
    prioridade: float


def fila_campanhas(conn: sqlite3.Connection, *, limit: int | None = None) -> list[FilaCampanhaDB]:
    """Confiança heurística: 0.8 se há corpo coordenador comum (sinal de coordenação
    real — campaign/link.py), 0.4 se não (possível coincidência, precisa de mais
    escrutínio, mas não deve pular a fila na frente de casos já bem evidenciados)."""
    rows = conn.execute(
        """
        SELECT c.id, c.nome, c.corpo_coordenador_id,
          (SELECT COUNT(*) FROM campanha_evento ce WHERE ce.campanha_id = c.id) AS n_eventos,
          (SELECT COUNT(DISTINCT el.pais) FROM campanha_evento ce
             JOIN evento_local el ON el.evento_id = ce.evento_id
             WHERE ce.campanha_id = c.id) AS n_paises
        FROM campanha c
        WHERE c.status_verificacao = 'proposto'
        """
    ).fetchall()
    resultado = []
    for row in rows:
        tem_coordenador = row["corpo_coordenador_id"] is not None
        confianca = 0.8 if tem_coordenador else 0.4
        impacto = row["n_paises"] * 3 + row["n_eventos"]
        resultado.append(
            FilaCampanhaDB(
                campanha_id=row["id"],
                nome=row["nome"],
                n_eventos=row["n_eventos"],
                n_paises=row["n_paises"],
                tem_coordenador=tem_coordenador,
                prioridade=confianca * impacto,
            )
        )
    resultado.sort(key=lambda f: f.prioridade, reverse=True)
    return resultado[:limit] if limit is not None else resultado


@dataclass(frozen=True)
class EventoDetalheDB:
    id: int
    tipo_repertorio: str
    status_verificacao: str
    data_inicio: str | None
    data_fim: str | None
    escala: str | None
    criado_em: str
    criado_por: str


def obter_evento(conn: sqlite3.Connection, evento_id: int) -> EventoDetalheDB | None:
    row = conn.execute("SELECT * FROM evento WHERE id = ?", (evento_id,)).fetchone()
    if row is None:
        return None
    return EventoDetalheDB(
        id=row["id"],
        tipo_repertorio=row["tipo_repertorio"],
        status_verificacao=row["status_verificacao"],
        data_inicio=row["data_inicio"],
        data_fim=row["data_fim"],
        escala=row["escala"],
        criado_em=row["criado_em"],
        criado_por=row["criado_por"],
    )


@dataclass(frozen=True)
class DocumentoEventoDB:
    id: int
    fonte_slug: str
    titulo: str | None
    texto: str | None
    url_canonica: str
    idioma: str
    data_pub: str | None


def documentos_de_evento(conn: sqlite3.Connection, evento_id: int) -> list[DocumentoEventoDB]:
    rows = conn.execute(
        """
        SELECT d.id, f.slug AS fonte_slug, d.titulo, d.texto, d.url_canonica, d.idioma, d.data_pub
        FROM documento d JOIN fonte f ON f.id = d.fonte_id
        WHERE d.evento_id = ? ORDER BY d.data_pub, d.id
        """,
        (evento_id,),
    ).fetchall()
    return [
        DocumentoEventoDB(
            id=row["id"],
            fonte_slug=row["fonte_slug"],
            titulo=row["titulo"],
            texto=row["texto"],
            url_canonica=row["url_canonica"],
            idioma=row["idioma"],
            data_pub=row["data_pub"],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class AtorEventoDB:
    organizacao_id: int
    nome: str
    nivel: str
    tipo: str
    papel: str | None


def atores_de_evento(conn: sqlite3.Connection, evento_id: int) -> list[AtorEventoDB]:
    rows = conn.execute(
        """
        SELECT o.id, o.nome, o.nivel, o.tipo, ea.papel FROM evento_ator ea
        JOIN organizacao o ON o.id = ea.organizacao_id
        WHERE ea.evento_id = ? ORDER BY o.nome
        """,
        (evento_id,),
    ).fetchall()
    return [
        AtorEventoDB(
            organizacao_id=row["id"], nome=row["nome"], nivel=row["nivel"],
            tipo=row["tipo"], papel=row["papel"]
        )
        for row in rows
    ]


@dataclass(frozen=True)
class AlvoEventoDB:
    empresa_id: int
    nome: str


def alvos_de_evento(conn: sqlite3.Connection, evento_id: int) -> list[AlvoEventoDB]:
    rows = conn.execute(
        """
        SELECT emp.id, emp.nome FROM evento_alvo ea JOIN empresa emp ON emp.id = ea.empresa_id
        WHERE ea.evento_id = ? ORDER BY emp.nome
        """,
        (evento_id,),
    ).fetchall()
    return [AlvoEventoDB(empresa_id=row["id"], nome=row["nome"]) for row in rows]


def paises_de_evento(conn: sqlite3.Connection, evento_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT pais FROM evento_local WHERE evento_id = ? ORDER BY pais", (evento_id,)
    ).fetchall()
    return [row["pais"] for row in rows]


def ratificar_evento(
    conn: sqlite3.Connection,
    evento_id: int,
    *,
    status: str,
    tipo_repertorio: str | None = None,
) -> None:
    if status not in ("ratificado", "rejeitado"):
        raise ValueError(f"status inválido para ratificação de evento: {status!r}")
    if tipo_repertorio is not None:
        conn.execute(
            "UPDATE evento SET status_verificacao = ?, tipo_repertorio = ? WHERE id = ?",
            (status, tipo_repertorio, evento_id),
        )
    else:
        conn.execute(
            "UPDATE evento SET status_verificacao = ? WHERE id = ?", (status, evento_id)
        )


@dataclass(frozen=True)
class CampanhaDetalheDB:
    id: int
    nome: str
    status_verificacao: str
    alvo_empresa_id: int | None
    alvo_empresa_nome: str | None
    corpo_coordenador_id: int | None
    corpo_coordenador_nome: str | None
    e_transnacional: bool | None
    evidencia_coordenacao: str | None


def obter_campanha(conn: sqlite3.Connection, campanha_id: int) -> CampanhaDetalheDB | None:
    row = conn.execute(
        """
        SELECT c.id, c.nome, c.status_verificacao, c.alvo_empresa_id, c.corpo_coordenador_id,
          c.e_transnacional, c.evidencia_coordenacao,
          emp.nome AS empresa_nome, org.nome AS coordenador_nome
        FROM campanha c
        LEFT JOIN empresa emp ON emp.id = c.alvo_empresa_id
        LEFT JOIN organizacao org ON org.id = c.corpo_coordenador_id
        WHERE c.id = ?
        """,
        (campanha_id,),
    ).fetchone()
    if row is None:
        return None
    return CampanhaDetalheDB(
        id=row["id"],
        nome=row["nome"],
        status_verificacao=row["status_verificacao"],
        alvo_empresa_id=row["alvo_empresa_id"],
        alvo_empresa_nome=row["empresa_nome"],
        corpo_coordenador_id=row["corpo_coordenador_id"],
        corpo_coordenador_nome=row["coordenador_nome"],
        e_transnacional=None if row["e_transnacional"] is None else bool(row["e_transnacional"]),
        evidencia_coordenacao=row["evidencia_coordenacao"],
    )


@dataclass(frozen=True)
class EventoDaCampanhaDB:
    evento_id: int
    tipo_repertorio: str
    data_inicio: str | None
    paises: tuple[str, ...]
    ratificado: bool


def eventos_de_campanha(conn: sqlite3.Connection, campanha_id: int) -> list[EventoDaCampanhaDB]:
    rows = conn.execute(
        """
        SELECT e.id, e.tipo_repertorio, e.data_inicio, ce.ratificado
        FROM campanha_evento ce JOIN evento e ON e.id = ce.evento_id
        WHERE ce.campanha_id = ? ORDER BY e.data_inicio, e.id
        """,
        (campanha_id,),
    ).fetchall()
    resultado = []
    for row in rows:
        resultado.append(
            EventoDaCampanhaDB(
                evento_id=row["id"],
                tipo_repertorio=row["tipo_repertorio"],
                data_inicio=row["data_inicio"],
                paises=tuple(paises_de_evento(conn, row["id"])),
                ratificado=bool(row["ratificado"]),
            )
        )
    return resultado


def ratificar_campanha(
    conn: sqlite3.Connection, campanha_id: int, *, status: str, e_transnacional: bool | None
) -> None:
    """Única função do projeto autorizada a escrever `campanha.e_transnacional`
    (CLAUDE.md decisão travada #3; IMPLEMENTATION_PLAN.md §3.2) — só é chamada por
    review/routes/campanhas.py, nunca pelo pipeline."""
    if status not in ("ratificado", "rejeitado"):
        raise ValueError(f"status inválido para ratificação de campanha: {status!r}")
    conn.execute(
        "UPDATE campanha SET status_verificacao = ?, e_transnacional = ? WHERE id = ?",
        (status, None if e_transnacional is None else int(e_transnacional), campanha_id),
    )


def ratificar_campanha_evento(
    conn: sqlite3.Connection, campanha_id: int, evento_id: int, *, ratificado: bool
) -> None:
    conn.execute(
        "UPDATE campanha_evento SET ratificado = ? WHERE campanha_id = ? AND evento_id = ?",
        (int(ratificado), campanha_id, evento_id),
    )


# ═══════════ Codificação PRA proposta por LLM (Camadas B/C) ═══════════
# DESIGN.md §6: Camadas B e C SEMPRE têm humano na alça — estas consultas selecionam
# candidatos para PROPOSTA (codificador_id='pipeline:...'), nunca para ratificação. A
# UI de revisão já mostra qualquer `codificacao` de camada B/C na lista do evento/
# campanha correspondente (review/routes/eventos.py, campanhas.py) — nenhuma rota nova
# foi necessária.


@dataclass(frozen=True)
class EventoCamadaBDB:
    evento_id: int
    tipo_repertorio: str
    atores: tuple[tuple[str, str, str], ...]  # (nome, nivel, tipo)
    paises: tuple[str, ...]
    documento_id: int
    texto: str


def eventos_pendentes_camada_b(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[EventoCamadaBDB]:
    """Eventos propostos/ratificados (Camada A já decidida) sem NENHUMA codificação de
    Camada B ainda vinda do pipeline — não filtra por codificação humana existente,
    porque um humano pode legitimamente querer ver a proposta do pipeline ao lado da
    própria, mesmo já tendo codificado à mão.

    Usa UM documento por evento (o de texto mais longo, heurística de "mais
    informativo"), não o texto concatenado de todos — `codificacao_span` exige um
    `documento_id` único por span, e concatenar múltiplos documentos perderia essa
    atribuição (mesmo padrão de granularidade do Tier 2, que também opera documento a
    documento)."""
    sql = (
        "SELECT e.id AS evento_id, e.tipo_repertorio "
        "FROM evento e "
        "WHERE e.status_verificacao IN ('proposto','ratificado') "
        "AND EXISTS (SELECT 1 FROM documento d WHERE d.evento_id = e.id AND d.texto IS NOT NULL) "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM avaliacao_pra ap WHERE ap.evento_id = e.id AND ap.camada = 'B' "
        "  AND ap.codificador_id LIKE 'pipeline:%'"
        ") AND NOT EXISTS ("
        "  SELECT 1 FROM codificacao c WHERE c.evento_id = e.id AND c.camada = 'B' "
        "  AND c.codificador_id LIKE 'pipeline:%'"
        ") ORDER BY e.id"
    )
    params: tuple[int, ...] = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    rows = conn.execute(sql, params).fetchall()

    resultado: list[EventoCamadaBDB] = []
    for row in rows:
        doc = conn.execute(
            "SELECT id, texto FROM documento WHERE evento_id = ? AND texto IS NOT NULL "
            "ORDER BY length(texto) DESC LIMIT 1",
            (row["evento_id"],),
        ).fetchone()
        if doc is None:
            continue
        atores = tuple(
            (r["nome"], r["nivel"], r["tipo"])
            for r in conn.execute(
                "SELECT o.nome, o.nivel, o.tipo FROM evento_ator ea "
                "JOIN organizacao o ON o.id = ea.organizacao_id WHERE ea.evento_id = ?",
                (row["evento_id"],),
            ).fetchall()
        )
        paises = tuple(paises_de_evento(conn, row["evento_id"]))
        resultado.append(
            EventoCamadaBDB(
                evento_id=row["evento_id"],
                tipo_repertorio=row["tipo_repertorio"],
                atores=atores,
                paises=paises,
                documento_id=doc["id"],
                texto=doc["texto"],
            )
        )
    return resultado


@dataclass(frozen=True)
class EvidenciaCampanhaDB:
    evento_id: int
    documento_id: int
    fonte_slug: str
    titulo: str | None
    texto: str


@dataclass(frozen=True)
class CampanhaCamadaCDB:
    campanha_id: int
    alvo_descricao: str
    paises: tuple[str, ...]
    evidencia_coordenacao: str
    evidencias: tuple[EvidenciaCampanhaDB, ...]


def campanhas_pendentes_camada_c(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[CampanhaCamadaCDB]:
    sql = (
        "SELECT c.id AS campanha_id, c.nome, c.evidencia_coordenacao "
        "FROM campanha c "
        "WHERE c.status_verificacao IN ('proposto','ratificado') "
        "AND NOT EXISTS ("
        "  SELECT 1 FROM avaliacao_pra ap WHERE ap.campanha_id = c.id AND ap.camada = 'C' "
        "  AND ap.codificador_id LIKE 'pipeline:%'"
        ") AND NOT EXISTS ("
        "  SELECT 1 FROM codificacao cod WHERE cod.campanha_id = c.id AND cod.camada = 'C' "
        "  AND cod.codificador_id LIKE 'pipeline:%'"
        ") ORDER BY c.id"
    )
    params: tuple[int, ...] = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    rows = conn.execute(sql, params).fetchall()

    resultado: list[CampanhaCamadaCDB] = []
    for row in rows:
        eventos = eventos_de_campanha(conn, row["campanha_id"])
        paises = tuple(sorted({p for e in eventos for p in e.paises}))
        evidencias: list[EvidenciaCampanhaDB] = []
        for evento in eventos:
            doc = conn.execute(
                """SELECT d.id, d.titulo, d.texto, f.slug AS fonte_slug
                   FROM documento d JOIN fonte f ON f.id = d.fonte_id
                   WHERE d.evento_id = ? AND d.texto IS NOT NULL AND trim(d.texto) <> ''
                   ORDER BY length(d.texto) DESC, d.id LIMIT 1""",
                (evento.evento_id,),
            ).fetchone()
            if doc is not None:
                evidencias.append(
                    EvidenciaCampanhaDB(
                        evento_id=evento.evento_id,
                        documento_id=doc["id"],
                        fonte_slug=doc["fonte_slug"],
                        titulo=doc["titulo"],
                        texto=doc["texto"],
                    )
                )
        resultado.append(
            CampanhaCamadaCDB(
                campanha_id=row["campanha_id"],
                alvo_descricao=row["nome"],
                paises=paises,
                evidencia_coordenacao=row["evidencia_coordenacao"] or "(sem evidência registrada)",
                evidencias=tuple(evidencias),
            )
        )
    return resultado


@dataclass(frozen=True)
class SaudeFonteDB:
    slug: str
    publisher: str
    tier: int
    idioma: str
    ativa: bool
    estado_descoberta: str
    regiao: str | None
    motivo_suspensao: str | None
    ultimo_fetch: str | None
    total_documentos: int
    taxa_extracao_vazia: float
    passaram_tier0: int
    relevantes_tier1: int
    viraram_evento: int


def saude_fontes(conn: sqlite3.Connection) -> list[SaudeFonteDB]:
    rows = conn.execute(
        """
        SELECT f.slug, f.publisher, f.tier, f.idioma, f.ativa, f.estado_descoberta,
          f.regiao, f.motivo_suspensao, f.ultimo_fetch,
          COUNT(d.id) AS total_documentos,
          SUM(CASE WHEN d.texto IS NULL OR trim(d.texto) = '' THEN 1 ELSE 0 END) AS vazios,
          SUM(CASE WHEN d.tier0_passou = 1 THEN 1 ELSE 0 END) AS passaram_tier0,
          SUM(CASE WHEN d.tier1_relevante = 1 THEN 1 ELSE 0 END) AS relevantes_tier1,
          SUM(CASE WHEN d.evento_id IS NOT NULL THEN 1 ELSE 0 END) AS viraram_evento
        FROM fonte f LEFT JOIN documento d ON d.fonte_id = f.id
        GROUP BY f.id ORDER BY f.slug
        """
    ).fetchall()
    resultado = []
    for row in rows:
        total = row["total_documentos"] or 0
        vazios = row["vazios"] or 0
        resultado.append(
            SaudeFonteDB(
                slug=row["slug"],
                publisher=row["publisher"],
                tier=row["tier"],
                idioma=row["idioma"],
                ativa=bool(row["ativa"]),
                estado_descoberta=row["estado_descoberta"],
                regiao=row["regiao"],
                motivo_suspensao=row["motivo_suspensao"],
                ultimo_fetch=row["ultimo_fetch"],
                total_documentos=total,
                taxa_extracao_vazia=(vazios / total) if total else 0.0,
                passaram_tier0=row["passaram_tier0"] or 0,
                relevantes_tier1=row["relevantes_tier1"] or 0,
                viraram_evento=row["viraram_evento"] or 0,
            )
        )
    return resultado


def funil_geral(conn: sqlite3.Connection) -> dict[str, int]:
    doc = conn.execute(
        """
        SELECT COUNT(*) AS coletados,
          SUM(CASE WHEN tier0_passou = 1 THEN 1 ELSE 0 END) AS passaram_tier0,
          SUM(CASE WHEN tier1_relevante = 1 THEN 1 ELSE 0 END) AS relevantes_tier1,
          SUM(CASE WHEN evento_id IS NOT NULL THEN 1 ELSE 0 END) AS viraram_evento
        FROM documento
        """
    ).fetchone()
    eventos = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status_verificacao = 'ratificado' THEN 1 ELSE 0 END) AS ratificados "
        "FROM evento"
    ).fetchone()
    campanhas = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN status_verificacao = 'ratificado' THEN 1 ELSE 0 END) AS ratificadas "
        "FROM campanha"
    ).fetchone()
    return {
        "documentos_coletados": doc["coletados"] or 0,
        "passaram_tier0": doc["passaram_tier0"] or 0,
        "relevantes_tier1": doc["relevantes_tier1"] or 0,
        "viraram_evento": doc["viraram_evento"] or 0,
        "eventos_total": eventos["total"] or 0,
        "eventos_ratificados": eventos["ratificados"] or 0,
        "campanhas_total": campanhas["total"] or 0,
        "campanhas_ratificadas": campanhas["ratificadas"] or 0,
    }


@dataclass(frozen=True)
class CodificadorDB:
    id: str
    tipo: str
    rotulo: str


@dataclass(frozen=True)
class VereditoQADB:
    amostra_id: int
    rodada_id: int
    evento_id: int
    estrato: str
    peso: float
    resultado: str | None
    populacao_estrato: int | None
    tamanho_amostra_estrato: int | None
    proposta_valor: str | None
    valor_novo: str | None
    proposta_confianca: float | None
    idioma: str | None
    regiao: str | None
    fonte: str | None
    modelo: str | None
    prompt_versao: str | None
    json_valido: bool | None

    @property
    def correto(self) -> bool | None:
        if self.resultado == "correto":
            return True
        if self.resultado in {"incorreto", "parcial"}:
            return False
        return None


@dataclass(frozen=True)
class PopulacaoQADB:
    evento_id: int
    proposta_id: int
    proposta_valor: str
    proposta_confianca: float | None
    estrato: str
    idioma: str
    regiao: str
    fonte: str
    modelo: str
    prompt_versao: str | None
    schema_versao: str | None
    codebook_versao: str
    llm_call_id: int | None
    json_valido: bool | None
    criterios_dirigidos: tuple[str, ...]


def populacao_qa(conn: sqlite3.Connection) -> list[PopulacaoQADB]:
    """Fotografia das propostas globais elegíveis ao QA de categoria.

    O estrato probabilístico é único (categoria × região × idioma). Sinais de risco
    sobrepostos ficam em ``criterios_dirigidos`` e são deduplicados antes de formar a
    fila dirigida. A proposta é a linha exata de ``codificacao``; ``evento`` pode ser
    corrigido depois sem apagar o que foi avaliado.
    """
    rows = conn.execute(
        """
        WITH ultima_llm AS (
          SELECT c.id, c.evento_id, c.valor, c.confianca, c.codebook_versao,
                 c.llm_call_id, c.prompt_versao, c.schema_versao,
                 cd.rotulo AS modelo,
                 ROW_NUMBER() OVER (
                   PARTITION BY c.evento_id ORDER BY c.criado_em DESC, c.id DESC
                 ) AS ordem
          FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
          WHERE c.camada = 'A' AND cd.tipo = 'llm'
        ), divergencia AS (
          SELECT c.evento_id, COUNT(DISTINCT c.valor) AS n_valores
          FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
          WHERE c.camada = 'A' AND cd.tipo = 'llm'
          GROUP BY c.evento_id
        )
        SELECT e.id AS evento_id, l.id AS proposta_id, l.valor AS proposta_valor,
               l.confianca AS proposta_confianca, l.codebook_versao, l.modelo, dv.n_valores,
               COALESCE((SELECT d.idioma FROM documento d WHERE d.evento_id = e.id
                         AND d.idioma IS NOT NULL ORDER BY d.id LIMIT 1), 'sem-idioma') AS idioma,
               COALESCE((SELECT el.pais FROM evento_local el WHERE el.evento_id = e.id
                         ORDER BY el.pais LIMIT 1), 'sem-regiao') AS regiao,
               COALESCE((SELECT f.slug FROM documento d JOIN fonte f ON f.id = d.fonte_id
                         WHERE d.evento_id = e.id ORDER BY d.id LIMIT 1), 'sem-fonte') AS fonte,
               l.llm_call_id, l.prompt_versao, l.schema_versao, lc.json_valido,
               (SELECT COUNT(*) FROM documento d WHERE d.evento_id = e.id) AS n_documentos,
               (SELECT COUNT(DISTINCT el.pais) FROM evento_local el WHERE el.evento_id = e.id)
                 AS n_paises,
               (SELECT MIN(total_fonte) FROM (
                  SELECT COUNT(*) AS total_fonte FROM documento todos
                  WHERE todos.fonte_id IN (
                    SELECT d.fonte_id FROM documento d WHERE d.evento_id=e.id
                  )
                  GROUP BY todos.fonte_id
                )) AS menor_fonte,
               (SELECT COUNT(*) FROM codificacao_span cs
                WHERE cs.codificacao_id = l.id) AS n_evidencias
        FROM evento e JOIN ultima_llm l ON l.evento_id = e.id AND l.ordem = 1
        JOIN divergencia dv ON dv.evento_id = e.id
        LEFT JOIN llm_call lc ON lc.id = l.llm_call_id
        WHERE e.status_verificacao = 'proposto' AND e.vertical_foco = 0
        ORDER BY e.id
        """
    ).fetchall()
    frequencia_categoria: dict[str, int] = {}
    frequencia_idioma: dict[str, int] = {}
    frequencia_regiao: dict[str, int] = {}
    for row in rows:
        frequencia_categoria[row["proposta_valor"]] = (
            frequencia_categoria.get(row["proposta_valor"], 0) + 1
        )
        frequencia_idioma[row["idioma"]] = frequencia_idioma.get(row["idioma"], 0) + 1
        frequencia_regiao[row["regiao"]] = frequencia_regiao.get(row["regiao"], 0) + 1

    resultado: list[PopulacaoQADB] = []
    for row in rows:
        criterios: list[str] = []
        confianca = row["proposta_confianca"]
        if confianca is None or confianca < 0.65:
            criterios.append("baixa_confianca")
        if row["n_valores"] > 1:
            criterios.append("discordancia_modelos")
        if row["proposta_valor"] == "outro" or frequencia_categoria[row["proposta_valor"]] <= 5:
            criterios.append("categoria_rara_ou_outro")
        if frequencia_idioma[row["idioma"]] <= 5 or frequencia_regiao[row["regiao"]] <= 5:
            criterios.append("idioma_regiao_pouco_coberto")
        if row["menor_fonte"] is not None and row["menor_fonte"] <= 10:
            criterios.append("fonte_nova")
        if row["n_documentos"] <= 1 or row["n_evidencias"] <= 1:
            criterios.append("evidencia_unica")
        if row["n_paises"] >= 2 or row["n_documentos"] >= 3:
            criterios.append("alto_impacto")
        estrato = f"{row['proposta_valor']}|{row['regiao']}|{row['idioma']}"
        resultado.append(
            PopulacaoQADB(
                evento_id=row["evento_id"],
                proposta_id=row["proposta_id"],
                proposta_valor=row["proposta_valor"],
                proposta_confianca=row["proposta_confianca"],
                estrato=estrato,
                idioma=row["idioma"],
                regiao=row["regiao"],
                fonte=row["fonte"],
                modelo=row["modelo"],
                prompt_versao=row["prompt_versao"],
                schema_versao=row["schema_versao"],
                codebook_versao=row["codebook_versao"],
                llm_call_id=row["llm_call_id"],
                json_valido=(
                    None if row["json_valido"] is None else bool(row["json_valido"])
                ),
                criterios_dirigidos=tuple(criterios),
            )
        )
    return resultado


def criar_rodada_qa(
    conn: sqlite3.Connection,
    *,
    tipo: str,
    tarefa: str,
    populacao: list[PopulacaoQADB],
    itens: list[ItemSorteado],
    semente: int | None,
    politica_versao: str,
    criada_em: str,
    criada_por: str,
) -> int:
    """Persiste rodada e fotografia das unidades selecionadas.

    ``itens`` segue o contrato de ``sample.qa.ItemSorteado`` sem criar dependência do
    repositório para o módulo estatístico puro.
    """
    if tipo not in {"probabilistica", "dirigida"}:
        raise ValueError(f"tipo de rodada inválido: {tipo!r}")
    if tipo == "probabilistica" and semente is None:
        raise ValueError("rodada probabilística exige semente")
    por_evento = {p.evento_id: p for p in populacao}
    cursor = conn.execute(
        """
        INSERT INTO qa_rodada
          (tipo, tarefa, populacao_definicao, populacao_n, semente, politica_versao,
           tratamento_nao_resposta, criada_em, criada_por)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tipo,
            tarefa,
            json.dumps(
                {
                    "unidade": "proposta de categoria por evento",
                    "elegibilidade": (
                        "evento proposto, fora da vertical de foco, com codificacao LLM"
                    ),
                    "estrato": "categoria|regiao|idioma",
                },
                ensure_ascii=False,
            ),
            len(populacao),
            semente,
            politica_versao,
            (
                "Excluir não resposta da taxa, publicar pendência e não avaliáveis; "
                "não imputar acerto."
            ),
            criada_em,
            criada_por,
        ),
    )
    assert cursor.lastrowid is not None
    rodada_id = cursor.lastrowid
    for item in itens:
        evento_id = item.evento_id
        origem = por_evento[evento_id]
        probabilidade = item.probabilidade_inclusao
        peso = item.peso
        conn.execute(
            """
            INSERT INTO amostra_qa
              (rodada_id, evento_id, proposta_codificacao_id, llm_call_id, estrato,
               populacao_estrato, tamanho_amostra_estrato, probabilidade_inclusao, peso,
               criterios_dirigidos, proposta_valor, proposta_confianca, idioma, regiao,
               fonte, modelo, prompt_versao, schema_versao, codebook_versao, json_valido,
               sorteado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                rodada_id,
                evento_id,
                origem.proposta_id,
                origem.llm_call_id,
                item.estrato,
                item.populacao_estrato or None,
                item.tamanho_amostra_estrato or None,
                probabilidade or None,
                peso or None,
                json.dumps(origem.criterios_dirigidos, ensure_ascii=False),
                origem.proposta_valor,
                origem.proposta_confianca,
                origem.idioma,
                origem.regiao,
                origem.fonte,
                origem.modelo,
                origem.prompt_versao,
                origem.schema_versao,
                origem.codebook_versao,
                None if origem.json_valido is None else int(origem.json_valido),
                criada_em,
            ),
        )
    return rodada_id


def amostra_qa_vereditos(
    conn: sqlite3.Connection, *, rodada_id: int | None = None
) -> list[VereditoQADB]:
    """Itens de uma rodada probabilística, inclusive pendências e não resposta.

    Um conflito entre revisores só entra depois de adjudicado. Seleção dirigida é
    excluída por definição da taxa populacional. Sem ID, usa a rodada probabilística
    mais recente; rodadas diferentes nunca são somadas como se fossem uma população.
    """
    rows = conn.execute(
        """
        WITH ultimo AS (
          SELECT j.*,
                 ROW_NUMBER() OVER (
                   PARTITION BY j.amostra_id ORDER BY j.criado_em DESC, j.id DESC
                 ) AS ordem
          FROM qa_julgamento j
        )
        SELECT a.id AS amostra_id, a.rodada_id, a.evento_id, a.estrato, a.peso,
               a.populacao_estrato, a.tamanho_amostra_estrato, a.proposta_valor,
               COALESCE(ad.valor_novo, u.valor_novo) AS valor_novo,
               a.proposta_confianca, a.idioma, a.regiao, a.fonte, a.modelo,
               a.prompt_versao, a.json_valido,
               CASE WHEN ad.id IS NOT NULL THEN ad.resultado
                    WHEN a.estado = 'precisa_adjudicacao' THEN 'precisa_adjudicacao'
                    ELSE u.resultado END AS resultado
        FROM amostra_qa a JOIN qa_rodada r ON r.id = a.rodada_id
        LEFT JOIN ultimo u ON u.amostra_id = a.id AND u.ordem = 1
        LEFT JOIN qa_adjudicacao ad ON ad.amostra_id = a.id
        WHERE r.tipo = 'probabilistica'
          AND r.id = COALESCE(
            ?, (SELECT MAX(id) FROM qa_rodada WHERE tipo='probabilistica')
          )
        ORDER BY a.rodada_id, a.id
        """,
        (rodada_id,),
    ).fetchall()
    return [
        VereditoQADB(
            amostra_id=row["amostra_id"],
            rodada_id=row["rodada_id"],
            evento_id=row["evento_id"],
            estrato=row["estrato"],
            peso=float(row["peso"] or 0.0),
            resultado=row["resultado"],
            populacao_estrato=row["populacao_estrato"],
            tamanho_amostra_estrato=row["tamanho_amostra_estrato"],
            proposta_valor=row["proposta_valor"],
            valor_novo=row["valor_novo"],
            proposta_confianca=row["proposta_confianca"],
            idioma=row["idioma"],
            regiao=row["regiao"],
            fonte=row["fonte"],
            modelo=row["modelo"],
            prompt_versao=row["prompt_versao"],
            json_valido=None if row["json_valido"] is None else bool(row["json_valido"]),
        )
        for row in rows
    ]


@dataclass(frozen=True)
class RodadaQADB:
    id: int
    tipo: str
    tarefa: str
    populacao_n: int
    semente: int | None
    politica_versao: str
    criada_em: str
    selecionados: int
    revisados: int


def listar_rodadas_qa(conn: sqlite3.Connection) -> list[RodadaQADB]:
    rows = conn.execute(
        """
        SELECT r.id, r.tipo, r.tarefa, r.populacao_n, r.semente, r.politica_versao,
               r.criada_em, COUNT(a.id) AS selecionados,
               COUNT(a.id) FILTER (WHERE a.estado IN ('julgado','adjudicado')) AS revisados
        FROM qa_rodada r LEFT JOIN amostra_qa a ON a.rodada_id=r.id
        GROUP BY r.id ORDER BY r.id DESC
        """
    ).fetchall()
    return [
        RodadaQADB(
            id=row["id"], tipo=row["tipo"], tarefa=row["tarefa"],
            populacao_n=row["populacao_n"], semente=row["semente"],
            politica_versao=row["politica_versao"], criada_em=row["criada_em"],
            selecionados=row["selecionados"], revisados=row["revisados"],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class ItemFilaQADB:
    id: int
    rodada_id: int
    evento_id: int
    tarefa: str
    tipo_rodada: str
    estrato: str
    proposta_valor: str | None
    proposta_confianca: float | None
    criterios_dirigidos: tuple[str, ...]
    estado: str
    versao: int
    atribuido_a: str | None
    sorteado_em: str
    iniciado_em: str | None


def fila_qa(conn: sqlite3.Connection, *, limit: int | None = None) -> list[ItemFilaQADB]:
    sql = """
        SELECT a.id, a.rodada_id, a.evento_id, r.tarefa, r.tipo AS tipo_rodada,
               a.estrato, a.proposta_valor, a.proposta_confianca, a.criterios_dirigidos,
               a.estado, a.versao, a.atribuido_a, a.sorteado_em, a.iniciado_em
        FROM amostra_qa a JOIN qa_rodada r ON r.id = a.rodada_id
        WHERE a.estado IN ('pendente','em_revisao','precisa_adjudicacao')
        ORDER BY CASE a.estado WHEN 'precisa_adjudicacao' THEN 0 ELSE 1 END,
                 a.sorteado_em, a.id
    """
    params: tuple[int, ...] = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    rows = conn.execute(sql, params).fetchall()
    return [
        ItemFilaQADB(
            id=row["id"], rodada_id=row["rodada_id"], evento_id=row["evento_id"],
            tarefa=row["tarefa"], tipo_rodada=row["tipo_rodada"], estrato=row["estrato"],
            proposta_valor=row["proposta_valor"],
            proposta_confianca=row["proposta_confianca"],
            criterios_dirigidos=tuple(json.loads(row["criterios_dirigidos"])),
            estado=row["estado"], versao=row["versao"], atribuido_a=row["atribuido_a"],
            sorteado_em=row["sorteado_em"], iniciado_em=row["iniciado_em"],
        )
        for row in rows
    ]


def item_qa_do_evento(
    conn: sqlite3.Connection, evento_id: int, *, revisor_id: str
) -> ItemFilaQADB | None:
    itens = [
        item
        for item in fila_qa(conn)
        if item.evento_id == evento_id
        and (
            item.atribuido_a is None
            or item.atribuido_a == revisor_id
            or item.estado == "precisa_adjudicacao"
        )
    ]
    return itens[0] if itens else None


class ConflitoVersaoQA(Exception):
    pass


TIPOS_FEEDBACK_QA = frozenset(
    {
        "nao_acao_sindical", "categoria_errada", "data_inicio_errada", "data_fim_errada",
        "pais_regiao_ausente_incorreto", "ator_alvo_incorreto", "evidencia_ausente",
        "evidencia_fraca", "evidencia_deslocada", "documento_duplicado", "evento_duplicado",
        "evento_deveria_agregado", "vinculo_campanha_correto",
        "vinculo_campanha_incorreto", "caso_ambiguo", "codebook_insuficiente",
    }
)


def registrar_feedback_correcao(
    conn: sqlite3.Connection,
    *,
    evento_id: int,
    autor_id: str,
    tarefa: str,
    tipos_erro: list[str],
    valor_anterior: str | None,
    valor_novo: str | None,
    criado_em: str,
    codebook_versao: str,
    amostra_id: int | None = None,
    julgamento_id: int | None = None,
) -> None:
    invalidos = set(tipos_erro) - TIPOS_FEEDBACK_QA
    if invalidos:
        raise ValueError(f"tipos de feedback desconhecidos: {sorted(invalidos)}")
    if amostra_id is not None:
        # O feedback descreve a saída efetivamente sorteada. Uma nova execução pode
        # ter criado outra proposta para o mesmo evento entre sorteio e revisão.
        proposta = conn.execute(
            """
            SELECT proposta_codificacao_id AS id, modelo, prompt_versao, schema_versao
            FROM amostra_qa WHERE id=? AND evento_id=?
            """,
            (amostra_id, evento_id),
        ).fetchone()
    else:
        proposta = conn.execute(
            """
            SELECT c.id, cd.rotulo AS modelo, c.prompt_versao, c.schema_versao
            FROM codificacao c JOIN codificador cd ON cd.id=c.codificador_id
            WHERE c.evento_id=? AND c.camada='A' AND cd.tipo='llm'
            ORDER BY c.criado_em DESC, c.id DESC LIMIT 1
            """,
            (evento_id,),
        ).fetchone()
    for tipo_erro in dict.fromkeys(tipos_erro):
        conn.execute(
            """
            INSERT INTO feedback_correcao
              (evento_id, amostra_id, julgamento_id, proposta_codificacao_id, tarefa,
               tipo_erro, valor_anterior, valor_novo, autor_id, criado_em, modelo_versao,
               prompt_versao, schema_versao, codebook_versao)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                evento_id, amostra_id, julgamento_id,
                None if proposta is None else proposta["id"], tarefa, tipo_erro,
                valor_anterior, valor_novo, autor_id, criado_em,
                None if proposta is None else proposta["modelo"],
                None if proposta is None else proposta["prompt_versao"],
                None if proposta is None else proposta["schema_versao"], codebook_versao,
            ),
        )


def registrar_julgamento_qa(
    conn: sqlite3.Connection,
    *,
    amostra_id: int,
    revisor_id: str,
    versao_esperada: int,
    resultado: str,
    valor_novo: str | None,
    nota: str | None,
    motivo_nao_resposta: str | None,
    codebook_versao: str,
    criado_em: str,
    duracao_segundos: int | None,
    tipos_erro: list[str],
) -> int:
    permitidos = {"correto", "incorreto", "parcial", "abstencao", "nao_avaliavel"}
    if resultado not in permitidos:
        raise ValueError(f"resultado de QA inválido: {resultado!r}")
    item = conn.execute(
        "SELECT * FROM amostra_qa WHERE id = ?", (amostra_id,)
    ).fetchone()
    if item is None:
        raise ValueError(f"item de QA inexistente: {amostra_id}")
    if item["atribuido_a"] is not None and item["atribuido_a"] != revisor_id:
        raise ConflitoVersaoQA("item atribuído a outro revisor")

    if motivo_nao_resposta == "precisa_adjudicacao":
        proximo_estado = "precisa_adjudicacao"
    elif resultado in {"abstencao", "nao_avaliavel"}:
        proximo_estado = "nao_avaliavel"
    else:
        proximo_estado = "julgado"
    cursor = conn.execute(
        """
        UPDATE amostra_qa
        SET estado = ?, atribuido_a = COALESCE(atribuido_a, ?), revisado_em = ?, versao = versao + 1
        WHERE id = ? AND versao = ?
        """,
        (proximo_estado, revisor_id, criado_em, amostra_id, versao_esperada),
    )
    if cursor.rowcount != 1:
        raise ConflitoVersaoQA("o item de QA foi alterado por outra sessão")
    julgamento = conn.execute(
        """
        INSERT INTO qa_julgamento
          (amostra_id, revisor_id, resultado, motivo_nao_resposta, valor_anterior,
           valor_novo, nota, codebook_versao, criado_em, duracao_segundos, versao_item)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            amostra_id, revisor_id, resultado, motivo_nao_resposta, item["proposta_valor"],
            valor_novo, nota, codebook_versao, criado_em, duracao_segundos, versao_esperada,
        ),
    )
    assert julgamento.lastrowid is not None
    if tipos_erro:
        registrar_feedback_correcao(
            conn, evento_id=item["evento_id"], autor_id=revisor_id,
            tarefa="categoria_repertorio", tipos_erro=tipos_erro,
            valor_anterior=item["proposta_valor"], valor_novo=valor_novo,
            criado_em=criado_em, codebook_versao=codebook_versao,
            amostra_id=amostra_id, julgamento_id=julgamento.lastrowid,
        )
    divergencias = conn.execute(
        """
        SELECT COUNT(DISTINCT resultado || '|' || COALESCE(valor_novo, '')) AS n
        FROM qa_julgamento
        WHERE amostra_id=? AND resultado IN ('correto','incorreto','parcial')
        """,
        (amostra_id,),
    ).fetchone()["n"]
    if divergencias > 1:
        conn.execute(
            "UPDATE amostra_qa SET estado='precisa_adjudicacao' WHERE id=?",
            (amostra_id,),
        )
    return julgamento.lastrowid


def atribuir_item_qa(
    conn: sqlite3.Connection,
    *,
    amostra_id: int,
    revisor_id: str,
    versao_esperada: int,
    iniciado_em: str,
) -> int:
    """Atribui/reabre item com lock otimista, inclusive para segunda revisão."""
    cursor = conn.execute(
        """
        UPDATE amostra_qa
        SET atribuido_a=?, iniciado_em=?, estado='em_revisao', versao=versao+1
        WHERE id=? AND versao=? AND estado<>'adjudicado'
        """,
        (revisor_id, iniciado_em, amostra_id, versao_esperada),
    )
    if cursor.rowcount != 1:
        raise ConflitoVersaoQA("o item de QA foi alterado ou já adjudicado")
    return versao_esperada + 1


def adjudicar_item_qa(
    conn: sqlite3.Connection,
    *,
    amostra_id: int,
    adjudicador_id: str,
    versao_esperada: int,
    resultado: str,
    valor_novo: str | None,
    nota: str | None,
    codebook_versao: str,
    criada_em: str,
) -> int:
    if resultado not in {"correto", "incorreto", "parcial"}:
        raise ValueError("adjudicação exige resultado avaliável")
    julgamentos = [
        row["id"]
        for row in conn.execute(
            "SELECT id FROM qa_julgamento WHERE amostra_id=? ORDER BY id", (amostra_id,)
        )
    ]
    if not julgamentos:
        raise ValueError("não há julgamentos para adjudicar")
    cursor = conn.execute(
        """
        UPDATE amostra_qa
        SET estado='adjudicado', atribuido_a=?, revisado_em=?, versao=versao+1
        WHERE id=? AND versao=? AND estado='precisa_adjudicacao'
        """,
        (adjudicador_id, criada_em, amostra_id, versao_esperada),
    )
    if cursor.rowcount != 1:
        raise ConflitoVersaoQA("o item não aguarda adjudicação ou mudou de versão")
    adjudicacao = conn.execute(
        """
        INSERT INTO qa_adjudicacao
          (amostra_id, adjudicador_id, resultado, valor_novo, julgamentos_origem,
           nota, codebook_versao, criada_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            amostra_id, adjudicador_id, resultado, valor_novo,
            json.dumps(julgamentos), nota, codebook_versao, criada_em,
        ),
    )
    assert adjudicacao.lastrowid is not None
    return adjudicacao.lastrowid


def inserir_amostra_qa(
    conn: sqlite3.Connection, *, evento_id: int, estrato: str, peso: float, sorteado_em: str
) -> None:
    """Compatibilidade para consumidores antigos: cria uma rodada explícita unitária."""
    populacao = populacao_qa(conn)
    origem = next((p for p in populacao if p.evento_id == evento_id), None)
    if origem is None:
        raise ValueError("evento não pertence à população de QA atual")
    criar_rodada_qa(
        conn, tipo="probabilistica", tarefa="categoria_repertorio", populacao=populacao,
        itens=[ItemSorteado(evento_id=evento_id, estrato=estrato, peso=peso,
                            probabilidade_inclusao=1.0 / peso, proposta_id=origem.proposta_id)],
        semente=0, politica_versao="compatibilidade", criada_em=sorteado_em,
        criada_por="sistema:compatibilidade",
    )


def registrar_veredito_qa(
    conn: sqlite3.Connection,
    evento_id: int,
    *,
    veredito: str,
    revisado_em: str,
    nota: str | None = None,
) -> None:
    """Compatibilidade: registra no item pendente mais recente do evento."""
    item = conn.execute(
        "SELECT id, versao FROM amostra_qa WHERE evento_id=? AND estado='pendente' "
        "ORDER BY id DESC LIMIT 1", (evento_id,)
    ).fetchone()
    if item is None:
        raise ValueError("evento não tem item de QA pendente")
    registrar_julgamento_qa(
        conn, amostra_id=item["id"], revisor_id="sistema:migracao-011",
        versao_esperada=item["versao"], resultado=veredito, valor_novo=None,
        nota=nota, motivo_nao_resposta=None, codebook_versao="desconhecida",
        criado_em=revisado_em, duracao_segundos=None, tipos_erro=[],
    )


@dataclass(frozen=True)
class SaudeFilaQADB:
    pendentes: int
    pendentes_mais_7d: int
    pendentes_mais_30d: int
    chegadas_7d: int
    conclusoes_7d: int
    mediana_segundos: float | None
    p95_segundos: float | None
    minutos_por_decisao_util: float | None


def saude_fila_qa(conn: sqlite3.Connection, *, agora: str) -> SaudeFilaQADB:
    row = conn.execute(
        """
        SELECT COUNT(*) FILTER (WHERE estado IN
                 ('pendente','em_revisao','precisa_adjudicacao')) AS pendentes,
               COUNT(*) FILTER (WHERE estado IN
                 ('pendente','em_revisao','precisa_adjudicacao')
                 AND julianday(?) - julianday(sorteado_em) >= 7) AS mais_7d,
               COUNT(*) FILTER (WHERE estado IN
                 ('pendente','em_revisao','precisa_adjudicacao')
                 AND julianday(?) - julianday(sorteado_em) >= 30) AS mais_30d,
               COUNT(*) FILTER (WHERE julianday(?) - julianday(sorteado_em) < 7) AS chegadas_7d,
               COUNT(*) FILTER (WHERE revisado_em IS NOT NULL
                 AND julianday(?) - julianday(revisado_em) < 7) AS conclusoes_7d
        FROM amostra_qa
        """,
        (agora, agora, agora, agora),
    ).fetchone()
    duracoes = [
        float(r["duracao_segundos"])
        for r in conn.execute(
            "SELECT duracao_segundos FROM qa_julgamento WHERE duracao_segundos IS NOT NULL "
            "ORDER BY duracao_segundos"
        )
    ]

    def _percentil(p: float) -> float | None:
        if not duracoes:
            return None
        posicao = (len(duracoes) - 1) * p
        inferior = int(posicao)
        superior = min(inferior + 1, len(duracoes) - 1)
        fracao = posicao - inferior
        return duracoes[inferior] * (1 - fracao) + duracoes[superior] * fracao

    uteis = [
        float(r["duracao_segundos"])
        for r in conn.execute(
            "SELECT duracao_segundos FROM qa_julgamento "
            "WHERE resultado IN ('correto','incorreto','parcial') AND duracao_segundos IS NOT NULL"
        )
    ]
    return SaudeFilaQADB(
        pendentes=int(row["pendentes"] or 0),
        pendentes_mais_7d=int(row["mais_7d"] or 0),
        pendentes_mais_30d=int(row["mais_30d"] or 0),
        chegadas_7d=int(row["chegadas_7d"] or 0),
        conclusoes_7d=int(row["conclusoes_7d"] or 0),
        mediana_segundos=_percentil(0.5),
        p95_segundos=_percentil(0.95),
        minutos_por_decisao_util=(sum(uteis) / len(uteis) / 60 if uteis else None),
    )


@dataclass(frozen=True)
class ExemploFeedbackQADB:
    evento_id: int
    tipo_erro: str
    tarefa: str
    valor_anterior: str | None
    valor_novo: str | None
    criado_em: str


def exemplos_feedback(
    conn: sqlite3.Connection, *, limit: int = 25, tipo_erro: str | None = None
) -> list[ExemploFeedbackQADB]:
    rows = conn.execute(
        """
        SELECT evento_id, tipo_erro, tarefa, valor_anterior, valor_novo, criado_em
        FROM feedback_correcao
        WHERE (? IS NULL OR tipo_erro = ?)
        ORDER BY criado_em DESC, id DESC LIMIT ?
        """,
        (tipo_erro, tipo_erro, limit),
    ).fetchall()
    return [
        ExemploFeedbackQADB(
            evento_id=row["evento_id"], tipo_erro=row["tipo_erro"], tarefa=row["tarefa"],
            valor_anterior=row["valor_anterior"], valor_novo=row["valor_novo"],
            criado_em=row["criado_em"],
        )
        for row in rows
    ]


def contagem_taxonomia_feedback(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    rows = conn.execute(
        "SELECT tipo_erro, COUNT(*) AS n FROM feedback_correcao "
        "GROUP BY tipo_erro ORDER BY n DESC, tipo_erro"
    ).fetchall()
    return [(row["tipo_erro"], row["n"]) for row in rows]


def listar_codificadores(conn: sqlite3.Connection) -> list[CodificadorDB]:
    rows = conn.execute("SELECT id, tipo, rotulo FROM codificador ORDER BY tipo, id").fetchall()
    return [CodificadorDB(id=row["id"], tipo=row["tipo"], rotulo=row["rotulo"]) for row in rows]


# ═══════════ UI sem terminal — painel Início, orçamento, motor de trabalhos ═══════════
# Fase 4/7 do plano de UI web. Nada aqui recalcula uma métrica que já existe em outro
# lugar (funil_geral, saude_fontes) — só cobre o que faltava: histórico de execuções
# com custo, gasto do mês corrente e backlog pendente por estágio.


@dataclass(frozen=True)
class RunDB:
    id: int
    comando: str
    iniciado_em: str
    concluido_em: str | None
    status: str
    custo_usd: float
    tentativa: int
    retry_de_run_id: int | None
    ultimo_estagio: str | None


def ultimos_runs(conn: sqlite3.Connection, *, limit: int = 10) -> list[RunDB]:
    rows = conn.execute(
        """
        SELECT r.id, r.comando, r.iniciado_em, r.concluido_em, r.status,
          r.tentativa, r.retry_de_run_id, r.ultimo_estagio,
          COALESCE((SELECT SUM(custo_usd) FROM llm_call WHERE run_id = r.id), 0.0) AS custo_usd
        FROM run r ORDER BY r.iniciado_em DESC LIMIT ?
        """,
        (limit,),
    ).fetchall()
    return [
        RunDB(
            id=row["id"],
            comando=row["comando"],
            iniciado_em=row["iniciado_em"],
            concluido_em=row["concluido_em"],
            status=row["status"],
            custo_usd=row["custo_usd"],
            tentativa=row["tentativa"],
            retry_de_run_id=row["retry_de_run_id"],
            ultimo_estagio=row["ultimo_estagio"],
        )
        for row in rows
    ]


def gasto_mes_atual(conn: sqlite3.Connection) -> float:
    """`criado_em` é sempre `datetime.now(UTC).isoformat()` (llm/audit.py) — o prefixo
    de 7 caracteres ('2026-08') ordena e compara como string sem precisar de
    `strftime` sobre a coluna inteira."""
    row = conn.execute(
        "SELECT COALESCE(SUM(custo_usd), 0.0) AS total FROM llm_call "
        "WHERE substr(criado_em, 1, 7) = strftime('%Y-%m', 'now')"
    ).fetchone()
    return float(row["total"])


def custo_medio_por_chamada(
    conn: sqlite3.Connection, *, tier: int, ultimas_n: int = 50
) -> float | None:
    """Média real das últimas N chamadas bem-sucedidas desse tier — base da estimativa
    de custo pré-execução. `None` quando o tier nunca rodou (sem histórico para média)."""
    row = conn.execute(
        """
        SELECT AVG(custo_usd) AS media FROM (
          SELECT custo_usd FROM llm_call
          WHERE tier = ? AND json_valido = 1 AND custo_usd IS NOT NULL
          ORDER BY criado_em DESC LIMIT ?
        )
        """,
        (tier, ultimas_n),
    ).fetchone()
    return float(row["media"]) if row["media"] is not None else None


def contagem_fila(conn: sqlite3.Connection) -> int:
    """Total de eventos + campanhas em status 'proposto' — só a contagem, sem o join
    completo que `fila_eventos`/`fila_campanhas` fazem para calcular prioridade. Usado
    pelo emblema da barra lateral (renderiza em toda página, então precisa ser barato)."""
    eventos = conn.execute(
        "SELECT COUNT(*) AS n FROM evento WHERE status_verificacao = 'proposto'"
    ).fetchone()
    campanhas = conn.execute(
        "SELECT COUNT(*) AS n FROM campanha WHERE status_verificacao = 'proposto'"
    ).fetchone()
    return int(eventos["n"]) + int(campanhas["n"])


@dataclass(frozen=True)
class PendentesDB:
    tier0: int
    tier1: int
    tier2: int
    pra_b: int
    pra_c: int


def contagens_pendentes(conn: sqlite3.Connection) -> PendentesDB:
    def _n(sql: str) -> int:
        row = conn.execute(sql).fetchone()  # noqa: S608 — sql é literal fixo abaixo, não input
        return int(row["n"])

    return PendentesDB(
        tier0=_n("SELECT COUNT(*) AS n FROM documento WHERE tier0_passou IS NULL"),
        tier1=_n(
            "SELECT COUNT(*) AS n FROM documento "
            "WHERE tier0_passou = 1 AND tier1_relevante IS NULL"
        ),
        tier2=_n(
            "SELECT COUNT(*) AS n FROM documento "
            "WHERE tier1_relevante = 1 AND evento_id IS NULL"
        ),
        pra_b=_n(
            "SELECT COUNT(*) AS n FROM evento e WHERE e.status_verificacao IN "
            "('proposto','ratificado') AND EXISTS "
            "(SELECT 1 FROM documento d WHERE d.evento_id = e.id AND d.texto IS NOT NULL) "
            "AND NOT EXISTS (SELECT 1 FROM avaliacao_pra ap WHERE ap.evento_id = e.id "
            "AND ap.camada = 'B' AND ap.codificador_id LIKE 'pipeline:%') "
            "AND NOT EXISTS (SELECT 1 FROM codificacao c WHERE c.evento_id = e.id "
            "AND c.camada = 'B' AND c.codificador_id LIKE 'pipeline:%')"
        ),
        pra_c=_n(
            "SELECT COUNT(*) AS n FROM campanha c WHERE c.status_verificacao IN "
            "('proposto','ratificado') AND NOT EXISTS "
            "(SELECT 1 FROM avaliacao_pra ap WHERE ap.campanha_id = c.id AND ap.camada = 'C' "
            "AND ap.codificador_id LIKE 'pipeline:%') AND NOT EXISTS "
            "(SELECT 1 FROM codificacao cod WHERE cod.campanha_id = c.id AND cod.camada = 'C' "
            "AND cod.codificador_id LIKE 'pipeline:%')"
        ),
    )


def matriz_codificacoes(
    conn: sqlite3.Connection, *, camada: str, unidade: str
) -> dict[int, dict[str, list[str]]]:
    """Insumo para coding/agreement.py: `{unidade_id: {codificador_id: [valores]}}`.

    `unidade` é `'evento'` (Camadas A/B) ou `'campanha'` (Camada C) — nunca vem de
    input externo, então a interpolação da coluna abaixo é segura."""
    coluna = "evento_id" if unidade == "evento" else "campanha_id"
    rows = conn.execute(
        f"SELECT {coluna} AS unidade_id, codificador_id, valor FROM codificacao "  # noqa: S608
        f"WHERE camada = ? AND {coluna} IS NOT NULL AND estado = 'presente'",
        (camada,),
    ).fetchall()
    resultado: dict[int, dict[str, list[str]]] = {}
    for row in rows:
        por_codificador = resultado.setdefault(row["unidade_id"], {})
        por_codificador.setdefault(row["codificador_id"], []).append(row["valor"])
    return resultado


# ═══════════════════════════════════ Calibração ═══════════════════════════════════
# Passo 2 do laço de aprendizado: transformar ratificação humana em confiança calibrada.
# `sort/calibration.py` existe desde o M2.7 sem nada que o alimentasse — estas três
# funções são a ponte entre `codificacao` (o que o revisor decidiu) e o roteamento.


def pares_calibracao_repertorio(conn: sqlite3.Connection) -> list[tuple[float, bool]]:
    """Pares `(confiança crua, o modelo acertou?)` para calibrar a confiança de categoria.

    A fonte é `codificacao`, NÃO `evento.tipo_repertorio` — e essa escolha é o que faz a
    função existir. `ratificar_evento` SOBRESCREVE `evento.tipo_repertorio` com o rótulo
    corrigido, então a proposta original do modelo já não está lá; ela sobrevive na linha
    de `codificacao` do codificador `llm`, que é exatamente o efeito da decisão travada
    nº 4 ("`Codificacao` é tabela, não coluna"). Como bônus, o mesmo SQL serve ao caminho
    de rotina (Tier 2) e ao de descoberta (Sorter), que gravam na mesma tabela.

    Só eventos `ratificado`. Um evento `rejeitado` significa "isto não é um evento
    válido" — comparar o rótulo de categoria nele mediria concordância sobre uma
    pergunta que o revisor respondeu "nenhuma das anteriores".

    `ROW_NUMBER` para pegar a ÚLTIMA codificação de cada lado: um evento pode ter várias
    (recodificação, dois codificadores, reprocessamento). Sem isso o join multiplicaria
    as combinações e um evento recodificado três vezes pesaria nove na calibração.
    """
    rows = conn.execute(
        """
        WITH ultima_llm AS (
          SELECT c.evento_id, c.valor, c.confianca,
                 ROW_NUMBER() OVER (
                   PARTITION BY c.evento_id ORDER BY c.criado_em DESC, c.id DESC
                 ) AS n
          FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
          WHERE c.camada = 'A' AND cd.tipo = 'llm' AND c.confianca IS NOT NULL
        ),
        ultima_humana AS (
          SELECT c.evento_id, c.valor,
                 ROW_NUMBER() OVER (
                   PARTITION BY c.evento_id ORDER BY c.criado_em DESC, c.id DESC
                 ) AS n
          FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
          WHERE c.camada = 'A' AND cd.tipo = 'humano'
        )
        SELECT l.confianca AS confianca, (l.valor = h.valor) AS acertou
        FROM evento e
        JOIN ultima_llm    l ON l.evento_id = e.id AND l.n = 1
        JOIN ultima_humana h ON h.evento_id = e.id AND h.n = 1
        WHERE e.status_verificacao = 'ratificado'
        ORDER BY e.id
        """
    ).fetchall()
    return [(float(row["confianca"]), bool(row["acertou"])) for row in rows]


def salvar_calibracao(
    conn: sqlite3.Connection,
    *,
    alvo: str,
    xs: list[float],
    ys: list[float],
    n_treino: int,
    ece: float,
    treinada_em: str,
) -> None:
    """Uma linha por alvo; retreinar substitui. A calibração é derivada de `codificacao`
    e sempre reconstruível, então não há histórico a preservar aqui — o que precisa ser
    auditável é `n_treino`/`ece`, que vão gravados junto."""
    conn.execute(
        """
        INSERT INTO calibracao (alvo, xs, ys, n_treino, ece, treinada_em)
        VALUES (:alvo, :xs, :ys, :n_treino, :ece, :treinada_em)
        ON CONFLICT (alvo) DO UPDATE SET
          xs = excluded.xs, ys = excluded.ys, n_treino = excluded.n_treino,
          ece = excluded.ece, treinada_em = excluded.treinada_em
        """,
        {
            "alvo": alvo,
            "xs": json.dumps(xs),
            "ys": json.dumps(ys),
            "n_treino": n_treino,
            "ece": ece,
            "treinada_em": treinada_em,
        },
    )


@dataclass(frozen=True)
class CalibracaoDB:
    alvo: str
    xs: tuple[float, ...]
    ys: tuple[float, ...]
    n_treino: int
    ece: float
    treinada_em: str


def carregar_calibracao(conn: sqlite3.Connection, alvo: str) -> CalibracaoDB | None:
    row = conn.execute(
        "SELECT alvo, xs, ys, n_treino, ece, treinada_em FROM calibracao WHERE alvo = ?",
        (alvo,),
    ).fetchone()
    if row is None:
        return None
    return CalibracaoDB(
        alvo=row["alvo"],
        xs=tuple(float(v) for v in json.loads(row["xs"])),
        ys=tuple(float(v) for v in json.loads(row["ys"])),
        n_treino=row["n_treino"],
        ece=row["ece"],
        treinada_em=row["treinada_em"],
    )


@dataclass(frozen=True)
class ParCalibracaoEscopoDB:
    evento_id: int
    confianca: float
    acertou: bool
    modelo_versao: str
    prompt_versao: str
    schema_versao: str
    codebook_versao: str


def pares_calibracao_repertorio_versionados(
    conn: sqlite3.Connection,
) -> list[ParCalibracaoEscopoDB]:
    """Pares com o escopo completo exigido pelo gate M3.5."""
    rows = conn.execute(
        """
        WITH ultima_llm AS (
          SELECT c.evento_id, c.valor, c.confianca, c.codebook_versao,
                 c.prompt_versao, c.schema_versao,
                 cd.rotulo AS modelo_versao,
                 ROW_NUMBER() OVER (
                   PARTITION BY c.evento_id ORDER BY c.criado_em DESC, c.id DESC
                 ) AS ordem
          FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
          WHERE c.camada = 'A' AND cd.tipo = 'llm' AND c.confianca IS NOT NULL
        ), ultima_humana AS (
          SELECT c.evento_id, c.valor,
                 ROW_NUMBER() OVER (
                   PARTITION BY c.evento_id ORDER BY c.criado_em DESC, c.id DESC
                 ) AS ordem
          FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
          WHERE c.camada = 'A' AND cd.tipo = 'humano'
        )
        SELECT e.id AS evento_id, l.confianca, (l.valor = h.valor) AS acertou,
               l.modelo_versao, l.codebook_versao,
               COALESCE(l.prompt_versao, 'desconhecida') AS prompt_versao,
               COALESCE(l.schema_versao, 'desconhecida') AS schema_versao
        FROM evento e
        JOIN ultima_llm l ON l.evento_id=e.id AND l.ordem=1
        JOIN ultima_humana h ON h.evento_id=e.id AND h.ordem=1
        WHERE e.status_verificacao='ratificado'
        ORDER BY e.id
        """
    ).fetchall()
    return [
        ParCalibracaoEscopoDB(
            evento_id=row["evento_id"], confianca=float(row["confianca"]),
            acertou=bool(row["acertou"]), modelo_versao=row["modelo_versao"],
            prompt_versao=row["prompt_versao"], schema_versao=row["schema_versao"],
            codebook_versao=row["codebook_versao"],
        )
        for row in rows
    ]


@dataclass(frozen=True)
class CalibracaoVersionadaDB:
    id: int
    alvo: str
    dataset_versao: str
    modelo_versao: str
    prompt_versao: str
    schema_versao: str
    codebook_versao: str
    xs: tuple[float, ...]
    ys: tuple[float, ...]
    n_treino: int
    n_validacao: int
    brier_bruto: float | None
    brier_calibrado: float | None
    ece_bruto: float | None
    ece_calibrado: float | None
    estado: str
    criada_em: str


def salvar_calibracao_versionada(
    conn: sqlite3.Connection,
    *,
    alvo: str,
    dataset_versao: str,
    modelo_versao: str,
    prompt_versao: str,
    schema_versao: str,
    codebook_versao: str,
    xs: list[float],
    ys: list[float],
    n_treino: int,
    n_validacao: int,
    brier_bruto: float,
    brier_calibrado: float,
    ece_bruto: float,
    ece_calibrado: float,
    aprovada: bool,
    criada_em: str,
) -> int:
    """Insere artefato imutável e ativa somente uma versão aprovada."""
    existente = conn.execute(
        """
        SELECT id, estado FROM calibracao_versao
        WHERE alvo=? AND dataset_versao=? AND modelo_versao=? AND prompt_versao=?
          AND schema_versao=? AND codebook_versao=?
        """,
        (
            alvo, dataset_versao, modelo_versao, prompt_versao,
            schema_versao, codebook_versao,
        ),
    ).fetchone()
    estado_esperado = "aprovada" if aprovada else "reprovada"
    if existente is not None:
        if existente["estado"] != estado_esperado:
            raise ValueError("o mesmo dataset/escopo já foi registrado com outro resultado")
        calibracao_id = int(existente["id"])
        if aprovada:
            conn.execute(
                """
                INSERT INTO calibracao_ativa
                  (alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao,
                   calibracao_id, ativada_em)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao)
                DO UPDATE SET calibracao_id=excluded.calibracao_id,
                              ativada_em=excluded.ativada_em
                """,
                (
                    alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao,
                    calibracao_id, criada_em,
                ),
            )
        return calibracao_id
    cursor = conn.execute(
        """
        INSERT INTO calibracao_versao
          (alvo, dataset_versao, modelo_versao, prompt_versao, schema_versao,
           codebook_versao, xs, ys, n_treino, n_validacao, brier_bruto,
           brier_calibrado, ece_bruto, ece_calibrado, estado, criada_em)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            alvo, dataset_versao, modelo_versao, prompt_versao, schema_versao,
            codebook_versao, json.dumps(xs), json.dumps(ys), n_treino, n_validacao,
            brier_bruto, brier_calibrado, ece_bruto, ece_calibrado,
            "aprovada" if aprovada else "reprovada", criada_em,
        ),
    )
    assert cursor.lastrowid is not None
    calibracao_id = cursor.lastrowid
    if aprovada:
        conn.execute(
            """
            INSERT INTO calibracao_ativa
              (alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao,
               calibracao_id, ativada_em)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao)
            DO UPDATE SET calibracao_id=excluded.calibracao_id, ativada_em=excluded.ativada_em
            """,
            (
                alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao,
                calibracao_id, criada_em,
            ),
        )
    return calibracao_id


def carregar_calibracao_aprovada(
    conn: sqlite3.Connection,
    *,
    alvo: str,
    modelo_versao: str,
    prompt_versao: str,
    schema_versao: str,
    codebook_versao: str,
) -> CalibracaoVersionadaDB | None:
    row = conn.execute(
        """
        SELECT cv.* FROM calibracao_ativa ca
        JOIN calibracao_versao cv ON cv.id=ca.calibracao_id
        WHERE ca.alvo=? AND ca.modelo_versao=? AND ca.prompt_versao=?
          AND ca.schema_versao=? AND ca.codebook_versao=? AND cv.estado='aprovada'
        """,
        (alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao),
    ).fetchone()
    if row is None:
        return None
    return CalibracaoVersionadaDB(
        id=row["id"], alvo=row["alvo"], dataset_versao=row["dataset_versao"],
        modelo_versao=row["modelo_versao"], prompt_versao=row["prompt_versao"],
        schema_versao=row["schema_versao"], codebook_versao=row["codebook_versao"],
        xs=tuple(float(v) for v in json.loads(row["xs"])),
        ys=tuple(float(v) for v in json.loads(row["ys"])),
        n_treino=row["n_treino"], n_validacao=row["n_validacao"],
        brier_bruto=row["brier_bruto"], brier_calibrado=row["brier_calibrado"],
        ece_bruto=row["ece_bruto"], ece_calibrado=row["ece_calibrado"],
        estado=row["estado"], criada_em=row["criada_em"],
    )


def listar_calibracoes_versionadas(conn: sqlite3.Connection) -> list[CalibracaoVersionadaDB]:
    rows = conn.execute(
        "SELECT * FROM calibracao_versao ORDER BY criada_em DESC, id DESC"
    ).fetchall()
    resultado: list[CalibracaoVersionadaDB] = []
    for row in rows:
        resultado.append(
            CalibracaoVersionadaDB(
                id=row["id"], alvo=row["alvo"], dataset_versao=row["dataset_versao"],
                modelo_versao=row["modelo_versao"], prompt_versao=row["prompt_versao"],
                schema_versao=row["schema_versao"], codebook_versao=row["codebook_versao"],
                xs=tuple(float(v) for v in json.loads(row["xs"])),
                ys=tuple(float(v) for v in json.loads(row["ys"])),
                n_treino=row["n_treino"], n_validacao=row["n_validacao"],
                brier_bruto=row["brier_bruto"], brier_calibrado=row["brier_calibrado"],
                ece_bruto=row["ece_bruto"], ece_calibrado=row["ece_calibrado"],
                estado=row["estado"], criada_em=row["criada_em"],
            )
        )
    return resultado
