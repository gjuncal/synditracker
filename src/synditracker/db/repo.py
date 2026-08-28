"""Funções de acesso ao banco. Sem ORM — o schema é o contrato, não uma classe Python."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

import numpy as np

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
                            plano)
        VALUES (:slug, :url, :publisher, :idioma, :tier, :nivel, :pais, :cadencia_h, :ativa,
                COALESCE(:plano, '{}'))
        ON CONFLICT(slug) DO UPDATE SET
          url = excluded.url,
          publisher = excluded.publisher,
          idioma = excluded.idioma,
          tier = excluded.tier,
          nivel = excluded.nivel,
          pais = excluded.pais,
          cadencia_h = excluded.cadencia_h,
          ativa = excluded.ativa,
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
        INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h, ativa)
        VALUES (:slug, :url, :publisher, 'und', 4, 168, 0)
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
          (run_id, iniciada_em, orcamento_fetches, orcamento_llm, orcamento_revisao)
        VALUES (?, ?, ?, ?, ?)
        """,
        (run_id, iniciada_em, orcamento_fetches, orcamento_llm, orcamento_revisao),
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
        "UPDATE varredura SET status = ?, concluida_em = ? WHERE id = ?",
        (status, concluida_em, varredura_id),
    )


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
    cursor = conn.execute(
        "INSERT INTO run (comando, iniciado_em, status) VALUES (?, ?, 'rodando')",
        (comando, iniciado_em),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def finalizar_run(
    conn: sqlite3.Connection,
    run_id: int,
    *,
    status: str,
    metricas: dict[str, object],
    concluido_em: str,
) -> None:
    conn.execute(
        "UPDATE run SET status = ?, metricas = ?, concluido_em = ? WHERE id = ?",
        (status, json.dumps(metricas, ensure_ascii=False), concluido_em, run_id),
    )


@dataclass(frozen=True)
class DocumentoDB:
    id: int
    fonte_slug: str
    titulo: str | None
    texto: str | None
    idioma: str
    data_pub: str | None = None


def _documentos_com_filtro(
    conn: sqlite3.Connection, *, condicao: str, limit: int | None
) -> list[DocumentoDB]:
    sql = (
        "SELECT d.id, f.slug AS fonte_slug, d.titulo, d.texto, d.idioma, d.data_pub "
        "FROM documento d JOIN fonte f ON f.id = d.fonte_id "
        f"WHERE {condicao} ORDER BY d.id"  # noqa: S608 — condicao é constante interna, não input
    )
    params: tuple[int, ...] = ()
    if limit is not None:
        sql += " LIMIT ?"
        params = (limit,)
    rows = conn.execute(sql, params).fetchall()
    return [
        DocumentoDB(
            id=row["id"],
            fonte_slug=row["fonte_slug"],
            titulo=row["titulo"],
            texto=row["texto"],
            idioma=row["idioma"],
            data_pub=row["data_pub"],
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
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[DocumentoDB]:
    """O espelho de `documentos_pendentes_tier0`: só documento de VARREDURA.

    Os dois filtros juntos particionam a fila sem sobreposição e sem buraco — rotina vai
    para o Tier 0 (peneira Amazon), varredura vem para cá (Sorter, taxonomia global do
    codebook). Antes desta função existir, o lado da varredura ficava parado para
    sempre: `sweep` gravava com `tier0_passou IS NULL` e nenhum estágio lia."""
    return _documentos_com_filtro(
        conn, condicao="d.tier0_passou IS NULL AND d.varredura_id IS NOT NULL", limit=limit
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

    É por isso que `v_proveniencia` faz `COALESCE(rota, 'humano')`: sem ninguém
    escrevendo, todo evento contava como humano, e o rodapé de proveniência do painel
    exibia um número que não distinguia nada."""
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
) -> int:
    cursor = conn.execute(
        """
        INSERT INTO evento
          (tipo_repertorio, data_inicio, data_fim, escala, status_verificacao,
           criado_em, criado_por)
        VALUES (?, ?, ?, ?, 'proposto', ?, ?)
        """,
        (tipo_repertorio, data_inicio, data_fim, escala, criado_em, criado_por),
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
           status_verificacao)
        VALUES (?, ?, ?, ?, ?, 'proposto')
        """,
        (nome, alvo_empresa_id, alvo_id, corpo_coordenador_id, evidencia_coordenacao),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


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
           confianca, codebook_versao, criado_em, nota)
        VALUES (:evento_id, :campanha_id, :camada, :valor, :modo, :subdimensao,
                :codificador_id, :confianca, :codebook_versao, :criado_em, :nota)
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
        },
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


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
    spans: tuple[SpanDB, ...]


def _codificacoes(
    conn: sqlite3.Connection, *, coluna: str, unidade_id: int, camada: str | None
) -> list[CodificacaoDB]:
    sql = (
        "SELECT c.id, c.camada, c.valor, c.modo, c.subdimensao, c.codificador_id, "
        "cd.tipo AS codificador_tipo, c.confianca, c.codebook_versao, c.criado_em, c.nota "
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
    papel: str | None


def atores_de_evento(conn: sqlite3.Connection, evento_id: int) -> list[AtorEventoDB]:
    rows = conn.execute(
        """
        SELECT o.id, o.nome, o.nivel, ea.papel FROM evento_ator ea
        JOIN organizacao o ON o.id = ea.organizacao_id
        WHERE ea.evento_id = ? ORDER BY o.nome
        """,
        (evento_id,),
    ).fetchall()
    return [
        AtorEventoDB(
            organizacao_id=row["id"], nome=row["nome"], nivel=row["nivel"], papel=row["papel"]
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
    atores: tuple[tuple[str, str], ...]  # (nome, nivel)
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
            (r["nome"], r["nivel"])
            for r in conn.execute(
                "SELECT o.nome, o.nivel FROM evento_ator ea "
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
class CampanhaCamadaCDB:
    campanha_id: int
    alvo_descricao: str
    paises: tuple[str, ...]
    evidencia_coordenacao: str
    eventos_resumo: str


def campanhas_pendentes_camada_c(
    conn: sqlite3.Connection, *, limit: int | None = None
) -> list[CampanhaCamadaCDB]:
    sql = (
        "SELECT c.id AS campanha_id, c.nome, c.evidencia_coordenacao "
        "FROM campanha c "
        "WHERE c.status_verificacao IN ('proposto','ratificado') "
        "AND NOT EXISTS ("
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
        linhas_resumo = [
            f"- {e.tipo_repertorio} em {', '.join(e.paises)} "
            f"({e.data_inicio or 'data desconhecida'})"
            for e in eventos
        ]
        resultado.append(
            CampanhaCamadaCDB(
                campanha_id=row["campanha_id"],
                alvo_descricao=row["nome"],
                paises=paises,
                evidencia_coordenacao=row["evidencia_coordenacao"] or "(sem evidência registrada)",
                eventos_resumo="\n".join(linhas_resumo),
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
    ultimo_fetch: str | None
    total_documentos: int
    taxa_extracao_vazia: float
    passaram_tier0: int
    relevantes_tier1: int
    viraram_evento: int


def saude_fontes(conn: sqlite3.Connection) -> list[SaudeFonteDB]:
    rows = conn.execute(
        """
        SELECT f.slug, f.publisher, f.tier, f.idioma, f.ativa, f.ultimo_fetch,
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
    evento_id: int
    estrato: str
    peso: float
    correto: bool


def amostra_qa_vereditos(conn: sqlite3.Connection) -> list[VereditoQADB]:
    """Vereditos já revisados da amostragem de QA (DASHBOARD.md/PRECOLETA.md §8) —
    insumo para `sample.qa.taxa_erro_ponderada`. Só itens com `veredito` preenchido
    entram; sorteado-mas-ainda-não-revisado não conta como "correto" nem "incorreto"."""
    rows = conn.execute(
        "SELECT evento_id, estrato, peso, veredito FROM amostra_qa WHERE veredito IS NOT NULL"
    ).fetchall()
    return [
        VereditoQADB(
            evento_id=row["evento_id"],
            estrato=row["estrato"],
            peso=row["peso"],
            correto=row["veredito"] == "correto",
        )
        for row in rows
    ]


def inserir_amostra_qa(
    conn: sqlite3.Connection, *, evento_id: int, estrato: str, peso: float, sorteado_em: str
) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO amostra_qa (evento_id, estrato, peso, sorteado_em) "
        "VALUES (?, ?, ?, ?)",
        (evento_id, estrato, peso, sorteado_em),
    )


def registrar_veredito_qa(
    conn: sqlite3.Connection,
    evento_id: int,
    *,
    veredito: str,
    revisado_em: str,
    nota: str | None = None,
) -> None:
    conn.execute(
        "UPDATE amostra_qa SET veredito = ?, revisado_em = ?, nota = ? WHERE evento_id = ?",
        (veredito, revisado_em, nota, evento_id),
    )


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


def ultimos_runs(conn: sqlite3.Connection, *, limit: int = 10) -> list[RunDB]:
    rows = conn.execute(
        """
        SELECT r.id, r.comando, r.iniciado_em, r.concluido_em, r.status,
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
            "AND NOT EXISTS (SELECT 1 FROM codificacao c WHERE c.evento_id = e.id "
            "AND c.camada = 'B' AND c.codificador_id LIKE 'pipeline:%')"
        ),
        pra_c=_n(
            "SELECT COUNT(*) AS n FROM campanha c WHERE c.status_verificacao IN "
            "('proposto','ratificado') AND NOT EXISTS "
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
        f"WHERE camada = ? AND {coluna} IS NOT NULL",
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
