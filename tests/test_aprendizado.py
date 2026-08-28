"""Passos 0-2 do laço de aprendizado com o revisor (sessão de 2026-08-27).

Passo 0 — `llm_call.prompt_versao` identifica o INSTRUMENTO, não o nome do arquivo.
Passo 1 — a ratificação humana grava o PORQUÊ (nota) e a evidência (span).
Passo 2 — ratificação vira calibração de confiança, que vira roteamento.

Os três são pré-requisito de qualquer few-shot aprendido, e nenhum depende dele.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from synditracker.coding.codebook import load_codebook
from synditracker.coding.pra_classifier import versao_prompt_camada_b, versao_prompt_camada_c
from synditracker.db import repo
from synditracker.llm.prompts import PromptError, versao
from synditracker.sort.calibration import (
    DESCONTO_SEM_CALIBRACAO,
    MIN_PARES_CALIBRACAO,
    Calibracao,
    CalibracaoInsuficiente,
    aplicar_ou_descontar,
    treinar,
)
from synditracker.sort.classifier import versao_prompt

PROMPTS_REAIS = Path("config/sindical/prompts")
CODEBOOK_REAL = Path("config/sindical/codebook.yaml")


# ────────────────────────── Passo 0: versão do prompt ──────────────────────────


def test_versao_e_estavel_entre_chamadas() -> None:
    """Se o hash variasse entre chamadas com a mesma entrada, toda linha de `llm_call`
    reportaria um instrumento diferente e o campo não serviria para nada."""
    a = versao(PROMPTS_REAIS, "tier1_triagem.jinja")
    b = versao(PROMPTS_REAIS, "tier1_triagem.jinja")
    assert a == b
    assert a.startswith("tier1_triagem.jinja@")


def test_versao_muda_quando_o_template_muda(tmp_path: Path) -> None:
    (tmp_path / "t.jinja").write_text("instrução A {{ texto }}", encoding="utf-8")
    antes = versao(tmp_path, "t.jinja")
    (tmp_path / "t.jinja").write_text("instrução B {{ texto }}", encoding="utf-8")
    assert versao(tmp_path, "t.jinja") != antes


def test_versao_muda_quando_o_contexto_estavel_muda(tmp_path: Path) -> None:
    """O caso que o nome do arquivo NUNCA capturava: editar a definição de uma categoria
    no codebook muda o classificador sem tocar no .jinja."""
    (tmp_path / "t.jinja").write_text("{{ categorias }}", encoding="utf-8")
    a = versao(tmp_path, "t.jinja", {"categorias": [{"id": "greve_total"}]})
    b = versao(tmp_path, "t.jinja", {"categorias": [{"id": "greve_parcial"}]})
    assert a != b


def test_versao_ignora_ordem_das_chaves_do_contexto(tmp_path: Path) -> None:
    """`sort_keys=True` — dois dicts equivalentes não podem inventar uma troca de
    instrumento que não houve."""
    (tmp_path / "t.jinja").write_text("x", encoding="utf-8")
    assert versao(tmp_path, "t.jinja", {"a": 1, "b": 2}) == versao(
        tmp_path, "t.jinja", {"b": 2, "a": 1}
    )


def test_versao_de_template_ausente_levanta_prompt_error(tmp_path: Path) -> None:
    with pytest.raises(PromptError):
        versao(tmp_path, "nao_existe.jinja")


def test_versao_dos_tiers_reais_sao_distintas() -> None:
    """Cada tier tem que ser distinguível no `llm_call` — se dois colidissem, medir um
    seria medir o outro."""
    codebook = load_codebook(CODEBOOK_REAL)
    versoes = {
        versao(PROMPTS_REAIS, "tier1_triagem.jinja"),
        versao(PROMPTS_REAIS, "tier2_extracao.jinja"),
        versao_prompt(codebook=codebook, prompts_dir=PROMPTS_REAIS, prompt_nome="sorter.jinja"),
        versao_prompt_camada_b(
            codebook=codebook, prompts_dir=PROMPTS_REAIS, prompt_nome="camada_b.jinja"
        ),
        versao_prompt_camada_c(
            codebook=codebook, prompts_dir=PROMPTS_REAIS, prompt_nome="camada_c.jinja"
        ),
    }
    assert len(versoes) == 5


# ────────────────────────── Passo 1: nota na codificação ──────────────────────────


def test_migracao_007_cria_nota_e_calibracao(migrated_conn: sqlite3.Connection) -> None:
    colunas = {row["name"] for row in migrated_conn.execute("PRAGMA table_info(codificacao)")}
    assert "nota" in colunas
    tabelas = {
        row["name"]
        for row in migrated_conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "calibracao" in tabelas


def _evento_com_codificacao(conn: sqlite3.Connection, *, valor_llm: str, confianca: float) -> int:
    evento_id = repo.inserir_evento(
        conn,
        tipo_repertorio=valor_llm,
        data_inicio="2025-01-01",
        data_fim=None,
        escala=None,
        criado_em="2025-01-01T00:00:00Z",
        criado_por="pipeline:teste",
    )
    repo.upsert_codificador(conn, id="pipeline:teste", tipo="llm", rotulo="teste")
    repo.inserir_codificacao(
        conn,
        evento_id=evento_id,
        camada="A",
        valor=valor_llm,
        codificador_id="pipeline:teste",
        confianca=confianca,
        codebook_versao="0.1.0",
        criado_em="2025-01-01T00:00:00Z",
    )
    return evento_id


def test_nota_persiste_e_volta_na_leitura(migrated_conn: sqlite3.Connection) -> None:
    evento_id = _evento_com_codificacao(migrated_conn, valor_llm="greve_total", confianca=0.9)
    repo.upsert_codificador(migrated_conn, id="humano:ana", tipo="humano", rotulo="ana")
    repo.inserir_codificacao(
        migrated_conn,
        evento_id=evento_id,
        camada="A",
        valor="campanha_denuncia",
        codificador_id="humano:ana",
        codebook_versao="0.1.0",
        criado_em="2025-01-02T00:00:00Z",
        nota="não é coalizão — o texto só nomeia ONGs, nenhum sindicato",
    )
    codificacoes = repo.codificacoes_de_evento(migrated_conn, evento_id, camada="A")
    notas = [c.nota for c in codificacoes]
    assert None in notas  # a do pipeline continua sem nota
    assert "nenhum sindicato" in "".join(n for n in notas if n)


def test_codificacao_sem_nota_continua_valida(migrated_conn: sqlite3.Connection) -> None:
    """O backlog inteiro foi ratificado antes deste campo existir — NULL tem que ser um
    estado legítimo, não um buraco."""
    evento_id = _evento_com_codificacao(migrated_conn, valor_llm="greve_total", confianca=0.5)
    codificacoes = repo.codificacoes_de_evento(migrated_conn, evento_id, camada="A")
    assert codificacoes[0].nota is None


# ────────────────────────── Passo 2: calibração ──────────────────────────


def _ratificar(
    conn: sqlite3.Connection, evento_id: int, *, valor_humano: str, quando: str
) -> None:
    repo.upsert_codificador(conn, id="humano:ana", tipo="humano", rotulo="ana")
    repo.inserir_codificacao(
        conn,
        evento_id=evento_id,
        camada="A",
        valor=valor_humano,
        codificador_id="humano:ana",
        codebook_versao="0.1.0",
        criado_em=quando,
    )
    repo.ratificar_evento(conn, evento_id, status="ratificado", tipo_repertorio=valor_humano)


def test_pares_calibracao_compara_llm_com_humano(migrated_conn: sqlite3.Connection) -> None:
    acertou = _evento_com_codificacao(migrated_conn, valor_llm="greve_total", confianca=0.9)
    _ratificar(migrated_conn, acertou, valor_humano="greve_total", quando="2025-01-02T00:00:00Z")
    errou = _evento_com_codificacao(migrated_conn, valor_llm="coalizao_com_ong", confianca=0.6)
    _ratificar(
        migrated_conn, errou, valor_humano="campanha_denuncia", quando="2025-01-02T00:00:00Z"
    )

    pares = repo.pares_calibracao_repertorio(migrated_conn)
    assert sorted(pares) == [(0.6, False), (0.9, True)]


def test_pares_calibracao_usa_codificacao_e_nao_o_rotulo_sobrescrito(
    migrated_conn: sqlite3.Connection,
) -> None:
    """`ratificar_evento` SOBRESCREVE `evento.tipo_repertorio`. Se a função lesse dali,
    toda correção humana viraria um "acerto" do modelo — o pior erro possível aqui,
    porque a calibração ficaria otimista exatamente onde o modelo erra."""
    evento_id = _evento_com_codificacao(
        migrated_conn, valor_llm="coalizao_com_ong", confianca=0.95
    )
    _ratificar(
        migrated_conn, evento_id, valor_humano="campanha_denuncia", quando="2025-01-02T00:00:00Z"
    )
    evento = repo.obter_evento(migrated_conn, evento_id)
    assert evento is not None and evento.tipo_repertorio == "campanha_denuncia"
    assert repo.pares_calibracao_repertorio(migrated_conn) == [(0.95, False)]


def test_pares_calibracao_ignora_evento_nao_ratificado(
    migrated_conn: sqlite3.Connection,
) -> None:
    evento_id = _evento_com_codificacao(migrated_conn, valor_llm="greve_total", confianca=0.8)
    repo.upsert_codificador(migrated_conn, id="humano:ana", tipo="humano", rotulo="ana")
    repo.inserir_codificacao(
        migrated_conn,
        evento_id=evento_id,
        camada="A",
        valor="greve_total",
        codificador_id="humano:ana",
        codebook_versao="0.1.0",
        criado_em="2025-01-02T00:00:00Z",
    )
    repo.ratificar_evento(
        migrated_conn, evento_id, status="rejeitado", tipo_repertorio="greve_total"
    )
    assert repo.pares_calibracao_repertorio(migrated_conn) == []


def test_pares_calibracao_pega_so_a_ultima_de_cada_lado(
    migrated_conn: sqlite3.Connection,
) -> None:
    """Recodificar não pode multiplicar o peso de um evento na calibração."""
    evento_id = _evento_com_codificacao(migrated_conn, valor_llm="greve_total", confianca=0.4)
    repo.inserir_codificacao(
        migrated_conn,
        evento_id=evento_id,
        camada="A",
        valor="paralisacao",
        codificador_id="pipeline:teste",
        confianca=0.7,
        codebook_versao="0.1.0",
        criado_em="2025-01-01T12:00:00Z",
    )
    _ratificar(migrated_conn, evento_id, valor_humano="greve_total", quando="2025-01-02T00:00:00Z")
    _ratificar(migrated_conn, evento_id, valor_humano="paralisacao", quando="2025-01-03T00:00:00Z")
    assert repo.pares_calibracao_repertorio(migrated_conn) == [(0.7, True)]


def test_calibracao_ida_e_volta_no_banco(migrated_conn: sqlite3.Connection) -> None:
    repo.salvar_calibracao(
        migrated_conn,
        alvo="repertorio",
        xs=[0.1, 0.9],
        ys=[0.2, 0.8],
        n_treino=200,
        ece=0.04,
        treinada_em="2026-08-27T00:00:00Z",
    )
    lida = repo.carregar_calibracao(migrated_conn, "repertorio")
    assert lida is not None
    assert lida.xs == (0.1, 0.9) and lida.ys == (0.2, 0.8)
    assert lida.n_treino == 200 and lida.ece == pytest.approx(0.04)


def test_retreinar_substitui_em_vez_de_acumular(migrated_conn: sqlite3.Connection) -> None:
    for n in (200, 300):
        repo.salvar_calibracao(
            migrated_conn,
            alvo="repertorio",
            xs=[0.5],
            ys=[0.5],
            n_treino=n,
            ece=0.01,
            treinada_em="2026-08-27T00:00:00Z",
        )
    total = migrated_conn.execute("SELECT COUNT(*) AS n FROM calibracao").fetchone()["n"]
    assert total == 1
    lida = repo.carregar_calibracao(migrated_conn, "repertorio")
    assert lida is not None and lida.n_treino == 300


def test_calibracao_ausente_devolve_none(migrated_conn: sqlite3.Connection) -> None:
    assert repo.carregar_calibracao(migrated_conn, "repertorio") is None


def test_aplicar_ou_descontar_sem_calibracao_e_o_comportamento_antigo() -> None:
    """Bit-a-bit igual a antes deste passo em qualquer banco sem calibração treinada."""
    assert aplicar_ou_descontar(None, 1.0) == DESCONTO_SEM_CALIBRACAO
    assert aplicar_ou_descontar(None, 0.3) == pytest.approx(0.3)


def test_aplicar_ou_descontar_com_calibracao_pode_passar_do_teto() -> None:
    """O ponto do passo 2: com evidência medida, confiança alta deixa de ser truncada."""
    cal = Calibracao(alvo="repertorio", xs=(0.0, 1.0), ys=(0.0, 1.0), n_treino=200, ece=0.0)
    assert aplicar_ou_descontar(cal, 1.0) == pytest.approx(1.0)
    assert aplicar_ou_descontar(cal, 1.0) > DESCONTO_SEM_CALIBRACAO


def test_treinar_recusa_amostra_pequena() -> None:
    with pytest.raises(CalibracaoInsuficiente):
        treinar([(0.9, True)] * (MIN_PARES_CALIBRACAO - 1), alvo="repertorio")
