"""Fronteira entre coleta de ROTINA e varredura de DESCOBERTA.

Os dois caminhos populam a mesma tabela `documento` e têm peneiras diferentes: rotina
passa pelo Tier 0 (`gazetteer.yaml`, restrito à vertical Amazon); varredura já passou
pelo Tier 0-D (bem mais largo) e pertence ao Sorter. `documentos_pendentes_tier0` não
distinguia os dois, então o Tier 0 reprovava documento de varredura em silêncio.

Isso deixou de ser teórico quando a coleta automática entrou (2026-08-26): o ciclo roda
o Tier 0 sozinho, de hora em hora, sem ninguém pedir — e apagava o resultado de uma
varredura sem deixar erro nenhum na tela.
"""

from __future__ import annotations

import sqlite3

from synditracker.db import repo

AGORA = "2026-08-26T12:00:00+00:00"


def _fonte(conn: sqlite3.Connection, slug: str) -> int:
    repo.upsert_fonte(
        conn, slug=slug, url=f"https://{slug}.invalid/f", publisher="Teste", idioma="en",
        tier=1, nivel="internacional", pais=None, cadencia_h=6,
    )
    row = conn.execute("SELECT id FROM fonte WHERE slug = ?", (slug,)).fetchone()
    return int(row["id"])


def _doc(conn: sqlite3.Connection, fonte_id: int, sufixo: str, varredura_id: int | None) -> int:
    return repo.inserir_documento(
        conn, fonte_id=fonte_id, url_canonica=f"https://x.invalid/{sufixo}",
        content_hash=f"hash-{sufixo}", titulo=f"t{sufixo}", texto="Trabalhadores em greve.",
        data_pub=None, idioma="en", coletado_em=AGORA, varredura_id=varredura_id,
    )


def _varredura(conn: sqlite3.Connection) -> int:
    return repo.iniciar_varredura(
        conn, run_id=None, iniciada_em=AGORA,
        orcamento_fetches=10, orcamento_llm=0, orcamento_revisao=0,
    )


class TestTier0NaoTocaDocumentoDeVarredura:
    def test_pendentes_tier0_traz_so_rotina(self, migrated_conn: sqlite3.Connection) -> None:
        fonte = _fonte(migrated_conn, "rotina")
        varredura = _varredura(migrated_conn)
        id_rotina = _doc(migrated_conn, fonte, "rotina", None)
        _doc(migrated_conn, fonte, "descoberto", varredura)

        pendentes = repo.documentos_pendentes_tier0(migrated_conn)

        assert [d.id for d in pendentes] == [id_rotina]

    def test_documento_de_varredura_fica_parado_e_visivel(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        """Parado e visível é melhor que processado pelo filtro errado: ele espera
        `process --stage sort` existir, com `tier0_passou` ainda NULL."""
        fonte = _fonte(migrated_conn, "rotina2")
        varredura = _varredura(migrated_conn)
        doc_id = _doc(migrated_conn, fonte, "descoberto2", varredura)

        for d in repo.documentos_pendentes_tier0(migrated_conn):
            repo.marcar_tier0(migrated_conn, d.id, passou=False)

        row = migrated_conn.execute(
            "SELECT tier0_passou FROM documento WHERE id = ?", (doc_id,)
        ).fetchone()
        assert row["tier0_passou"] is None

    def test_e_tambem_nao_vaza_para_o_tier1(self, migrated_conn: sqlite3.Connection) -> None:
        """`documentos_pendentes_tier1` exige `tier0_passou = 1`, então documento de
        varredura também não chega ao LLM caro por engano."""
        fonte = _fonte(migrated_conn, "rotina3")
        varredura = _varredura(migrated_conn)
        _doc(migrated_conn, fonte, "descoberto3", varredura)
        assert repo.documentos_pendentes_tier1(migrated_conn) == []

    def test_rotina_continua_funcionando_igual(self, migrated_conn: sqlite3.Connection) -> None:
        fonte = _fonte(migrated_conn, "rotina4")
        doc_id = _doc(migrated_conn, fonte, "normal", None)
        repo.marcar_tier0(migrated_conn, doc_id, passou=True)
        assert [d.id for d in repo.documentos_pendentes_tier1(migrated_conn)] == [doc_id]


class TestRodadaDeVarredura:
    def test_contagem_comeca_em_zero(self, migrated_conn: sqlite3.Connection) -> None:
        assert repo.contar_varreduras(migrated_conn) == 0

    def test_cada_varredura_avanca_a_rodada(self, migrated_conn: sqlite3.Connection) -> None:
        """É o número que `cli.py` passa a `gerar_consultas` — antes fixo em 0, o que
        fazia `paises[0 % 20]` devolver o Brasil para sempre."""
        for esperado in range(4):
            assert repo.contar_varreduras(migrated_conn) == esperado
            _varredura(migrated_conn)

    def test_rodadas_consecutivas_consultam_paises_diferentes(
        self, migrated_conn: sqlite3.Connection
    ) -> None:
        """Aceite da onda 1, item 1.4: duas execuções seguidas de `sweep` têm que
        produzir consultas com países distintos."""
        from pathlib import Path

        from synditracker.discover.queries import gerar, load_consultas
        from synditracker.filter.gazetteer import load_gazetteer_descoberta

        config_dir = Path(__file__).parent.parent / "config" / "sindical"
        consultas = load_consultas(config_dir / "consultas.yaml")
        gaz = load_gazetteer_descoberta(config_dir / "gazetteer_descoberta.yaml")

        paises_por_rodada = []
        for _ in range(3):
            rodada = repo.contar_varreduras(migrated_conn)
            geradas = gerar(consultas, termos_genericos=gaz.termos_genericos, rodada=rodada)
            textos = [c.texto for c in geradas]
            paises = {t.split("sourcecountry:")[1][:2] for t in textos if "sourcecountry:" in t}
            paises_por_rodada.append(paises)
            _varredura(migrated_conn)

        assert all(paises_por_rodada), "algum template usa sourcecountry — senão o teste é vazio"
        assert len(set(frozenset(p) for p in paises_por_rodada)) == 3, (
            f"rodadas consecutivas repetiram país: {paises_por_rodada}"
        )
