from __future__ import annotations

from pathlib import Path

import pytest

from synditracker.filter.gazetteer import GazetteerError, load_gazetteer
from synditracker.settings import get_settings


def test_carrega_gazetteer_real() -> None:
    settings = get_settings()
    gazetteer = load_gazetteer(settings.gazetteer_path)
    assert gazetteer.version == 1
    nomes_empresa = {item.termo for item in gazetteer.empresas}
    assert "Amazon" in nomes_empresa
    nomes_ator = {item.termo for item in gazetteer.sindicatos_atores}
    assert "Make Amazon Pay" in nomes_ator
    for idioma in ("pt", "es", "en", "fr", "de", "it"):
        assert gazetteer.verbos_acao.get(idioma), f"faltam verbos para {idioma}"


def test_arquivo_inexistente_levanta_gazetteer_error(tmp_path: Path) -> None:
    with pytest.raises(GazetteerError):
        load_gazetteer(tmp_path / "nao-existe.yaml")


def test_gazetteer_sem_empresas_nem_atores_e_rejeitado(tmp_path: Path) -> None:
    ruim = tmp_path / "gazetteer.yaml"
    ruim.write_text(
        """
version: 1
escopo: "teste"
empresas: []
sindicatos_atores: []
verbos_acao:
  pt: [greve]
""",
        encoding="utf-8",
    )
    with pytest.raises(GazetteerError):
        load_gazetteer(ruim)


def test_gazetteer_sem_verbos_e_rejeitado(tmp_path: Path) -> None:
    ruim = tmp_path / "gazetteer.yaml"
    ruim.write_text(
        """
version: 1
escopo: "teste"
empresas: [{termo: "Amazon"}]
sindicatos_atores: []
verbos_acao:
  pt: []
""",
        encoding="utf-8",
    )
    with pytest.raises(GazetteerError):
        load_gazetteer(ruim)


def test_variantes_inclui_termo_e_aliases() -> None:
    from synditracker.filter.gazetteer import TermoComAliases

    item = TermoComAliases(termo="Amazon", aliases=["Amazon.com", "AMZN"])
    assert item.variantes() == ["Amazon", "Amazon.com", "AMZN"]
