"""IMPLEMENTATION_PLAN.md §7 M7 — critério de aceite: ratificar um evento pela UI grava
`codificador_id` humano, `codebook_versao` e ≥1 span de proveniência; `e_transnacional`
só é escrito pela rota de campanha, nunca pelo pipeline."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from synditracker.coding.codebook import load_codebook
from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.review.app import create_app
from synditracker.sample import service as qa_service
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
    # data_dir em tmp_path: `ui_config_path`/`raw_data_dir` derivam dele, e sem
    # isolar o teste escreve no data/ real do repositório (era o caso — o
    # ui_config.json de quem roda a suíte era sobrescrito por
    # test_config_*). Com a coleta automática isso passou a ter dente:
    # `create_app` lê essa preferência e subiria uma thread de agendador por
    # app montado se a máquina do dev estivesse com a coleta ligada.
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "review.db"
    )


@pytest.fixture
def seeded(settings: Settings) -> dict[str, int]:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)

    conn.execute(
        "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
        "VALUES ('uni-global', 'https://example.org', 'UNI Global', 'en', 1, 6)"
    )
    fonte_id = conn.execute("SELECT id FROM fonte").fetchone()["id"]
    doc_id = repo.inserir_documento(
        conn,
        fonte_id=fonte_id,
        url_canonica="https://example.org/1",
        content_hash="h1",
        titulo="Amazon workers strike",
        texto="Workers at Amazon in Germany began a strike today over pay.",
        data_pub="2025-11-20",
        idioma="en",
        coletado_em=_agora(),
    )
    evento_id = repo.inserir_evento(
        conn,
        tipo_repertorio="greve_total",
        data_inicio="2025-11-20",
        data_fim="2025-11-20",
        escala=None,
        criado_em=_agora(),
        criado_por="pipeline:deepseek/v4-flash",
    )
    repo.vincular_documento_evento(conn, doc_id, evento_id)
    repo.adicionar_evento_local(conn, evento_id, pais="DE")

    repo.upsert_codificador(conn, id="pipeline:deepseek/v4-flash", tipo="llm", rotulo="v4-flash")
    codificacao_id = repo.inserir_codificacao(
        conn,
        evento_id=evento_id,
        camada="A",
        valor="greve_total",
        codificador_id="pipeline:deepseek/v4-flash",
        confianca=0.9,
        codebook_versao="0.0.0-scaffold",
        criado_em=_agora(),
    )
    repo.inserir_codificacao_span(
        conn, codificacao_id, documento_id=doc_id, span_inicio=26, span_fim=33, citacao="strike"
    )

    empresa_id = conn.execute(
        "INSERT INTO empresa (nome) VALUES ('Amazon') RETURNING id"
    ).fetchone()["id"]
    repo.adicionar_evento_alvo(conn, evento_id, empresa_id)

    evento_id_2 = repo.inserir_evento(
        conn,
        tipo_repertorio="greve_total",
        data_inicio="2025-11-22",
        data_fim="2025-11-22",
        escala=None,
        criado_em=_agora(),
        criado_por="pipeline:deepseek/v4-flash",
    )
    repo.adicionar_evento_local(conn, evento_id_2, pais="BR")
    repo.adicionar_evento_alvo(conn, evento_id_2, empresa_id)

    campanha_id = repo.inserir_campanha(
        conn,
        nome="Amazon — greve DE+BR",
        alvo_empresa_id=empresa_id,
        corpo_coordenador_id=None,
        evidencia_coordenacao="2 eventos em 2 países, sem ator comum — possível coincidência.",
    )
    repo.vincular_campanha_evento(conn, campanha_id, evento_id)
    repo.vincular_campanha_evento(conn, campanha_id, evento_id_2)

    conn.close()
    return {
        "evento_id": evento_id,
        "evento_id_2": evento_id_2,
        "documento_id": doc_id,
        "campanha_id": campanha_id,
    }


@pytest.fixture
def client(settings: Settings, seeded: dict[str, int]) -> TestClient:
    app = create_app(settings, codificador_id="humano:teste", codificador_rotulo="Teste")
    return TestClient(app)


def test_fila_lista_eventos_e_campanhas_propostos(client: TestClient) -> None:
    r = client.get("/fila")
    assert r.status_code == 200
    assert "Greve total" in r.text
    assert "Amazon" in r.text


def test_evento_detalhe_destaca_span_de_evidencia(
    client: TestClient, seeded: dict[str, int]
) -> None:
    r = client.get(f"/eventos/{seeded['evento_id']}")
    assert r.status_code == 200
    assert "<mark" in r.text
    assert "strike" in r.text


def test_ratificar_evento_grava_codificacao_humana_codebook_e_span(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    r = client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={"acao": "ratificar", "tipo_repertorio": "greve_total"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/fila"

    conn = connect(settings.resolved_db_path)
    try:
        evento = repo.obter_evento(conn, seeded["evento_id"])
        assert evento is not None
        assert evento.status_verificacao == "ratificado"

        codificacoes = repo.codificacoes_de_evento(conn, seeded["evento_id"], camada="A")
        humanas = [c for c in codificacoes if c.codificador_tipo == "humano"]
        assert len(humanas) == 1
        assert humanas[0].codificador_id == "humano:teste"
        assert humanas[0].codebook_versao == load_codebook(settings.codebook_path).versao

        spans = [s for c in codificacoes for s in c.spans]
        assert len(spans) >= 1
    finally:
        conn.close()


def test_rejeitar_evento_nao_grava_ratificado(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={"acao": "rejeitar", "tipo_repertorio": "greve_total"},
        follow_redirects=False,
    )
    conn = connect(settings.resolved_db_path)
    try:
        evento = repo.obter_evento(conn, seeded["evento_id"])
        assert evento is not None
        assert evento.status_verificacao == "rejeitado"
    finally:
        conn.close()


def test_camada_b_adicionar_e_remover_via_htmx(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    r = client.post(
        f"/eventos/{seeded['evento_id']}/camada-b",
        data={"valor_b": "estrutural.workplace_bargaining", "modo": "mobiliza"},
    )
    assert r.status_code == 200
    assert "estrutural" in r.text.lower()
    assert "barganha no local de trabalho" in r.text.lower()

    conn = connect(settings.resolved_db_path)
    try:
        camada_b = repo.codificacoes_de_evento(conn, seeded["evento_id"], camada="B")
        assert len(camada_b) == 1
        assert camada_b[0].valor == "estrutural"
        assert camada_b[0].subdimensao == "workplace_bargaining"
        assert camada_b[0].modo == "mobiliza"
        assert camada_b[0].codificador_id == "humano:teste"
        codificacao_id = camada_b[0].id
    finally:
        conn.close()

    r2 = client.post(f"/eventos/{seeded['evento_id']}/camada-b/{codificacao_id}/remover")
    assert r2.status_code == 200

    conn = connect(settings.resolved_db_path)
    try:
        assert repo.codificacoes_de_evento(conn, seeded["evento_id"], camada="B") == []
    finally:
        conn.close()


def test_camada_b_sem_subdimensao_grava_so_o_recurso_geral(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    r = client.post(
        f"/eventos/{seeded['evento_id']}/camada-b",
        data={"valor_b": "institucional", "modo": "converte"},
    )
    assert r.status_code == 200

    conn = connect(settings.resolved_db_path)
    try:
        camada_b = repo.codificacoes_de_evento(conn, seeded["evento_id"], camada="B")
        assert len(camada_b) == 1
        assert camada_b[0].valor == "institucional"
        assert camada_b[0].subdimensao is None
    finally:
        conn.close()


def test_camada_b_rejeita_subdimensao_que_nao_pertence_ao_recurso(
    client: TestClient, seeded: dict[str, int]
) -> None:
    r = client.post(
        f"/eventos/{seeded['evento_id']}/camada-b",
        data={"valor_b": "estrutural.coesao", "modo": "mobiliza"},
    )
    assert r.status_code == 400


def test_ratificar_campanha_e_o_unico_caminho_que_grava_e_transnacional(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    conn = connect(settings.resolved_db_path)
    try:
        antes = repo.obter_campanha(conn, seeded["campanha_id"])
        assert antes is not None
        assert antes.e_transnacional is None  # pipeline nunca escreve isso
    finally:
        conn.close()

    r = client.post(
        f"/campanhas/{seeded['campanha_id']}/ratificar",
        data={"acao": "ratificar", "e_transnacional": "on"},
        follow_redirects=False,
    )
    assert r.status_code == 303

    conn = connect(settings.resolved_db_path)
    try:
        depois = repo.obter_campanha(conn, seeded["campanha_id"])
        assert depois is not None
        assert depois.status_verificacao == "ratificado"
        assert depois.e_transnacional is True
    finally:
        conn.close()


def test_concordancia_reporta_sem_dados_com_um_so_codificador(client: TestClient) -> None:
    r = client.get("/concordancia")
    assert r.status_code == 200
    assert "sem dados" in r.text.lower()


def test_concordancia_calcula_alpha_com_dois_codificadores(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    conn = connect(settings.resolved_db_path)
    try:
        repo.upsert_codificador(conn, id="humano:segundo", tipo="humano", rotulo="Segundo")
        # duas unidades pareáveis — com só uma, a lib krippendorff divide 0/0 (ver
        # test_agreement.py::test_alpha_nominal_unica_unidade_pareavel_nao_retorna_nan)
        for evento_id in (seeded["evento_id"], seeded["evento_id_2"]):
            repo.inserir_codificacao(
                conn,
                evento_id=evento_id,
                camada="A",
                valor="greve_total",
                codificador_id="pipeline:deepseek/v4-flash",
                codebook_versao="0.0.0-scaffold",
                criado_em=_agora(),
            )
            repo.inserir_codificacao(
                conn,
                evento_id=evento_id,
                camada="A",
                valor="greve_total",
                codificador_id="humano:segundo",
                codebook_versao="0.0.0-scaffold",
                criado_em=_agora(),
            )
    finally:
        conn.close()

    r = client.get("/concordancia")
    assert r.status_code == 200
    assert "1.000" in r.text  # acordo perfeito entre pipeline e o segundo codificador


def test_fontes_reporta_saude_e_funil(client: TestClient) -> None:
    r = client.get("/fontes")
    assert r.status_code == 200
    assert "uni-global" in r.text


# ─────────── Passo 1 do laço de aprendizado: o porquê e a evidência da correção ───────────
# A ratificação já gravava `(texto → rótulo)`. O que ensina — a um segundo codificador,
# e mais adiante a um bloco de exemplos — é a REGRA aplicada e o trecho que a sustenta.


def _texto_do_documento(settings: Settings, documento_id: int) -> str:
    conn = connect(settings.resolved_db_path)
    try:
        row = conn.execute(
            "SELECT texto FROM documento WHERE id = ?", (documento_id,)
        ).fetchone()
        return str(row["texto"])
    finally:
        conn.close()


def _codificacao_humana(settings: Settings, evento_id: int) -> repo.CodificacaoDB:
    conn = connect(settings.resolved_db_path)
    try:
        humanas = [
            c
            for c in repo.codificacoes_de_evento(conn, evento_id, camada="A")
            if c.codificador_tipo == "humano"
        ]
        assert len(humanas) == 1
        return humanas[0]
    finally:
        conn.close()


def test_ratificar_grava_nota_e_span_selecionado(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    texto = _texto_do_documento(settings, seeded["documento_id"])
    inicio = texto.index("Amazon")
    fim = inicio + len("Amazon")

    r = client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "ratificar",
            "tipo_repertorio": "greve_total",
            "nota": "greve formal com paralisação total — o texto diz 'began a strike'",
            "span_documento_id": str(seeded["documento_id"]),
            "span_inicio": str(inicio),
            "span_fim": str(fim),
        },
        follow_redirects=False,
    )
    assert r.status_code == 303

    humana = _codificacao_humana(settings, seeded["evento_id"])
    assert humana.nota is not None and "began a strike" in humana.nota
    assert len(humana.spans) == 1
    # A citação é recortada no servidor, a partir do texto do banco — o formulário nunca
    # a envia. É isso que garante que citação e offsets não podem discordar.
    assert humana.spans[0].citacao == "Amazon"
    assert (humana.spans[0].span_inicio, humana.spans[0].span_fim) == (inicio, fim)


def test_ratificar_sem_nota_grava_null_e_nao_string_vazia(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    """NULL distingue "não justificou" de "abriu o campo e não escreveu" — sem isso a
    métrica de quantas correções têm justificativa conta string vazia como justificativa."""
    client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={"acao": "ratificar", "tipo_repertorio": "greve_total", "nota": "   "},
        follow_redirects=False,
    )
    assert _codificacao_humana(settings, seeded["evento_id"]).nota is None


def test_ratificar_ignora_span_de_documento_alheio_ao_evento(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    """Sem esta checagem, um POST direto ancoraria a evidência de um evento no texto de
    outro — e a evidência ficaria plausível e errada, que é o pior modo de falha."""
    conn = connect(settings.resolved_db_path)
    try:
        fonte_id = conn.execute("SELECT id FROM fonte LIMIT 1").fetchone()["id"]
        outro_doc = repo.inserir_documento(
            conn,
            fonte_id=fonte_id,
            url_canonica="https://example.org/2",
            content_hash="h2",
            titulo="Outro",
            texto="Texto de um documento que não pertence a este evento.",
            data_pub="2025-11-21",
            idioma="en",
            coletado_em=_agora(),
        )
        conn.commit()
    finally:
        conn.close()

    client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "ratificar",
            "tipo_repertorio": "greve_total",
            "span_documento_id": str(outro_doc),
            "span_inicio": "0",
            "span_fim": "5",
        },
        follow_redirects=False,
    )
    assert _codificacao_humana(settings, seeded["evento_id"]).spans == ()


def test_ratificar_ignora_span_fora_do_texto(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    """O texto pode ter mudado entre o carregamento da página e o POST."""
    client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "ratificar",
            "tipo_repertorio": "greve_total",
            "span_documento_id": str(seeded["documento_id"]),
            "span_inicio": "0",
            "span_fim": "999999",
        },
        follow_redirects=False,
    )
    assert _codificacao_humana(settings, seeded["evento_id"]).spans == ()


def test_ratificar_sem_span_continua_funcionando(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    """Os dois campos são opcionais: exigir justificativa em toda ratificação
    encareceria o recurso escasso do projeto (decisão travada nº 8)."""
    r = client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={"acao": "ratificar", "tipo_repertorio": "greve_total"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert _codificacao_humana(settings, seeded["evento_id"]).spans == ()


def test_rejeitar_tambem_registra_o_motivo(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    """A justificativa de uma REJEIÇÃO é o sinal mais denso que a revisão produz — é o
    caso em que a máquina errou por inteiro."""
    client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "rejeitar",
            "tipo_repertorio": "greve_total",
            "nota": "não é ação sindical — é nota institucional sobre resultado financeiro",
        },
        follow_redirects=False,
    )
    humana = _codificacao_humana(settings, seeded["evento_id"])
    assert humana.nota is not None and "resultado financeiro" in humana.nota


def test_tela_do_evento_mostra_nota_e_campo_de_evidencia(
    client: TestClient, seeded: dict[str, int]
) -> None:
    client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "ratificar",
            "tipo_repertorio": "greve_total",
            "nota": "justificativa visível na tela",
        },
        follow_redirects=False,
    )
    r = client.get(f"/eventos/{seeded['evento_id']}")
    assert "justificativa visível na tela" in r.text
    assert 'name="span_documento_id"' in r.text
    assert f'data-documento-id="{seeded["documento_id"]}"' in r.text


def test_mesmo_ato_grava_ratificacao_e_julgamento_qa_separados(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    conn = connect(settings.resolved_db_path)
    try:
        qa_service.criar_rodada(
            conn, tipo="probabilistica", semente=42, criada_em=_agora(),
            criada_por="humano:teste",
        )
        item = repo.fila_qa(conn)[0]
    finally:
        conn.close()

    pagina = client.get(f"/eventos/{seeded['evento_id']}")
    assert "Item de QA" in pagina.text
    resposta = client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "ratificar",
            "tipo_repertorio": "campanha_denuncia",
            "qa_item_id": str(item.id),
            "qa_versao": str(item.versao),
            "resultado_qa": "incorreto",
            "duracao_segundos": "75",
            "tipos_feedback": "categoria_errada",
        },
        follow_redirects=False,
    )
    assert resposta.status_code == 303
    assert resposta.headers["location"] == "/fila?estagio=qa"
    conn = connect(settings.resolved_db_path)
    try:
        evento = repo.obter_evento(conn, seeded["evento_id"])
        assert evento is not None and evento.status_verificacao == "ratificado"
        veredito = repo.amostra_qa_vereditos(conn)[0]
        assert veredito.resultado == "incorreto"
        assert veredito.proposta_valor == "greve_total"
        assert veredito.valor_novo == "campanha_denuncia"
        assert repo.exemplos_feedback(conn)[0].tipo_erro == "categoria_errada"
    finally:
        conn.close()

    qualidade = client.get("/painel/qualidade")
    assert qualidade.status_code == 200
    assert "corte=estrato" in qualidade.text
    assert "corte=matriz" in qualidade.text
    assert "tipo_feedback=categoria_errada" in qualidade.text


def test_qa_idioma_nao_avaliavel_nao_ratifica_evento(
    client: TestClient, settings: Settings, seeded: dict[str, int]
) -> None:
    conn = connect(settings.resolved_db_path)
    try:
        qa_service.criar_rodada(
            conn, tipo="probabilistica", semente=42, criada_em=_agora(),
            criada_por="humano:teste",
        )
        item = repo.fila_qa(conn)[0]
    finally:
        conn.close()
    resposta = client.post(
        f"/eventos/{seeded['evento_id']}/ratificar",
        data={
            "acao": "qa_idioma", "tipo_repertorio": "greve_total",
            "qa_item_id": str(item.id), "qa_versao": str(item.versao),
        },
        follow_redirects=False,
    )
    assert resposta.status_code == 303
    conn = connect(settings.resolved_db_path)
    try:
        evento = repo.obter_evento(conn, seeded["evento_id"])
        assert evento is not None and evento.status_verificacao == "proposto"
        assert repo.amostra_qa_vereditos(conn)[0].resultado == "nao_avaliavel"
    finally:
        conn.close()


def test_fila_troca_tiers_por_etapas_compreensiveis(client: TestClient) -> None:
    resposta = client.get("/fila")
    assert resposta.status_code == 200
    assert "Passaram na seleção inicial" in resposta.text
    assert "Classificados como relevantes" in resposta.text
    assert "Passaram Tier 0" not in resposta.text


def test_ajuda_define_confianca_prioridade_e_termos_tecnicos(client: TestClient) -> None:
    resposta = client.get("/ajuda")
    assert resposta.status_code == 200
    assert "Confiança declarada pelo modelo" in resposta.text
    assert "Prioridade de revisão" in resposta.text
    assert "span” é apenas o nome técnico" in resposta.text
