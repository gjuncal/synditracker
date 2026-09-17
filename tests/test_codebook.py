from __future__ import annotations

from pathlib import Path

import pytest

from synditracker.coding.codebook import CodebookError, load_codebook
from synditracker.settings import get_settings


def test_carrega_codebook_real_v0_1_1() -> None:
    settings = get_settings()
    codebook = load_codebook(settings.codebook_path)
    assert codebook.versao == "0.1.1"
    assert codebook.regras_desambiguacao
    assert codebook.granularidade_decidida is True, (
        "M0 fechou o bloqueio §10.1 em 2026-08-04 — granularidade híbrida"
    )
    assert "outro" in codebook.valores_camada_a()
    assert {"estrutural", "associativo", "institucional", "societal"} == codebook.valores_camada_b()
    assert {"articulacao", "intermediacao"} <= codebook.valores_camada_c()

    # todo item de camada_a tem definição real e ao menos 1 exemplo positivo (M0
    # critério de aceite: nada de categoria vazia sem orientação para o codificador)
    for item in codebook.camada_a:
        if item.id != "outro":
            assert item.exemplos_positivos, f"{item.id} sem exemplo positivo"

    assert codebook.confiabilidade.metrica_alpha["variante"] == "soft_match"
    assert codebook.confiabilidade.granularidade["decisao"] == "hibrida"


def test_granularidade_hibrida_recurso_base_sempre_presente_subdim_opcional() -> None:
    codebook = load_codebook(get_settings().codebook_path)

    estrutural = codebook.recurso_camada_b("estrutural")
    assert estrutural is not None
    assert {s.id for s in estrutural.subdimensoes} == {
        "marketplace_bargaining",
        "workplace_bargaining",
    }
    assert codebook.subdimensao_valida("estrutural", "workplace_bargaining") is True
    assert codebook.subdimensao_valida("estrutural", "coesao") is False

    # institucional não tem subdimensão consolidada na literatura de referência —
    # continua válido como recurso "só de nível geral"
    assert codebook.subdimensoes_de("institucional") == []


def test_arquivo_inexistente_levanta_codebook_error(tmp_path: Path) -> None:
    with pytest.raises(CodebookError):
        load_codebook(tmp_path / "nao-existe.yaml")


def test_ids_duplicados_na_camada_a_sao_rejeitados(tmp_path: Path) -> None:
    ruim = tmp_path / "codebook.yaml"
    ruim.write_text(
        """
versao: "0.0.0-teste"
camada_a:
  - id: greve_total
    rotulo_pt: "Greve total"
    definicao: "..."
  - id: greve_total
    rotulo_pt: "Duplicado"
    definicao: "..."
camada_b:
  modos: [mobiliza, constroi, converte]
  recursos: []
camada_c:
  capacidades: []
confiabilidade: {}
""",
        encoding="utf-8",
    )
    with pytest.raises(CodebookError):
        load_codebook(ruim)


def test_ids_de_subdimensao_repetidos_entre_recursos_sao_rejeitados(tmp_path: Path) -> None:
    ruim = tmp_path / "codebook.yaml"
    ruim.write_text(
        """
versao: "0.0.0-teste"
camada_a: []
camada_b:
  modos: [mobiliza, constroi, converte]
  recursos:
    - id: estrutural
      rotulo_pt: "Poder estrutural"
      definicao: "..."
      subdimensoes:
        - id: x
          rotulo_pt: "X"
          definicao: "..."
    - id: associativo
      rotulo_pt: "Poder associativo"
      definicao: "..."
      subdimensoes:
        - id: x
          rotulo_pt: "X duplicado em outro recurso"
          definicao: "..."
camada_c:
  capacidades: []
confiabilidade: {}
""",
        encoding="utf-8",
    )
    with pytest.raises(CodebookError):
        load_codebook(ruim)
