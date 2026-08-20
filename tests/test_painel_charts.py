from __future__ import annotations

from synditracker.review.painel.charts import ItemBarra, barra_horizontal, serie_temporal


def test_barra_horizontal_vazia_mostra_sem_dados() -> None:
    svg = barra_horizontal([])
    assert "sem dados" in svg
    assert svg.startswith("<svg")


def test_barra_horizontal_produz_um_rect_por_item() -> None:
    svg = barra_horizontal([ItemBarra(rotulo="a", valor=10), ItemBarra(rotulo="b", valor=5)])
    assert svg.count("<rect") == 2


def test_barra_horizontal_destaque_usa_cor_warn() -> None:
    svg = barra_horizontal([ItemBarra(rotulo="a", valor=10, destaque=True)])
    assert "var(--warn)" in svg
    assert "var(--accent)" not in svg.split("<rect")[1]


def test_serie_temporal_vazia_mostra_sem_dados() -> None:
    assert "sem dados" in serie_temporal([])


def test_serie_temporal_produz_polyline() -> None:
    svg = serie_temporal([("2026-W01", 1), ("2026-W02", 5), ("2026-W03", 3)])
    assert "<polyline" in svg
    assert svg.count("<circle") == 3


def test_svg_e_valido_o_bastante_para_ter_viewbox() -> None:
    svg = barra_horizontal([ItemBarra(rotulo="a", valor=1)])
    assert 'viewBox="0 0' in svg
