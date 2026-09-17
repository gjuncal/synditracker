from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from synditracker.eval.protocol import (
    ProtocoloError,
    auditar_corpus,
    avaliar_recuperacao,
    carregar_corpus,
    carregar_universo_recuperacao,
)


def _documento(path: Path, id_: str, *, idioma: str = "pt", positivo: bool = True) -> None:
    path.write_text(
        json.dumps(
            {
                "id": id_,
                "documento_texto": "Texto bruto coletado.",
                "documento_idioma": idioma,
                "fonte_url": f"https://example.org/{id_}",
                "fonte_publisher": "Exemplo",
                "tier1_esperado": positivo,
            }
        ),
        encoding="utf-8",
    )


def _manifesto(itens: list[dict[str, object]]) -> dict[str, object]:
    return {
        "nome": "piloto",
        "versao": "0.1.0",
        "criado_em": "2026-09-06T10:00:00-03:00",
        "congelado_em": None,
        "dupla_codificacao_probabilistica": False,
        "notas": "fixture",
        "itens": itens,
    }


def _item(id_: str, *, particao: str = "ajuste", positivo: bool = True) -> dict[str, object]:
    return {
        "id": id_,
        "arquivo": f"{id_}.json",
        "particao": particao,
        "familia_documental_id": f"familia-{id_}",
        "evento_id": f"evento-{id_}" if positivo else None,
        "campanha_id": None,
        "idioma": "pt",
        "tipo_fonte": "sindical_pequena",
        "origem_rotulo": "humano",
        "texto_origem": "pipeline_bruto",
        "evidencia_suficiente": True,
        "positivo": positivo,
        "revisores": ["humano:a"],
    }


def test_corpus_carrega_documentos_e_produz_hash_estavel(tmp_path: Path) -> None:
    _documento(tmp_path / "a.json", "a")
    path = tmp_path / "manifesto.yaml"
    path.write_text(yaml.safe_dump(_manifesto([_item("a")])), encoding="utf-8")

    primeiro = carregar_corpus(path)
    segundo = carregar_corpus(path)

    assert primeiro.manifesto_hash == segundo.manifesto_hash
    assert primeiro.documentos[0][1].id == "a"


def test_corpus_recusa_familia_que_vaza_entre_particoes(tmp_path: Path) -> None:
    _documento(tmp_path / "a.json", "a")
    _documento(tmp_path / "b.json", "b")
    a = _item("a", particao="ajuste")
    b = _item("b", particao="teste")
    b["familia_documental_id"] = a["familia_documental_id"]
    path = tmp_path / "manifesto.yaml"
    path.write_text(yaml.safe_dump(_manifesto([a, b])), encoding="utf-8")

    with pytest.raises(ProtocoloError, match="atravessa partições"):
        carregar_corpus(path)


def test_corpus_recusa_rotulo_que_diverge_do_documento(tmp_path: Path) -> None:
    _documento(tmp_path / "a.json", "a", positivo=False)
    path = tmp_path / "manifesto.yaml"
    path.write_text(yaml.safe_dump(_manifesto([_item("a", positivo=True)])), encoding="utf-8")

    with pytest.raises(ProtocoloError, match="rótulo binário"):
        carregar_corpus(path)


def test_auditoria_nao_promove_gold_incompleto_a_piloto(tmp_path: Path) -> None:
    _documento(tmp_path / "a.json", "a")
    path = tmp_path / "manifesto.yaml"
    path.write_text(yaml.safe_dump(_manifesto([_item("a")])), encoding="utf-8")

    auditoria = auditar_corpus(carregar_corpus(path))

    assert auditoria.pronto_para_piloto is False
    assert any("200 documentos" in pendencia for pendencia in auditoria.pendencias_piloto)
    assert any("positivos e negativos" in pendencia for pendencia in auditoria.pendencias_piloto)


def test_recuperacao_usa_universo_congelado_e_estratifica_idade(tmp_path: Path) -> None:
    path = tmp_path / "recuperacao.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "nome": "referencia-independente",
                "versao": "1.0.0",
                "janela_inicio": "2025-01-01",
                "janela_fim": "2026-12-31",
                "congelado_em": "2026-09-01T00:00:00Z",
                "limitacoes_selecao": "Somente eventos das fontes A e B.",
                "eventos": [
                    {
                        "id": "novo",
                        "data_evento": "2026-08-20",
                        "grupo_id": "g1",
                        "fontes_independentes": ["https://a.example/novo"],
                    },
                    {
                        "id": "antigo",
                        "data_evento": "2025-01-10",
                        "grupo_id": "g2",
                        "fontes_independentes": ["https://b.example/antigo"],
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    universo = carregar_universo_recuperacao(path)

    relatorio = avaliar_recuperacao(
        universo,
        {"novo"},
        avaliado_em=date(2026, 9, 6),
        orcamento="200 fetches / USD 1.00",
    )

    assert relatorio.recall_referencia == pytest.approx(0.5)
    assert relatorio.ids_nao_encontrados == ("antigo",)
    assert [(faixa.faixa, faixa.encontrados, faixa.total) for faixa in relatorio.por_idade] == [
        ("0-30d", 1, 1),
        ("366d+", 0, 1),
    ]


def test_recuperacao_recusa_achado_fora_da_referencia(tmp_path: Path) -> None:
    path = tmp_path / "recuperacao.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "nome": "u",
                "versao": "1",
                "janela_inicio": "2026-01-01",
                "janela_fim": "2026-12-31",
                "congelado_em": "2026-09-01T00:00:00Z",
                "limitacoes_selecao": "fixture",
                "eventos": [],
            }
        ),
        encoding="utf-8",
    )
    universo = carregar_universo_recuperacao(path)

    with pytest.raises(ProtocoloError, match="não pertencem"):
        avaliar_recuperacao(
            universo, {"fora"}, avaliado_em=date(2026, 9, 6), orcamento="fixture"
        )
