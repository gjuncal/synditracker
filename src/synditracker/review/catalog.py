"""Consultas do explorador M2.

As rotas somente transformam HTTP em :class:`FiltrosCatalogo`; toda a seleção, os
contadores, a lista e os exports passam por este módulo e por ``v_*_catalogo``.
Isso impede que uma exportação tenha uma definição diferente da tela.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode


_SORTS = {
    "data": "data_inicio",
    "criado": "criado_em",
    "revisado": "ultima_revisao",
    "confianca": "COALESCE(confianca_calibrada, confianca_bruta)",
    "documentos": "n_documentos",
}
_ORIGENS = {"humano", "maquina", "novidade", "legado"}
_STATUS = {"proposto", "ratificado", "rejeitado"}
_SIM_NAO = {"sim", "nao"}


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
    pagina: int = 1
    por_pagina: int = 25
    ordenar: str = "data"
    direcao: str = "desc"

    def url(self, **mudancas: str | int | None) -> str:
        valores = {
            chave: valor
            for chave, valor in self.__dict__.items()
            if valor is not None and chave not in {"pagina", "por_pagina", "ordenar", "direcao"}
        }
        valores.update({"pagina": self.pagina, "ordenar": self.ordenar, "direcao": self.direcao})
        valores.update({chave: valor for chave, valor in mudancas.items() if valor is not None})
        return "/explorar?" + urlencode(valores)

    def url_para(self, chave: str, valor: str | int) -> str:
        """Versão para facetas dinâmicas nos templates Jinja."""
        return self.url(**{chave: valor, "pagina": 1})


def filtros_de_query(params: dict[str, str]) -> FiltrosCatalogo:
    """Valida o contrato público de filtros e limita entrada antes de tocar no SQL."""
    aliases = {"country": "pais", "language": "idioma", "source": "fonte", "route": "origem_coleta"}
    dados = {aliases.get(chave, chave): valor.strip() for chave, valor in params.items() if valor.strip()}
    permitidos = set(FiltrosCatalogo.__dataclass_fields__) | set(aliases)
    desconhecidos = set(params) - permitidos
    if desconhecidos:
        raise ValueError("Parâmetro de filtro desconhecido: " + ", ".join(sorted(desconhecidos)))
    for chave, valor in dados.items():
        if len(valor) > 120:
            raise ValueError(f"Filtro {chave} excede 120 caracteres.")
    for chave in ("inicio", "fim"):
        if dados.get(chave):
            try:
                datetime.fromisoformat(dados[chave]).date()
            except ValueError as exc:
                raise ValueError(f"{chave} deve usar a data ISO AAAA-MM-DD.") from exc
    if dados.get("status") and dados["status"] not in _STATUS:
        raise ValueError("Status inválido.")
    if dados.get("origem") and dados["origem"] not in _ORIGENS:
        raise ValueError("Proveniência inválida.")
    for chave in ("data_desconhecida", "evidencia", "campanha"):
        if dados.get(chave) and dados[chave] not in _SIM_NAO:
            raise ValueError(f"{chave} deve ser sim ou nao.")
    if dados.get("origem_coleta") and dados["origem_coleta"] not in {"rotina", "descoberta"}:
        raise ValueError("Origem da coleta inválida.")
    if dados.get("confianca") and dados["confianca"] not in {"baixa", "media", "alta"}:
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
    # Os valores numéricos e de ordenação são convertidos acima; não os espalhamos
    # novamente de ``dados`` para não aceitar string em um campo tipado (nem passar o
    # mesmo argumento duas vezes quando a URL já contém ``pagina``).
    return FiltrosCatalogo(
        categoria=dados.get("categoria"), status=dados.get("status"), inicio=dados.get("inicio"),
        fim=dados.get("fim"), data_desconhecida=dados.get("data_desconhecida"),
        pais=dados.get("pais"), regiao=dados.get("regiao"), ator=dados.get("ator"),
        alvo=dados.get("alvo"), setor=dados.get("setor"), idioma=dados.get("idioma"),
        fonte=dados.get("fonte"), dominio=dados.get("dominio"), origem=dados.get("origem"),
        origem_coleta=dados.get("origem_coleta"), confianca=dados.get("confianca"),
        evidencia=dados.get("evidencia"), min_documentos=minimo, campanha=dados.get("campanha"),
        pagina=pagina, por_pagina=por_pagina, ordenar=ordenar, direcao=direcao,
    )


def _condicoes(f: FiltrosCatalogo, *, ignorar: str | None = None) -> tuple[str, list[object]]:
    condicoes: list[str] = []
    valores: list[object] = []

    def add(chave: str, sql: str, valor: object | None) -> None:
        if chave != ignorar and valor is not None:
            condicoes.append(sql)
            valores.append(valor)

    add("categoria", "categoria_efetiva = ?", f.categoria)
    add("status", "status_verificacao = ?", f.status)
    add("inicio", "data_inicio >= ?", f.inicio)
    add("fim", "data_inicio <= ?", f.fim)
    if f.data_desconhecida and ignorar != "data_desconhecida":
        condicoes.append("data_desconhecida = ?")
        valores.append(int(f.data_desconhecida == "sim"))
    for chave, coluna, valor in (
        ("pais", "paises", f.pais), ("regiao", "regiao", f.regiao), ("ator", "atores", f.ator),
        ("alvo", "alvo", f.alvo), ("setor", "setor", f.setor), ("idioma", "idiomas", f.idioma),
        ("fonte", "fontes", f.fonte), ("dominio", "dominios", f.dominio),
    ):
        add(chave, f"COALESCE({coluna}, '') LIKE ?", f"%{valor}%" if valor else None)
    add("origem", "proveniencia = ?", f.origem)
    add("origem_coleta", "origem_coleta = ?", f.origem_coleta)
    if f.confianca and ignorar != "confianca":
        conf = "COALESCE(confianca_calibrada, confianca_bruta)"
        condicoes.append({"baixa": f"{conf} < 0.4", "media": f"{conf} >= 0.4 AND {conf} < 0.7",
                           "alta": f"{conf} >= 0.7"}[f.confianca])
    if f.evidencia and ignorar != "evidencia":
        condicoes.append("n_evidencias " + ("> 0" if f.evidencia == "sim" else "= 0"))
    if f.min_documentos is not None and ignorar != "min_documentos":
        condicoes.append("n_documentos >= ?")
        valores.append(f.min_documentos)
    if f.campanha and ignorar != "campanha":
        condicoes.append("n_campanhas " + ("> 0" if f.campanha == "sim" else "= 0"))
    return (" WHERE " + " AND ".join(condicoes) if condicoes else ""), valores


def total_eventos(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> int:
    where, valores = _condicoes(filtros)
    return int(conn.execute("SELECT COUNT(*) AS n FROM v_evento_catalogo" + where, valores).fetchone()["n"])


def listar_eventos(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> list[sqlite3.Row]:
    where, valores = _condicoes(filtros)
    ordem = _SORTS[filtros.ordenar]
    sql = f"SELECT * FROM v_evento_catalogo{where} ORDER BY {ordem} {filtros.direcao.upper()}, id DESC LIMIT ? OFFSET ?"
    return conn.execute(sql, [*valores, filtros.por_pagina, (filtros.pagina - 1) * filtros.por_pagina]).fetchall()


def facetas(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> dict[str, list[sqlite3.Row]]:
    resultado: dict[str, list[sqlite3.Row]] = {}
    for chave, coluna in {"categoria": "categoria_efetiva", "status": "status_verificacao",
                           "origem": "proveniencia", "idioma": "idiomas", "dominio": "dominios",
                           "origem_coleta": "origem_coleta"}.items():
        where, valores = _condicoes(filtros, ignorar=chave)
        resultado[chave] = conn.execute(
            f"SELECT {coluna} AS valor, COUNT(*) AS n FROM v_evento_catalogo{where} "
            f"WHERE {coluna} IS NOT NULL GROUP BY {coluna} ORDER BY n DESC, valor LIMIT 30"
            if not where else
            f"SELECT {coluna} AS valor, COUNT(*) AS n FROM v_evento_catalogo{where} "
            f"AND {coluna} IS NOT NULL GROUP BY {coluna} ORDER BY n DESC, valor LIMIT 30", valores).fetchall()
    return resultado


def contadores(conn: sqlite3.Connection, filtros: FiltrosCatalogo) -> dict[str, int]:
    where, valores = _condicoes(filtros)
    row = conn.execute(
        "SELECT COUNT(*) AS acoes, SUM(n_documentos) AS documentos, SUM(n_fontes) AS fontes, "
        "SUM(status_verificacao = 'proposto') AS propostos, SUM(status_verificacao = 'ratificado') AS ratificados, "
        "SUM(status_verificacao = 'rejeitado') AS rejeitados, SUM(proveniencia = 'legado') AS legados, "
        "SUM(data_desconhecida) AS sem_data, SUM(n_documentos = 1) AS uma_fonte, "
        "SUM(n_evidencias = 0) AS sem_evidencia FROM v_evento_catalogo" + where, valores,
    ).fetchone()
    campanhas = conn.execute("SELECT COUNT(*) AS n FROM v_campanha_catalogo").fetchone()["n"]
    return {"acoes": int(row["acoes"] or 0), "documentos": int(row["documentos"] or 0),
            "fontes": int(row["fontes"] or 0), "campanhas": int(campanhas),
            "propostos": int(row["propostos"] or 0), "ratificados": int(row["ratificados"] or 0),
            "rejeitados": int(row["rejeitados"] or 0), "legados": int(row["legados"] or 0),
            "sem_data": int(row["sem_data"] or 0), "uma_fonte": int(row["uma_fonte"] or 0),
            "sem_evidencia": int(row["sem_evidencia"] or 0)}


def metadados_exportacao(filtros: FiltrosCatalogo, total: int) -> dict[str, object]:
    return {"gerado_em": datetime.now(UTC).isoformat(), "total": total, "filtros": filtros.__dict__,
            "ordenacao": f"{filtros.ordenar}:{filtros.direcao}",
            "definicao": "v_evento_catalogo; categoria humana tem precedência sobre proposta de máquina."}
