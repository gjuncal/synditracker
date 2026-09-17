"""Contrato de leitura do catálogo e dos exports.

Filtros de eventos, contadores, facetas e exportações compartilham a mesma seleção
de IDs. Relações multivalor são filtradas nas tabelas relacionais, nunca por
substring do texto agregado das views.
"""

from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, replace
from datetime import UTC, date, datetime
from urllib.parse import urlencode

from synditracker.db.connection import transacao

_SORTS = {
    "data": "e.data_inicio",
    "criado": "e.criado_em",
    "revisado": "e.ultima_revisao",
    "confianca": ("COALESCE(e.confianca_calibrada, e.escore_roteamento, e.confianca_bruta)"),
    "documentos": "e.n_documentos",
}
_ORIGENS = {"humano", "maquina", "legado"}
_ORIGENS_COLETA = {"rotina", "descoberta", "mista"}
_STATUS = {"proposto", "ratificado", "rejeitado"}
_SIM_NAO = {"sim", "nao"}
MAX_EVENTOS_EXPORTACAO = 50_000


class ExportacaoMuitoGrande(ValueError):
    """O recorte excede o limite que pode ser materializado com segurança."""


@dataclass(frozen=True)
class InfoSnapshot:
    iniciado_em: str
    schema_versao: int
    sqlite_data_version: int


@dataclass(frozen=True)
class FiltrosCatalogo:
    categoria: str | None = None
    status: str | None = None
    inicio: str | None = None
    fim: str | None = None
    data_desconhecida: str | None = None
    pais: str | None = None
    regiao: str | None = None
    ator: str | None = None
    alvo: str | None = None
    setor: str | None = None
    idioma: str | None = None
    fonte: str | None = None
    dominio: str | None = None
    origem: str | None = None
    origem_coleta: str | None = None
    confianca: str | None = None
    evidencia: str | None = None
    min_documentos: int | None = None
    campanha: str | None = None
    relacionadas: str | None = None
    pagina: int = 1
    por_pagina: int = 25
    ordenar: str = "data"
    direcao: str = "desc"

    def url(self, caminho: str = "/explorar", **mudancas: str | int | None) -> str:
        """Gera URL preservando todo o estado; ``None`` remove um filtro."""
        valores = asdict(self)
        valores.update(mudancas)
        consulta = urlencode(
            {chave: valor for chave, valor in valores.items() if valor is not None}
        )
        return caminho + ("?" + consulta if consulta else "")

    def url_para(self, chave: str, valor: str | int) -> str:
        """Versão para facetas dinâmicas nos templates Jinja."""
        valores = asdict(self)
        valores[chave] = valor
        valores["pagina"] = 1
        consulta = urlencode(
            {nome: atual for nome, atual in valores.items() if atual is not None}
        )
        return "/explorar" + ("?" + consulta if consulta else "")

    def url_sem(self, chave: str) -> str:
        """Remove uma faceta sem descartar o restante da navegação."""
        valores = asdict(self)
        valores[chave] = None
        valores["pagina"] = 1
        consulta = urlencode(
            {nome: atual for nome, atual in valores.items() if atual is not None}
        )
        return "/explorar" + ("?" + consulta if consulta else "")

    def parametros(self, *excluir: str) -> list[tuple[str, object]]:
        """Campos ocultos para formulários que alteram só parte do estado."""
        ignorados = set(excluir)
        return [
            (chave, valor)
            for chave, valor in asdict(self).items()
            if valor is not None and chave not in ignorados
        ]


def filtros_de_query(params: dict[str, str]) -> FiltrosCatalogo:
    """Valida o contrato público de filtros e limita entrada antes do SQL."""
    aliases = {
        "country": "pais",
        "language": "idioma",
        "source": "fonte",
        "route": "origem_coleta",
    }
    permitidos = set(FiltrosCatalogo.__dataclass_fields__) | set(aliases)
    desconhecidos = set(params) - permitidos
    if desconhecidos:
        raise ValueError("Parâmetro de filtro desconhecido: " + ", ".join(sorted(desconhecidos)))
    dados = {
        aliases.get(chave, chave): valor.strip() for chave, valor in params.items() if valor.strip()
    }
    for chave, valor in dados.items():
        if len(valor) > 120:
            raise ValueError(f"Filtro {chave} excede 120 caracteres.")
    for chave in ("inicio", "fim"):
        if dados.get(chave):
            try:
                date.fromisoformat(dados[chave])
            except ValueError as exc:
                raise ValueError(f"{chave} deve usar a data ISO AAAA-MM-DD.") from exc
    if (
        dados.get("inicio")
        and dados.get("fim")
        and date.fromisoformat(dados["inicio"]) > date.fromisoformat(dados["fim"])
    ):
        raise ValueError("O início do período não pode ser posterior ao fim.")
    if dados.get("status") and dados["status"] not in _STATUS:
        raise ValueError("Status inválido.")
    if dados.get("origem") and dados["origem"] not in _ORIGENS:
        raise ValueError("Proveniência inválida.")
    for chave in ("data_desconhecida", "evidencia", "campanha", "relacionadas"):
        if dados.get(chave) and dados[chave] not in _SIM_NAO:
            raise ValueError(f"{chave} deve ser sim ou nao.")
    if dados.get("origem_coleta") and dados["origem_coleta"] not in _ORIGENS_COLETA:
        raise ValueError("Origem da coleta inválida.")
    if dados.get("confianca") and dados["confianca"] not in {
        "baixa",
        "media",
        "alta",
    }:
        raise ValueError("Faixa de confiança inválida.")
    try:
        pagina = max(1, int(dados.get("pagina", "1")))
        por_pagina = min(100, max(1, int(dados.get("por_pagina", "25"))))
        minimo = int(dados["min_documentos"]) if dados.get("min_documentos") else None
    except ValueError as exc:
        raise ValueError("Paginação e número de documentos devem ser inteiros.") from exc
    if minimo is not None and not 0 <= minimo <= 10_000:
        raise ValueError("Número mínimo de documentos fora do limite.")
    ordenar = dados.get("ordenar", "data")
    if ordenar not in _SORTS:
        raise ValueError("Ordenação inválida.")
    direcao = dados.get("direcao", "desc")
    if direcao not in {"asc", "desc"}:
        raise ValueError("Direção de ordenação inválida.")
    return FiltrosCatalogo(
        categoria=dados.get("categoria"),
        status=dados.get("status"),
        inicio=dados.get("inicio"),
        fim=dados.get("fim"),
        data_desconhecida=dados.get("data_desconhecida"),
        pais=dados.get("pais"),
        regiao=dados.get("regiao"),
        ator=dados.get("ator"),
        alvo=dados.get("alvo"),
        setor=dados.get("setor"),
        idioma=dados.get("idioma"),
        fonte=dados.get("fonte"),
        dominio=dados.get("dominio"),
        origem=dados.get("origem"),
        origem_coleta=dados.get("origem_coleta"),
        confianca=dados.get("confianca"),
        evidencia=dados.get("evidencia"),
        min_documentos=minimo,
        campanha=dados.get("campanha"),
        relacionadas=dados.get("relacionadas"),
        pagina=pagina,
        por_pagina=por_pagina,
        ordenar=ordenar,
        direcao=direcao,
    )


def _condicoes(f: FiltrosCatalogo, *, ignorar: str | None = None) -> tuple[str, list[object]]:
    condicoes: list[str] = []
    valores: list[object] = []

    def add(chave: str, sql: str, valor: object | None) -> None:
        if chave != ignorar and valor is not None:
            condicoes.append(sql)
            valores.append(valor)

    add("categoria", "e.categoria_efetiva = ?", f.categoria)
    add("status", "e.status_verificacao = ?", f.status)
    # Interseção inclusiva: a ação entra se qualquer parte de seu intervalo conhecido
    # toca a janela. A view expande precisão mensal/anual somente para comparação.
    add("inicio", "e.data_intervalo_fim >= ?", f.inicio)
    add("fim", "e.data_intervalo_inicio <= ?", f.fim)
    if f.data_desconhecida and ignorar != "data_desconhecida":
        condicoes.append("e.data_desconhecida = ?")
        valores.append(int(f.data_desconhecida == "sim"))

    add(
        "pais",
        "EXISTS (SELECT 1 FROM evento_local el "
        "WHERE el.evento_id = e.id AND lower(el.pais) = lower(?))",
        f.pais,
    )
    if f.regiao and ignorar != "regiao":
        if f.regiao == "desconhecida":
            condicoes.append(
                "(NOT EXISTS (SELECT 1 FROM evento_local el "
                "WHERE el.evento_id = e.id) OR EXISTS ("
                "SELECT 1 FROM evento_local el "
                "LEFT JOIN catalogo_regiao_pais rp ON rp.pais = upper(el.pais) "
                "WHERE el.evento_id = e.id AND rp.pais IS NULL))"
            )
        else:
            condicoes.append(
                "EXISTS (SELECT 1 FROM evento_local el "
                "JOIN catalogo_regiao_pais rp ON rp.pais = upper(el.pais) "
                "WHERE el.evento_id = e.id AND rp.regiao = ?)"
            )
            valores.append(f.regiao)
    add(
        "ator",
        "EXISTS (SELECT 1 FROM evento_ator ea "
        "JOIN organizacao o ON o.id = ea.organizacao_id "
        "WHERE ea.evento_id = e.id AND lower(o.nome) = lower(?))",
        f.ator,
    )
    add(
        "alvo",
        "EXISTS (SELECT 1 FROM evento_alvo ea "
        "JOIN empresa emp ON emp.id = ea.empresa_id "
        "WHERE ea.evento_id = e.id AND lower(emp.nome) = lower(?))",
        f.alvo,
    )
    add("setor", "e.setor = ?", f.setor)
    add(
        "idioma",
        "EXISTS (SELECT 1 FROM documento d "
        "WHERE d.evento_id = e.id AND lower(d.idioma) = lower(?))",
        f.idioma,
    )
    add(
        "fonte",
        "EXISTS (SELECT 1 FROM documento d JOIN fonte f ON f.id = d.fonte_id "
        "WHERE d.evento_id = e.id AND lower(f.slug) = lower(?))",
        f.fonte,
    )
    add(
        "dominio",
        "EXISTS (SELECT 1 FROM documento d JOIN fonte f ON f.id = d.fonte_id "
        "WHERE d.evento_id = e.id "
        "AND lower(COALESCE(NULLIF(d.dominio, ''), f.slug)) = lower(?))",
        f.dominio,
    )
    add("origem", "e.proveniencia = ?", f.origem)
    add("origem_coleta", "e.origem_coleta = ?", f.origem_coleta)
    if f.confianca and ignorar != "confianca":
        conf = "COALESCE(e.confianca_calibrada, e.escore_roteamento, e.confianca_bruta)"
        condicoes.append(
            {
                "baixa": f"{conf} < 0.4",
                "media": f"{conf} >= 0.4 AND {conf} < 0.7",
                "alta": f"{conf} >= 0.7",
            }[f.confianca]
        )
    if f.evidencia and ignorar != "evidencia":
        condicoes.append("e.n_evidencias " + ("> 0" if f.evidencia == "sim" else "= 0"))
    if f.min_documentos is not None and ignorar != "min_documentos":
        condicoes.append("e.n_documentos >= ?")
        valores.append(f.min_documentos)
    if f.campanha and ignorar != "campanha":
        condicoes.append("e.n_campanhas " + ("> 0" if f.campanha == "sim" else "= 0"))
    return (" WHERE " + " AND ".join(condicoes) if condicoes else ""), valores


def _eventos_cte(
    filtros: FiltrosCatalogo,
    *,
    ignorar: str | None = None,
    colunas: str = "e.id",
) -> tuple[str, list[object]]:
    where, valores = _condicoes(filtros, ignorar=ignorar)
    return (
        f"WITH eventos_filtrados AS (SELECT {colunas} FROM v_evento_catalogo e{where})",
        valores,
    )


def total_eventos(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> int:
    where, valores = _condicoes(filtros)
    row = conn.execute("SELECT COUNT(*) AS n FROM v_evento_catalogo e" + where, valores).fetchone()
    return int(row["n"])


def listar_eventos(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> list[sqlite3.Row]:
    where, valores = _condicoes(filtros)
    ordem = _SORTS[filtros.ordenar]
    sql = (
        f"SELECT e.* FROM v_evento_catalogo e{where} "
        f"ORDER BY {ordem} {filtros.direcao.upper()}, e.id DESC LIMIT ? OFFSET ?"
    )
    return conn.execute(
        sql,
        [*valores, filtros.por_pagina, (filtros.pagina - 1) * filtros.por_pagina],
    ).fetchall()


def todos_eventos_snapshot(
    conn: sqlite3.Connection, filtros: FiltrosCatalogo
) -> tuple[int, list[sqlite3.Row], InfoSnapshot]:
    """Materializa total e linhas dentro do mesmo snapshot SQLite."""
    with transacao(conn):
        iniciado_em = datetime.now(UTC).isoformat()
        info = InfoSnapshot(
            iniciado_em=iniciado_em,
            schema_versao=int(
                conn.execute("SELECT MAX(versao) FROM schema_version").fetchone()[0]
            ),
            sqlite_data_version=int(conn.execute("PRAGMA data_version").fetchone()[0]),
        )
        total = total_eventos(conn, filtros)
        if total > MAX_EVENTOS_EXPORTACAO:
            raise ExportacaoMuitoGrande(
                f"o recorte tem {total} ações; o limite é {MAX_EVENTOS_EXPORTACAO}"
            )
        linhas: list[sqlite3.Row] = []
        for pagina in range(1, (total + 99) // 100 + 1):
            linhas.extend(listar_eventos(conn, replace(filtros, pagina=pagina, por_pagina=100)))
    return total, linhas, info


def contadores_snapshot(
    conn: sqlite3.Connection, filtros: FiltrosCatalogo
) -> tuple[dict[str, int], InfoSnapshot]:
    """Produz todos os agregados do SVG sob a mesma fotografia de leitura."""
    with transacao(conn):
        info = InfoSnapshot(
            iniciado_em=datetime.now(UTC).isoformat(),
            schema_versao=int(
                conn.execute("SELECT MAX(versao) FROM schema_version").fetchone()[0]
            ),
            sqlite_data_version=int(conn.execute("PRAGMA data_version").fetchone()[0]),
        )
        resultado = contadores(conn, filtros)
    return resultado, info


def facetas(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> dict[str, list[sqlite3.Row]]:
    resultado: dict[str, list[sqlite3.Row]] = {}
    diretas = {
        "categoria": "categoria_efetiva",
        "status": "status_verificacao",
        "origem": "proveniencia",
        "origem_coleta": "origem_coleta",
    }
    for chave, coluna in diretas.items():
        cte, valores = _eventos_cte(
            filtros, ignorar=chave, colunas=f"e.id, e.{coluna} AS {coluna}"
        )
        resultado[chave] = conn.execute(
            f"{cte} SELECT {coluna} AS valor, COUNT(DISTINCT id) AS n "
            f"FROM eventos_filtrados WHERE {coluna} IS NOT NULL "
            f"GROUP BY {coluna} ORDER BY n DESC, valor LIMIT 30",
            valores,
        ).fetchall()

    relacionais = {
        "pais": ("JOIN evento_local r ON r.evento_id = ef.id", "r.pais"),
        "regiao": (
            "LEFT JOIN evento_local el ON el.evento_id = ef.id "
            "LEFT JOIN catalogo_regiao_pais r ON r.pais = upper(el.pais)",
            "COALESCE(r.regiao, 'desconhecida')",
        ),
        "idioma": ("JOIN documento r ON r.evento_id = ef.id", "r.idioma"),
        "fonte": (
            "JOIN documento d ON d.evento_id = ef.id "
            "JOIN fonte r ON r.id = d.fonte_id",
            "r.slug",
        ),
        "dominio": (
            "JOIN documento d ON d.evento_id = ef.id "
            "JOIN fonte f ON f.id = d.fonte_id",
            "COALESCE(NULLIF(d.dominio, ''), f.slug)",
        ),
    }
    for chave, (juncao, expressao) in relacionais.items():
        cte, valores = _eventos_cte(filtros, ignorar=chave)
        resultado[chave] = conn.execute(
            f"{cte} SELECT {expressao} AS valor, COUNT(DISTINCT ef.id) AS n "
            f"FROM eventos_filtrados ef {juncao} "
            f"WHERE {expressao} IS NOT NULL AND {expressao} <> '' "
            "GROUP BY valor ORDER BY n DESC, valor LIMIT 30",
            valores,
        ).fetchall()
    return resultado


def contadores(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> dict[str, int]:
    cte, valores = _eventos_cte(filtros)
    eventos = conn.execute(
        f"""{cte}
        SELECT COUNT(*) AS acoes,
               SUM(ev.status_verificacao = 'proposto') AS propostos,
               SUM(ev.status_verificacao = 'ratificado') AS ratificados,
               SUM(ev.status_verificacao = 'rejeitado') AS rejeitados,
               SUM(ev.data_inicio IS NULL OR NOT (
                 (length(ev.data_inicio) >= 10
                   AND date(substr(ev.data_inicio, 1, 10)) IS NOT NULL)
                 OR (length(ev.data_inicio) = 7
                   AND date(ev.data_inicio || '-01') IS NOT NULL)
                 OR (length(ev.data_inicio) = 4
                   AND date(ev.data_inicio || '-01-01') IS NOT NULL)
               )) AS sem_data,
               SUM(p.proveniencia = 'legado') AS legados
        FROM eventos_filtrados ef
        JOIN evento ev ON ev.id = ef.id
        JOIN v_proveniencia_reconciliada p ON p.evento_id = ef.id""",
        valores,
    ).fetchone()
    documentos = conn.execute(
        f"""{cte},
        documentos_filtrados AS (
          SELECT d.id, d.evento_id, d.fonte_id,
                 COALESCE(NULLIF(d.dominio, ''), f.slug) AS fonte_independente
          FROM documento d JOIN fonte f ON f.id = d.fonte_id
          JOIN eventos_filtrados ef ON ef.id = d.evento_id
        ),
        documentos_evento AS (
          SELECT evento_id, COUNT(*) AS n_documentos,
                 COUNT(DISTINCT fonte_id) AS n_fontes,
                 COUNT(DISTINCT fonte_independente) AS n_fontes_independentes
          FROM documentos_filtrados GROUP BY evento_id
        )
        SELECT
          (SELECT COUNT(*) FROM documentos_filtrados) AS documentos,
          (SELECT COUNT(DISTINCT fonte_id) FROM documentos_filtrados) AS fontes,
          (SELECT COUNT(DISTINCT fonte_independente)
             FROM documentos_filtrados) AS fontes_independentes,
          SUM(n_documentos = 1) AS um_documento,
          SUM(n_fontes = 1) AS uma_fonte,
          SUM(n_fontes_independentes = 1) AS uma_fonte_independente
        FROM documentos_evento""",
        valores,
    ).fetchone()
    relacionados = conn.execute(
        f"""{cte}
        SELECT COUNT(DISTINCT ce.campanha_id) AS campanhas,
               COUNT(DISTINCT ef.id) - COUNT(DISTINCT CASE WHEN cs.id IS NOT NULL
                 THEN c.evento_id END) AS sem_evidencia
        FROM eventos_filtrados ef
        LEFT JOIN campanha_evento ce ON ce.evento_id = ef.id
        LEFT JOIN codificacao c ON c.evento_id = ef.id
        LEFT JOIN codificacao_span cs ON cs.codificacao_id = c.id""",
        valores,
    ).fetchone()
    globais = conn.execute(
        """SELECT (SELECT COUNT(*) FROM documento) AS documentos_globais,
                  (SELECT COUNT(*) FROM fonte) AS fontes_globais,
                  (SELECT COUNT(*) FROM campanha) AS campanhas_globais"""
    ).fetchone()
    combinado = {**dict(eventos), **dict(documentos), **dict(relacionados), **dict(globais)}
    return {chave: int(valor or 0) for chave, valor in combinado.items()}


def _restricao_documento(filtros: FiltrosCatalogo) -> tuple[list[str], list[object]]:
    condicoes: list[str] = []
    valores: list[object] = []
    if filtros.idioma:
        condicoes.append("lower(d.idioma) = lower(?)")
        valores.append(filtros.idioma)
    if filtros.fonte:
        condicoes.append("lower(d.fonte) = lower(?)")
        valores.append(filtros.fonte)
    if filtros.dominio:
        condicoes.append("lower(d.dominio) = lower(?)")
        valores.append(filtros.dominio)
    if filtros.origem_coleta:
        if filtros.origem_coleta == "mista":
            condicoes.append("0")
        else:
            condicoes.append("d.origem_coleta = ?")
            valores.append(filtros.origem_coleta)
    if filtros.relacionadas == "nao":
        condicoes.append("d.evento_id IS NULL")
    return condicoes, valores


def _listar_entidade(
    conn: sqlite3.Connection,
    filtros: FiltrosCatalogo,
    *,
    entidade: str,
    contar: bool,
) -> int | list[sqlite3.Row]:
    cte, evento_valores = _eventos_cte(filtros)
    limite = " LIMIT ? OFFSET ?"
    paginacao: list[object] = [
        filtros.por_pagina,
        (filtros.pagina - 1) * filtros.por_pagina,
    ]
    if entidade == "documentos":
        condicoes, valores = _restricao_documento(filtros)
        if filtros.relacionadas == "sim":
            condicoes.append(
                "EXISTS (SELECT 1 FROM eventos_filtrados ef WHERE ef.id = d.evento_id)"
            )
        where = " WHERE " + " AND ".join(condicoes) if condicoes else ""
        selecao = "COUNT(*) AS n" if contar else "d.*"
        ordem = "" if contar else " ORDER BY d.coletado_em DESC, d.id DESC"
        sql = f"{cte} SELECT {selecao} FROM v_documento_catalogo d{where}{ordem}"
        parametros = [*evento_valores, *valores]
    elif entidade == "fontes":
        condicoes = []
        valores = []
        if filtros.fonte:
            condicoes.append("lower(f.slug) = lower(?)")
            valores.append(filtros.fonte)
        if filtros.idioma:
            condicoes.append("lower(f.idioma) = lower(?)")
            valores.append(filtros.idioma)
        if filtros.relacionadas == "sim":
            condicoes.append(
                "EXISTS (SELECT 1 FROM documento d JOIN eventos_filtrados ef "
                "ON ef.id = d.evento_id WHERE d.fonte_id = f.id)"
            )
        where = " WHERE " + " AND ".join(condicoes) if condicoes else ""
        selecao = "COUNT(*) AS n" if contar else "f.*"
        ordem = "" if contar else " ORDER BY f.documentos DESC, f.slug"
        sql = f"{cte} SELECT {selecao} FROM v_fonte_rendimento f{where}{ordem}"
        parametros = [*evento_valores, *valores]
    elif entidade == "campanhas":
        condicoes = []
        if filtros.relacionadas == "sim":
            condicoes.append(
                "EXISTS (SELECT 1 FROM campanha_evento ce "
                "JOIN eventos_filtrados ef ON ef.id = ce.evento_id "
                "WHERE ce.campanha_id = c.id)"
            )
        where = " WHERE " + " AND ".join(condicoes) if condicoes else ""
        selecao = "COUNT(*) AS n" if contar else "c.*"
        ordem = "" if contar else " ORDER BY c.ultima_atividade DESC, c.id DESC"
        sql = f"{cte} SELECT {selecao} FROM v_campanha_catalogo c{where}{ordem}"
        parametros = evento_valores
    else:
        raise ValueError(f"Entidade desconhecida: {entidade}")

    if contar:
        return int(conn.execute(sql, parametros).fetchone()["n"])
    return conn.execute(sql + limite, [*parametros, *paginacao]).fetchall()


def total_entidade(conn: sqlite3.Connection, filtros: FiltrosCatalogo, entidade: str) -> int:
    resultado = _listar_entidade(conn, filtros, entidade=entidade, contar=True)
    assert isinstance(resultado, int)
    return resultado


def listar_entidade(
    conn: sqlite3.Connection, filtros: FiltrosCatalogo, entidade: str
) -> list[sqlite3.Row]:
    resultado = _listar_entidade(conn, filtros, entidade=entidade, contar=False)
    assert isinstance(resultado, list)
    return resultado


def metadados_exportacao(
    filtros: FiltrosCatalogo, total: int, info: InfoSnapshot
) -> dict[str, object]:
    return {
        "snapshot_iniciado_em": info.iniciado_em,
        "schema_versao": info.schema_versao,
        "sqlite_data_version": info.sqlite_data_version,
        "total": total,
        "filtros": asdict(filtros),
        "ordenacao": f"{filtros.ordenar}:{filtros.direcao}",
        "definicao": (
            "v_evento_catalogo; categoria humana tem precedência; confiança só é "
            "probabilidade quando o calibrador versionado está aprovado."
        ),
    }
