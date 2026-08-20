"""Armazenamento de HTML bruto. IMPLEMENTACAO_DESCOBERTA.md §5.2.

`documento.html_bruto_path` existe no DDL desde o M1 e nunca foi escrito. Com a escada de
extração (extract/ladder.py) isso deixa de ser opcional: é sobre o HTML arquivado que os
seletores são induzidos e revalidados (M2.8) — sem arquivo bruto não há canário nem
reindução, e re-buscar a página para reprocessar é lento e indelicado com a fonte.

Layout: <base>/<dominio>/<YYYY>/<MM>/<content_hash>.html.gz
"""

from __future__ import annotations

import gzip
import re
from datetime import datetime
from pathlib import Path

_DOMINIO_SANITIZADO = re.compile(r"[^a-z0-9.-]+")
_MAX_LEN_DOMINIO = 100


def _sanitizar_dominio(dominio: str) -> str:
    """`dominio` vira componente de caminho de arquivo — domínio hostil com `../` ou `/`
    seria path traversal na máquina que roda a varredura. Só `[a-z0-9.-]` sobrevive."""
    limpo = _DOMINIO_SANITIZADO.sub("_", dominio.lower())
    limpo = limpo.strip("._") or "desconhecido"
    return limpo[:_MAX_LEN_DOMINIO]


def caminho_para(base: Path, dominio: str, content_hash: str, quando: datetime) -> Path:
    dominio_seguro = _sanitizar_dominio(dominio)
    return (
        base
        / dominio_seguro
        / f"{quando.year:04d}"
        / f"{quando.month:02d}"
        / f"{content_hash}.html.gz"
    )


def arquivar(base: Path, dominio: str, content_hash: str, quando: datetime, corpo: bytes) -> Path:
    """Idempotente: mesmo hash não regrava. Retorna o caminho RELATIVO a `base` — caminho
    absoluto no banco quebraria ao mover o diretório de dados entre máquinas."""
    caminho = caminho_para(base, dominio, content_hash, quando)
    if not caminho.exists():
        caminho.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(caminho, "wb", compresslevel=6) as f:
            f.write(corpo)
    return caminho.relative_to(base)


def ler(base: Path, caminho_relativo: Path | str) -> bytes:
    caminho = base / caminho_relativo
    with gzip.open(caminho, "rb") as f:
        return f.read()
