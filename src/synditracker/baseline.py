"""Relatório sanitizado e reproduzível do estado do banco (M0.1)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

from synditracker.db.connection import transacao


@dataclass(frozen=True)
class Baseline:
    gerado_em: str
    tipo_base: str
    revisao_codigo: str | None
    schema_versoes: list[int]
    hash_schema: str
    hash_config: str | None
    hashes_artefatos: dict[str, str]
    contadores: dict[str, int]
    distribuicoes: dict[str, dict[str, int]]


def detectar_revisao_codigo(base: Path) -> str | None:
    """Lê o HEAD sem executar Git e sem incluir caminho ou nome de branch no relatório."""
    git_dir = base / ".git"
    if git_dir.is_file():
        conteudo = git_dir.read_text(encoding="utf-8").strip()
        if not conteudo.startswith("gitdir:"):
            return None
        caminho = Path(conteudo.removeprefix("gitdir:").strip())
        git_dir = caminho if caminho.is_absolute() else (base / caminho).resolve()
    head_path = git_dir / "HEAD"
    if not head_path.is_file():
        return None
    head = head_path.read_text(encoding="utf-8").strip()
    if not head.startswith("ref:"):
        return head or None
    referencia = head.removeprefix("ref:").strip()
    ref_path = git_dir / referencia
    if ref_path.is_file():
        return ref_path.read_text(encoding="utf-8").strip() or None
    packed = git_dir / "packed-refs"
    if packed.is_file():
        for linha in packed.read_text(encoding="utf-8").splitlines():
            if linha and not linha.startswith(("#", "^")):
                sha, nome = linha.split(" ", maxsplit=1)
                if nome == referencia:
                    return sha
    return None


def _contar(conn: sqlite3.Connection, sql: str) -> int:
    return int(conn.execute(sql).fetchone()[0])


def _distribuicao(conn: sqlite3.Connection, sql: str) -> dict[str, int]:
    return {str(row[0]): int(row[1]) for row in conn.execute(sql)}


def gerar(
    conn: sqlite3.Connection,
    *,
    db_path: Path | None = None,
    config_paths: tuple[Path, ...] = (),
    tipo_base: str = "nao_informada",
    revisao_codigo: str | None = None,
) -> Baseline:
    """Fotografa schema e agregados num único snapshot de leitura sanitizado."""
    _ = db_path  # mantido por compatibilidade; mtime não representa fatos presentes no WAL
    agora = datetime.now(UTC).isoformat()
    with transacao(conn):
        versoes = [
            int(row["versao"])
            for row in conn.execute("SELECT versao FROM schema_version ORDER BY versao")
        ]
        schema = "\n".join(
            str(row["sql"] or "")
            for row in conn.execute(
                "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name"
            )
        )
        tabelas = (
            "fonte", "documento", "evento", "campanha", "llm_call", "varredura",
            "qa_rodada", "amostra_qa", "qa_julgamento", "calibracao_versao",
        )
        contadores = {
            nome: _contar(conn, f"SELECT COUNT(*) FROM {nome}")  # noqa: S608
            for nome in tabelas
        }
        contadores.update(
            {
                "eventos_propostos": _contar(
                    conn, "SELECT COUNT(*) FROM evento WHERE status_verificacao = 'proposto'"
                ),
                "eventos_ratificados": _contar(
                    conn, "SELECT COUNT(*) FROM evento WHERE status_verificacao = 'ratificado'"
                ),
                "eventos_sem_data": _contar(
                    conn, "SELECT COUNT(*) FROM evento WHERE data_inicio IS NULL"
                ),
                "fontes_ativas": _contar(conn, "SELECT COUNT(*) FROM fonte WHERE ativa = 1"),
                "qa_pendentes": _contar(
                    conn,
                    "SELECT COUNT(*) FROM amostra_qa WHERE estado IN ('pendente','em_revisao')",
                ),
                "calibracoes_ativas": _contar(conn, "SELECT COUNT(*) FROM calibracao_ativa"),
                "alvos_fronteira": _contar(conn, "SELECT COUNT(*) FROM alvo_fronteira"),
                "alvos_fronteira_observados": _contar(
                    conn, "SELECT COUNT(*) FROM alvo_fronteira WHERE n_observacoes > 0"
                ),
                "consultas_fronteira": _contar(
                    conn, "SELECT COUNT(*) FROM alvo_fronteira WHERE modalidade = 'consulta'"
                ),
                "consultas_observadas": _contar(
                    conn,
                    "SELECT COUNT(*) FROM alvo_fronteira "
                    "WHERE modalidade = 'consulta' AND n_observacoes > 0",
                ),
            }
        )
        distribuicoes = {
            "documentos_por_idioma": _distribuicao(
                conn,
                """SELECT COALESCE(NULLIF(trim(idioma), ''), 'desconhecido'), COUNT(*)
                   FROM documento GROUP BY 1 ORDER BY 1""",
            ),
            "documentos_por_dominio": _distribuicao(
                conn,
                """SELECT COALESCE(NULLIF(trim(dominio), ''), 'desconhecido'), COUNT(*)
                   FROM documento GROUP BY 1 ORDER BY 1""",
            ),
            "eventos_por_numero_documentos": _distribuicao(
                conn,
                """SELECT CAST(n_documentos AS TEXT), COUNT(*) FROM (
                     SELECT e.id, COUNT(d.id) AS n_documentos
                     FROM evento e LEFT JOIN documento d ON d.evento_id = e.id
                     GROUP BY e.id
                   ) GROUP BY n_documentos ORDER BY n_documentos""",
            ),
        }

    artefatos = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(config_paths)
        if path.is_file()
    }
    config = b"".join(path.read_bytes() for path in sorted(config_paths) if path.is_file())
    return Baseline(
        gerado_em=agora, tipo_base=tipo_base, revisao_codigo=revisao_codigo,
        schema_versoes=versoes,
        hash_schema=hashlib.sha256(schema.encode()).hexdigest(),
        hash_config=hashlib.sha256(config).hexdigest() if config else None,
        hashes_artefatos=artefatos, contadores=contadores, distribuicoes=distribuicoes,
    )


def para_json(baseline: Baseline) -> str:
    return json.dumps(asdict(baseline), ensure_ascii=False, indent=2, sort_keys=True)
