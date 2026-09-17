"""Cortes novos do painel: repertório de ação, transnacionalidade e rota de entrada.

O `tipo_repertorio` é o eixo analítico primário do projeto (Camada A) e era o único que o
painel não mostrava — dava para ver de onde vinha a notícia e em que idioma, mas não do
que ela tratava.

Três decisões que estes testes prendem, todas sobre não maquiar número:

- **proveniência dentro da barra, não no rodapé.** A barra é segmentada em ratificado por
  humano vs. proposto por máquina. Um total único diria "13 campanhas de denúncia" sem
  distinguir 13 verificadas de 13 hipóteses, que é a diferença entre dado publicável e
  não publicável (DASHBOARD.md §2);
- **precedência vem do SQL.** `v_evento_analitico.repertorio_efetivo` já resolve
  humano-ganha-de-máquina; reimplementar isso na rota é como a mesma métrica passa a ter
  dois valores em duas telas;
- **evento sem país é campo próprio.** Somá-lo aos nacionais faria a fração transnacional
  cair sem que nada explicasse por quê — falha de extração tem que aparecer como falha.
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.db.migrate import apply_migrations
from synditracker.review.app import create_app
from synditracker.review.painel import metrics
from synditracker.settings import Settings, get_settings


def _agora() -> str:
    return datetime.now(UTC).isoformat()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    base = get_settings()
    return Settings(
        config_dir=base.config_dir, data_dir=tmp_path, db_path=tmp_path / "test.db",
        env_path=tmp_path / ".env", openrouter_api_key=None, mediacloud_api_key=None,
    )


@pytest.fixture
def client(settings: Settings) -> TestClient:
    conn = connect(settings.resolved_db_path)
    apply_migrations(conn)
    conn.close()
    return TestClient(create_app(settings, codificador_id="humano:teste", codificador_rotulo="T"))


def _evento(conn: sqlite3.Connection, tipo: str, *, paises: list[str] | None = None) -> int:
    evento_id = repo.inserir_evento(
        conn, tipo_repertorio=tipo, data_inicio="2026-08-01", data_fim="2026-08-01",
        escala=None, criado_em=_agora(), criado_por="pipeline:teste",
    )
    for p in paises or []:
        repo.adicionar_evento_local(conn, evento_id, pais=p)
    return evento_id


def _codificar(
    conn: sqlite3.Connection, evento_id: int, valor: str, *, por_humano: bool
) -> None:
    cod_id = "humano:ana" if por_humano else "pipeline:llm"
    repo.upsert_codificador(
        conn, id=cod_id, tipo="humano" if por_humano else "llm", rotulo=cod_id
    )
    repo.inserir_codificacao(
        conn, evento_id=evento_id, camada="A", valor=valor, codificador_id=cod_id,
        confianca=0.9, codebook_versao="0.1.0", criado_em=_agora(),
    )


class TestRepertorioPorOrigem:
    def test_separa_ratificado_de_proposto(self, migrated_conn: sqlite3.Connection) -> None:
        a = _evento(migrated_conn, "greve_total")
        b = _evento(migrated_conn, "greve_total")
        _codificar(migrated_conn, a, "greve_total", por_humano=True)
        _codificar(migrated_conn, b, "greve_total", por_humano=False)

        (linha,) = metrics.repertorio_por_origem(migrated_conn)
        assert (linha.repertorio, linha.humano, linha.maquina, linha.legado, linha.total) == (
            "greve_total", 1, 1, 0, 2
        )

    def test_humano_ganha_de_maquina_no_mesmo_evento(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        """A regra de precedência mora no SQL (005_painel.sql). Se a rota a
        reimplementasse, este teste é o que mostraria os dois números divergindo."""
        evento_id = _evento(migrated_conn, "greve_total")
        _codificar(migrated_conn, evento_id, "campanha_denuncia", por_humano=False)
        _codificar(migrated_conn, evento_id, "greve_total", por_humano=True)

        linhas = metrics.repertorio_por_origem(migrated_conn)
        assert [(x.repertorio, x.humano, x.maquina) for x in linhas] == [("greve_total", 1, 0)]

    def test_evento_sem_codificacao_ainda_aparece_pelo_tipo_do_evento(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        """Sem o COALESCE, todo o backlog anterior à Camada A sumiria do gráfico sem
        aviso — e um gráfico que some com dado silenciosamente é pior que nenhum."""
        _evento(migrated_conn, "paralisacao")
        (linha,) = metrics.repertorio_por_origem(migrated_conn)
        assert (linha.repertorio, linha.maquina, linha.legado) == ("paralisacao", 0, 1)

    def test_ordenado_do_maior_para_o_menor(self, migrated_conn: sqlite3.Connection) -> None:
        for _ in range(3):
            _evento(migrated_conn, "campanha_denuncia")
        _evento(migrated_conn, "greve_total")
        assert [x.repertorio for x in metrics.repertorio_por_origem(migrated_conn)] == [
            "campanha_denuncia", "greve_total"
        ]

    def test_banco_vazio_nao_quebra(self, migrated_conn: sqlite3.Connection) -> None:
        assert metrics.repertorio_por_origem(migrated_conn) == []


class TestTransnacionalidade:
    def test_conta_dois_ou_mais_paises_como_transnacional(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        _evento(migrated_conn, "greve_total", paises=["DE", "FR"])
        _evento(migrated_conn, "greve_total", paises=["BR"])
        saldo = metrics.saldo_transnacional(migrated_conn)
        assert (saldo.transnacionais, saldo.nacionais, saldo.sem_pais) == (1, 1, 0)
        assert saldo.fracao_transnacional == 0.5

    def test_evento_sem_pais_nao_entra_na_fracao(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        """Se o sem-país entrasse como nacional, a fração cairia de 100% para 50% e nada
        na tela explicaria a queda."""
        _evento(migrated_conn, "greve_total", paises=["DE", "FR"])
        _evento(migrated_conn, "greve_total")
        saldo = metrics.saldo_transnacional(migrated_conn)
        assert (saldo.transnacionais, saldo.nacionais, saldo.sem_pais) == (1, 0, 1)
        assert saldo.fracao_transnacional == 1.0

    def test_sem_evento_nenhum_a_fracao_e_none_e_nao_zero(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        """Zero por cento afirma que nada é transnacional; `None` diz que não se sabe."""
        assert metrics.saldo_transnacional(migrated_conn).fracao_transnacional is None


class TestRotaDeEntrada:
    def test_separa_rotina_de_descoberta(self, migrated_conn: sqlite3.Connection) -> None:
        cur = migrated_conn.execute(
            "INSERT INTO fonte (slug, url, publisher, idioma, tier, cadencia_h) "
            "VALUES ('f', 'https://e.org', 'E', 'pt', 1, 6)"
        )
        fonte_id = cur.lastrowid
        varredura_id = repo.iniciar_varredura(
            migrated_conn, run_id=None, iniciada_em=_agora(), orcamento_fetches=10,
            orcamento_llm=0, orcamento_revisao=0,
        )
        for n, vid in ((1, None), (2, None), (3, varredura_id)):
            repo.inserir_documento(
                migrated_conn, fonte_id=fonte_id, url_canonica=f"https://e.org/{n}",
                content_hash=f"h{n}", titulo="t", texto="x", data_pub=None, idioma="pt",
                coletado_em=_agora(), varredura_id=vid,
            )
        rota = metrics.rota_de_entrada(migrated_conn)
        assert (rota.rotina, rota.descoberta, rota.total) == (2, 1, 3)

    def test_banco_vazio_da_zero_e_nao_quebra(self, migrated_conn: sqlite3.Connection) -> None:
        assert metrics.rota_de_entrada(migrated_conn).total == 0


class TestTelaDoPainel:
    def test_pulso_renderiza_com_banco_vazio(self, client: TestClient) -> None:
        r = client.get("/painel")
        assert r.status_code == 200
        assert "Repertório de ação" in r.text
        assert "Nenhum evento codificado ainda" in r.text

    def test_pulso_usa_o_rotulo_do_codebook_e_nao_o_id_cru(
        self, client: TestClient, settings: Settings
    ) -> None:
        """A primeira versão de `_rotulos_de_repertorio` usava um caminho de atributo que
        não existe e caía em id cru em toda linha, sem erro. Este teste é o que impede
        isso de voltar."""
        conn = connect(settings.resolved_db_path)
        try:
            evento_id = _evento(conn, "coalizao_com_ong")
            _codificar(conn, evento_id, "coalizao_com_ong", por_humano=True)
            conn.commit()
        finally:
            conn.close()
        pagina = client.get("/painel").text
        assert "Coalizão com ONG" in pagina
        assert "coalizao_com_ong" not in pagina

    def test_descoberta_a_zero_e_dita_em_voz_alta(self, client: TestClient) -> None:
        """Descoberta a zero com rotina cheia é o estado real do projeto hoje, e o painel
        antigo não conseguia mostrar isso — contava só o total."""
        pagina = client.get("/painel").text
        assert "Rota de entrada" in pagina
        assert "veio das fontes já cadastradas" in pagina
