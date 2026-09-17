from __future__ import annotations

import json
from pathlib import Path

import pytest

from synditracker.coding.codebook import load_codebook
from synditracker.eval.harness import GoldError, GoldEvento, avaliar_tier1, carregar_gold
from synditracker.settings import get_settings

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_carregar_gold_diretorio_ausente_retorna_lista_vazia(tmp_path: Path) -> None:
    assert carregar_gold(tmp_path / "nao-existe") == []


def test_carregar_gold_pasta_eventos_vazia_retorna_lista_vazia(tmp_path: Path) -> None:
    (tmp_path / "eventos").mkdir()
    assert carregar_gold(tmp_path) == []


def test_carregar_gold_le_eventos_reais(tmp_path: Path) -> None:
    eventos_dir = tmp_path / "eventos"
    eventos_dir.mkdir()
    (eventos_dir / "evento1.json").write_text(
        json.dumps(
            {
                "id": "evento1",
                "documento_texto": "Trabalhadores da Amazon entraram em greve em Cajamar.",
                "documento_titulo": "Greve na Amazon",
                "documento_idioma": "pt",
                "fonte_url": "https://example.org/greve-amazon-cajamar",
                "fonte_publisher": "Exemplo News",
                "tier1_esperado": True,
            }
        ),
        encoding="utf-8",
    )
    eventos = carregar_gold(tmp_path)
    assert len(eventos) == 1
    assert eventos[0].id == "evento1"
    assert eventos[0].tier1_esperado is True


def test_carregar_gold_json_invalido_levanta_gold_error(tmp_path: Path) -> None:
    eventos_dir = tmp_path / "eventos"
    eventos_dir.mkdir()
    (eventos_dir / "ruim.json").write_text(json.dumps({"id": "x"}), encoding="utf-8")
    with pytest.raises(GoldError):
        carregar_gold(tmp_path)


def _evento(id_: str, esperado: bool = True) -> GoldEvento:
    return GoldEvento(
        id=id_,
        documento_texto="texto qualquer",
        fonte_url="https://example.org/teste",
        fonte_publisher="Exemplo News",
        tier1_esperado=esperado,
    )


def test_avaliar_tier1_lista_vazia() -> None:
    relatorio = avaliar_tier1([], lambda e: True)
    assert relatorio.total == 0
    assert relatorio.recall is None


def test_avaliar_tier1_todos_corretos() -> None:
    gold = [_evento("a"), _evento("b"), _evento("c")]
    relatorio = avaliar_tier1(gold, lambda e: True)
    assert relatorio.corretos == 3
    assert relatorio.recall == pytest.approx(1.0)
    assert relatorio.falhas == ()


def test_avaliar_tier1_marca_falhas() -> None:
    gold = [_evento("a"), _evento("b"), _evento("c")]

    def _classificar(evento: GoldEvento) -> bool:
        return evento.id != "b"  # "b" sempre erra

    relatorio = avaliar_tier1(gold, _classificar)
    assert relatorio.corretos == 2
    assert relatorio.recall == pytest.approx(2 / 3)
    assert relatorio.falhas == ("b",)


def test_avaliar_tier1_calcula_matriz_com_negativos() -> None:
    gold = [
        _evento("tp", True),
        _evento("fn", True),
        _evento("tn", False),
        _evento("fp", False),
    ]

    relatorio = avaliar_tier1(gold, lambda evento: evento.id in {"tp", "fp"})

    assert (relatorio.tp, relatorio.fp, relatorio.tn, relatorio.fn) == (1, 1, 1, 1)
    assert relatorio.precisao == pytest.approx(0.5)
    assert relatorio.recall == pytest.approx(0.5)
    assert relatorio.f1 == pytest.approx(0.5)
    assert relatorio.acuracia == pytest.approx(0.5)


def test_avaliar_tier1_conta_erro_como_abstencao_sem_inflar_recall() -> None:
    gold = [_evento("ok", True), _evento("erro-positivo", True), _evento("erro-negativo", False)]

    def _classificar(evento: GoldEvento) -> bool:
        if evento.id.startswith("erro"):
            raise RuntimeError("timeout")
        return True

    relatorio = avaliar_tier1(gold, _classificar)

    assert relatorio.tp == 1
    assert relatorio.abstencoes_positivas == 1
    assert relatorio.abstencoes_negativas == 1
    assert relatorio.recall == pytest.approx(0.5)
    assert relatorio.recall_respostas_validas == pytest.approx(1.0)
    assert relatorio.cobertura == pytest.approx(1 / 3)


def test_gold_real_bate_criterio_de_aceite_do_m0() -> None:
    """IMPLEMENTATION_PLAN.md §7 M0: 'outro' em <20% dos eventos, senão o codebook
    está errado. Trava isso como regressão — se alguém adicionar eventos ao gold/ e
    estourar o limiar, o teste avisa em vez de deixar passar em silêncio. Ver
    gold/README.md para o protocolo de verificação e a proveniência de cada evento."""
    gold = carregar_gold(REPO_ROOT / "gold")
    assert len(gold) >= 30, "gold/eventos/*.json não deveria encolher abaixo do M0"

    codebook = load_codebook(get_settings().codebook_path)
    validos = codebook.valores_camada_a()

    com_camada_a = [e for e in gold if e.tier2_esperado is not None]
    for evento in com_camada_a:
        assert evento.tier2_esperado.tipo_repertorio in validos, (
            f"{evento.id}: tipo_repertorio fora do vocabulário do codebook"
        )
        assert evento.fonte_url, f"{evento.id}: gold sem fonte_url — não é checável"

    outros = sum(1 for e in com_camada_a if e.tier2_esperado.tipo_repertorio == "outro")
    taxa_outro = outros / len(com_camada_a)
    assert taxa_outro < 0.20, f"'outro' em {taxa_outro:.0%} dos eventos — codebook mal calibrado"

    ids = [e.id for e in gold]
    assert len(ids) == len(set(ids)), "ids de gold duplicados"
