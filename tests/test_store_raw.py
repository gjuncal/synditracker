"""IMPLEMENTACAO_DESCOBERTA.md §5.2 / §9 — round-trip e a armadilha de path traversal
via domínio hostil."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from synditracker.ingest.store_raw import arquivar, caminho_para, ler


def test_round_trip(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    caminho = arquivar(tmp_path, "exemplo.org", "abc123", quando, b"<html>conteudo</html>")
    assert ler(tmp_path, caminho) == b"<html>conteudo</html>"


def test_caminho_segue_o_layout_dominio_ano_mes(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    caminho = caminho_para(tmp_path, "exemplo.org", "abc123", quando)
    assert caminho == tmp_path / "exemplo.org" / "2026" / "08" / "abc123.html.gz"


def test_idempotente_nao_duplica_mesmo_hash(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    arquivar(tmp_path, "exemplo.org", "abc123", quando, b"primeira versao")
    caminho = arquivar(tmp_path, "exemplo.org", "abc123", quando, b"segunda versao ignorada")
    # segunda chamada não sobrescreve — o conteúdo arquivado continua sendo o primeiro
    assert ler(tmp_path, caminho) == b"primeira versao"


def test_caminho_retornado_e_relativo(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    caminho = arquivar(tmp_path, "exemplo.org", "abc123", quando, b"x")
    assert not caminho.is_absolute()


def test_dominio_malicioso_com_path_traversal_e_sanitizado(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    dominio_hostil = "../../../etc/passwd"
    caminho = arquivar(tmp_path, dominio_hostil, "abc123", quando, b"conteudo")
    resolvido = (tmp_path / caminho).resolve()
    # o arquivo real gravado tem que estar DENTRO de tmp_path, nunca fora
    assert tmp_path.resolve() in resolvido.parents
    assert ler(tmp_path, caminho) == b"conteudo"


def test_dominio_vazio_ou_so_pontos_cai_em_desconhecido(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    caminho = caminho_para(tmp_path, "...", "abc123", quando)
    assert caminho.parts[len(tmp_path.parts)] == "desconhecido"


def test_dominio_muito_longo_e_truncado(tmp_path: Path) -> None:
    quando = datetime(2026, 8, 5, tzinfo=UTC)
    dominio_longo = "a" * 300 + ".org"
    caminho = caminho_para(tmp_path, dominio_longo, "abc123", quando)
    componente_dominio = caminho.parts[len(tmp_path.parts)]
    assert len(componente_dominio) <= 100
