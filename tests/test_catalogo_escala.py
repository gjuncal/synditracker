"""Aceite de escala do C0.4 com página completa e relações multivalor."""

from __future__ import annotations

import math
from pathlib import Path
from time import perf_counter

from starlette.testclient import TestClient

from synditracker.db.connection import connect, transacao
from synditracker.db.migrate import apply_migrations
from synditracker.review.app import create_app
from synditracker.settings import Settings, get_settings


def _semear_catalogo(path: Path, *, total: int = 10_000) -> None:
    conn = connect(path)
    apply_migrations(conn)
    agora = "2026-09-06T12:00:00+00:00"
    with transacao(conn, imediata=True):
        conn.executemany(
            """INSERT INTO fonte
               (id, slug, url, publisher, idioma, tier, cadencia_h)
               VALUES (?, ?, ?, ?, ?, 1, 24)""",
            (
                (
                    indice,
                    f"fonte-{indice}",
                    f"https://fonte-{indice}.test",
                    f"Editora {indice}",
                    ("pt", "en", "es", "de")[indice % 4],
                )
                for indice in range(1, 21)
            ),
        )
        conn.executemany(
            """INSERT INTO evento
               (id, tipo_repertorio, data_inicio, status_verificacao, criado_em, criado_por)
               VALUES (?, ?, ?, ?, ?, 'carga-c0')""",
            (
                (
                    indice,
                    ("greve_total", "paralisacao", "campanha_denuncia")[indice % 3],
                    f"202{indice % 6}-{indice % 12 + 1:02d}-{indice % 27 + 1:02d}",
                    ("proposto", "ratificado", "rejeitado")[indice % 3],
                    agora,
                )
                for indice in range(1, total + 1)
            ),
        )
        conn.executemany(
            "INSERT INTO evento_local (evento_id, pais) VALUES (?, ?)",
            (
                (indice, ("BR", "DE", "IN", "US")[indice % 4])
                for indice in range(1, total + 1)
            ),
        )
        conn.executemany(
            "INSERT INTO evento_local (evento_id, pais) VALUES (?, 'FR')",
            ((indice,) for indice in range(10, total + 1, 10)),
        )
        conn.executemany(
            """INSERT INTO documento
               (id, fonte_id, url_canonica, content_hash, titulo, texto, idioma,
                coletado_em, evento_id, dominio)
               VALUES (?, ?, ?, ?, ?, 'texto de carga', ?, ?, ?, ?)""",
            (
                (
                    indice,
                    indice % 20 + 1,
                    f"https://noticias-{indice % 50}.test/{indice}",
                    f"carga-{indice}",
                    f"Documento {indice}",
                    ("pt", "en", "es", "de")[indice % 4],
                    agora,
                    indice,
                    f"noticias-{indice % 50}.test",
                )
                for indice in range(1, total + 1)
            ),
        )
    conn.close()


def test_pagina_completa_p95_abaixo_de_um_segundo_em_10_mil_eventos(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "catalogo-10k.db"
    _semear_catalogo(db_path)
    base = get_settings()
    settings = Settings(config_dir=base.config_dir, data_dir=tmp_path, db_path=db_path)

    conn = connect(db_path)
    plano = conn.execute(
        """EXPLAIN QUERY PLAN
           SELECT e.id FROM v_evento_catalogo e
           WHERE EXISTS (
             SELECT 1 FROM evento_local el
             WHERE el.evento_id = e.id AND lower(el.pais) = lower('BR')
           )"""
    ).fetchall()
    detalhes = " ".join(str(row["detail"]) for row in plano)
    assert (
        "idx_evento_local_catalogo_pais" in detalhes
        or "sqlite_autoindex_evento_local_1" in detalhes
    )
    conn.close()

    cliente = TestClient(
        create_app(settings, codificador_id="humano:carga", codificador_rotulo="Carga C0")
    )
    url = "/explorar?pais=BR&idioma=pt&por_pagina=25&ordenar=data&direcao=desc"
    duracoes: list[float] = []
    for _ in range(6):
        inicio = perf_counter()
        resposta = cliente.get(url)
        duracoes.append(perf_counter() - inicio)
        assert resposta.status_code == 200
        assert "10.000" not in resposta.text  # o recorte deve ser menor que o universo

    # A primeira leitura representa cache frio; as cinco seguintes medem o estado
    # aquecido normal da aplicação. Com cinco amostras, p95 conservador é o máximo.
    aquecidas = sorted(duracoes[1:])
    p95 = aquecidas[math.ceil(0.95 * len(aquecidas)) - 1]
    assert p95 < 1.0, f"p95 da página completa foi {p95:.3f}s: {duracoes}"
