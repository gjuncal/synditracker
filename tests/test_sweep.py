"""IMPLEMENTACAO_DESCOBERTA.md §9 — orçamentos nunca ultrapassados, Tier 0-D reprovado
não persiste, 429 aplica backoff (não repete o alvo na mesma execução), dry-run não
toca rede."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import httpx

from synditracker.discover.frontier import registrar_alvo
from synditracker.discover.gdelt import ArtigoBusca, ResultadoBusca
from synditracker.discover.sweep import VARREDURA_SIMULADA, executar
from synditracker.filter.gazetteer import AtorSindical, GazetteerDescobertaConfig
from synditracker.ingest.fetch import Fetcher


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def _gazetteer_descoberta() -> GazetteerDescobertaConfig:
    return GazetteerDescobertaConfig(
        version=1,
        escopo="teste",
        sindicatos_atores=[AtorSindical(termo="UNI Global Union", nivel="internacional")],
        termos_genericos={"pt": ["sindicato", "trabalhadores"], "en": ["union", "workers"]},
        verbos_acao={"pt": ["greve"], "en": ["strike"]},
    )


class _ProvedorFalso:
    nome = "falso"

    def __init__(self, respostas: list[ResultadoBusca]) -> None:
        self._respostas = respostas
        self.chamadas = 0

    def buscar(self, consulta, *, idioma=None, maxrecords=75, timespan="7d") -> ResultadoBusca:
        r = self._respostas[min(self.chamadas, len(self._respostas) - 1)]
        self.chamadas += 1
        return r


_ARTIGO_RELEVANTE = b"""
<html><body><article>
<h1>Trabalhadores em greve por reajuste salarial</h1>
<p>O sindicato local convocou uma greve geral entre os trabalhadores da fabrica nesta
semana, exigindo reajuste salarial e melhores condicoes de trabalho para toda a
categoria profissional envolvida na producao industrial da regiao metropolitana.</p>
<p>A negociacao coletiva com a empresa segue sem acordo ate o momento presente.</p>
</article></body></html>
"""

_ARTIGO_IRRELEVANTE = b"""
<html><body><article>
<h1>Previsao do tempo para o fim de semana</h1>
<p>Teremos sol forte na maior parte do territorio nacional neste fim de semana, com
temperaturas acima da media historica para a epoca do ano em quase todas as regioes.</p>
</article></body></html>
"""


def test_tier0d_reprovado_nao_persiste(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    registrar_alvo(
        migrated_conn, tipo="link_a_explorar", chave="https://exemplo.org/tempo",
        modalidade="lateral", dominio="exemplo.org", criado_em=_agora(),
    )
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/tempo").mock(
        return_value=httpx.Response(200, content=_ARTIGO_IRRELEVANTE)
    )

    with Fetcher(user_agent="teste", rate_limit_rps=1000.0) as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path / "raw",
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=_ProvedorFalso([]),
        )

    assert resultado.novos == 0
    n_docs = migrated_conn.execute("SELECT COUNT(*) AS n FROM documento").fetchone()["n"]
    assert n_docs == 0


def test_tier0d_aprovado_persiste_com_varredura_id(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    registrar_alvo(
        migrated_conn, tipo="link_a_explorar", chave="https://exemplo.org/greve",
        modalidade="lateral", dominio="exemplo.org", criado_em=_agora(),
    )
    respx_mock.get("https://exemplo.org/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://exemplo.org/greve").mock(
        return_value=httpx.Response(200, content=_ARTIGO_RELEVANTE)
    )

    with Fetcher(user_agent="teste", rate_limit_rps=1000.0) as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path / "raw",
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=_ProvedorFalso([]),
        )

    assert resultado.novos == 1
    doc = migrated_conn.execute(
        "SELECT varredura_id, dominio, via_extracao FROM documento"
    ).fetchone()
    assert doc["varredura_id"] == resultado.varredura_id
    assert doc["dominio"] == "exemplo.org"

    fonte = migrated_conn.execute(
        "SELECT slug, tier, ativa FROM fonte WHERE slug = 'descoberta:exemplo.org'"
    ).fetchone()
    assert fonte["tier"] == 4
    assert fonte["ativa"] == 0


def test_429_aplica_backoff_e_nao_derruba(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    registrar_alvo(
        migrated_conn, tipo="consulta", chave='"greve" near20:"sindicato"',
        modalidade="consulta", idioma="portuguese", criado_em=_agora(),
    )
    provedor = _ProvedorFalso([ResultadoBusca(status="429", erro="rate limit")])

    with Fetcher(user_agent="teste", rate_limit_rps=1000.0) as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path / "raw",
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=provedor,
        )

    assert resultado.erros == 0  # 429 não conta como erro genérico — é backoff
    assert resultado.novos == 0
    alvo = migrated_conn.execute(
        "SELECT backoff_ate FROM alvo_fronteira WHERE tipo = 'consulta'"
    ).fetchone()
    assert alvo["backoff_ate"] is not None
    diagnostico = migrated_conn.execute(
        "SELECT provedor, status, erro_tipo, fetches_sucesso FROM diagnostico_varredura"
    ).fetchone()
    assert tuple(diagnostico) == ("falso", "limite_taxa", "limite_taxa", 0)


def test_orcamento_fetches_nunca_e_ultrapassado(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    artigos = [ArtigoBusca(url=f"https://exemplo.org/artigo-{i}", titulo=None, idioma=None,
                            pais_fonte=None, publicado_em=None) for i in range(20)]
    registrar_alvo(
        migrated_conn, tipo="consulta", chave='"greve"', modalidade="consulta",
        idioma="portuguese", criado_em=_agora(),
    )
    provedor = _ProvedorFalso([ResultadoBusca(status="ok", artigos=tuple(artigos))])

    class _FetcherFalso:
        def fetch(self, url, **kwargs):
            from synditracker.ingest.fetch import FetchResult
            return FetchResult(status="ok", status_code=200, body=_ARTIGO_IRRELEVANTE)

    resultado = executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherFalso(),  # type: ignore[arg-type]
        raw_base=tmp_path / "raw",
        run_id=None,
        orcamento_fetches=5,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=provedor,
    )
    assert resultado.fetches <= 5


def test_dry_run_nao_toca_rede(migrated_conn: sqlite3.Connection, tmp_path: Path) -> None:
    registrar_alvo(
        migrated_conn, tipo="dominio", chave="https://exemplo.org/", modalidade="vertical",
        dominio="exemplo.org", criado_em=_agora(),
    )

    class _FetcherProibido:
        def fetch(self, *args, **kwargs):
            raise AssertionError("dry-run não deveria fazer fetch nenhum")

    resultado = executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherProibido(),  # type: ignore[arg-type]
        raw_base=tmp_path / "raw",
        run_id=None,
        orcamento_fetches=10,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=_ProvedorFalso([]),
        dry_run=True,
    )
    assert resultado.fetches == 0
    assert resultado.alvos_processados == 1


def test_dry_run_nao_grava_varredura(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Achado olhando o painel em 2026-08-27: um `sweep --dry-run` tinha deixado uma
    linha em `varredura` com `status='concluida'`, e a tela passou a exibir "Última
    varredura (concluída) — fetches 0". Ou seja, um comando de ensaio fazia o painel
    afirmar que a descoberta global já tinha rodado.

    `COUNT(varredura) = 0` é justamente o indicador que distingue "nunca rodou" de
    "rodou e não achou nada" — o ensaio não pode corrompê-lo."""
    registrar_alvo(
        migrated_conn, tipo="dominio", chave="https://exemplo.org/", modalidade="vertical",
        dominio="exemplo.org", criado_em=_agora(),
    )
    antes = migrated_conn.execute("SELECT COUNT(*) FROM varredura").fetchone()[0]

    resultado = executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherProibidoDryRun(),  # type: ignore[arg-type]
        raw_base=tmp_path / "raw",
        run_id=None,
        orcamento_fetches=10,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=_ProvedorFalso([]),
        dry_run=True,
    )

    assert migrated_conn.execute("SELECT COUNT(*) FROM varredura").fetchone()[0] == antes
    assert resultado.varredura_id == VARREDURA_SIMULADA
    # E continua reportando a seleção, que é o que o ensaio existe para mostrar.
    assert resultado.alvos_processados == 1


class _FetcherProibidoDryRun:
    def fetch(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("dry-run não deveria fazer fetch nenhum")


def test_execucao_de_verdade_continua_gravando_a_varredura(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """Contra-prova do teste acima: sem ela, "não gravar em dry-run" poderia virar "não
    gravar nunca" e ninguém notaria."""
    antes = migrated_conn.execute("SELECT COUNT(*) FROM varredura").fetchone()[0]
    resultado = executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherProibidoDryRun(),  # type: ignore[arg-type]
        raw_base=tmp_path / "raw",
        run_id=None,
        orcamento_fetches=10,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=_ProvedorFalso([]),
        dry_run=False,
    )
    assert migrated_conn.execute("SELECT COUNT(*) FROM varredura").fetchone()[0] == antes + 1
    assert resultado.varredura_id != VARREDURA_SIMULADA
    linha = migrated_conn.execute(
        "SELECT status FROM varredura WHERE id = ?", (resultado.varredura_id,)
    ).fetchone()
    assert linha["status"] == "concluida"


def test_relata_qual_provedor_respondeu(
    migrated_conn: sqlite3.Connection, tmp_path: Path, respx_mock: object
) -> None:
    """Uma varredura que rodou inteira no provedor de reserva precisa DIZER isso — senão
    o número de documentos parece normal e a queda de recall só aparece quando alguém
    for investigar. Ver discover/cascata.py."""
    from synditracker.discover.cascata import ProvedorEmCascata
    from synditracker.discover.gdelt import ResultadoBusca

    class _Provedor:
        def __init__(self, nome: str, resposta: ResultadoBusca) -> None:
            self.nome = nome
            self._resposta = resposta

        def buscar(
            self, consulta: str, *, idioma: str | None = None,
            maxrecords: int = 75, timespan: str = "7d",
        ) -> ResultadoBusca:
            return self._resposta

    principal = _Provedor("gdelt", ResultadoBusca(status="429", erro="rate limit"))
    reserva = _Provedor("bing", ResultadoBusca(status="ok", artigos=()))
    cascata = ProvedorEmCascata([principal, reserva])

    registrar_alvo(
        migrated_conn, tipo="consulta", chave="greve sourcecountry:BR sourcelang:por",
        modalidade="consulta", idioma="pt", criado_em=_agora(),
    )
    respx_mock.get("https://exemplo.invalid/robots.txt").mock(return_value=httpx.Response(404))

    with Fetcher(user_agent="teste") as fetcher:
        resultado = executar(
            migrated_conn,
            gazetteer_descoberta=_gazetteer_descoberta(),
            fetcher=fetcher,
            raw_base=tmp_path,
            run_id=None,
            orcamento_fetches=10,
            orcamento_llm=0,
            orcamento_revisao=0,
            provedor_busca=cascata,
        )

    assert resultado.sucessos_por_provedor == {"bing": 1}
    assert resultado.provedores_suspensos == ("gdelt",)
    diagnostico = migrated_conn.execute(
        "SELECT provedor, pais, status, provedor_suspenso FROM diagnostico_varredura"
    ).fetchone()
    assert tuple(diagnostico) == ("bing", "BR", "ok", 1)
    tentativas = migrated_conn.execute(
        """SELECT provedor, status, suspenso_apos
           FROM diagnostico_tentativa_provedor ORDER BY ordem"""
    ).fetchall()
    assert [tuple(row) for row in tentativas] == [
        ("gdelt", "429", 1),
        ("bing", "ok", 0),
    ]


def test_diagnostico_alterna_provedor_por_consulta_corrente(
    migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    from synditracker.discover.cascata import ProvedorEmCascata

    class _Provedor:
        def __init__(self, nome: str, respostas: list[ResultadoBusca]) -> None:
            self.nome = nome
            self.respostas = respostas
            self.i = 0

        def buscar(
            self, consulta: str, *, idioma: str | None = None,
            maxrecords: int = 75, timespan: str = "7d",
        ) -> ResultadoBusca:
            resposta = self.respostas[min(self.i, len(self.respostas) - 1)]
            self.i += 1
            return resposta

    principal = _Provedor(
        "principal",
        [ResultadoBusca(status="ok", artigos=()), ResultadoBusca(status="erro", erro="x")],
    )
    reserva = _Provedor("reserva", [ResultadoBusca(status="ok", artigos=())])
    for chave in ('"greve" sourcelang:por', '"strike" sourcelang:eng'):
        registrar_alvo(
            migrated_conn, tipo="consulta", chave=chave, modalidade="consulta",
            idioma="pt", criado_em=_agora(),
        )

    executar(
        migrated_conn,
        gazetteer_descoberta=_gazetteer_descoberta(),
        fetcher=_FetcherProibidoDryRun(),  # type: ignore[arg-type]
        raw_base=tmp_path,
        run_id=None,
        orcamento_fetches=10,
        orcamento_llm=0,
        orcamento_revisao=0,
        provedor_busca=ProvedorEmCascata([principal, reserva]),
        k_alvos=2,
    )

    provedores = [
        row["provedor"]
        for row in migrated_conn.execute(
            "SELECT provedor FROM diagnostico_varredura ORDER BY id"
        )
    ]
    assert provedores == ["principal", "reserva"]


# ═══ A fronteira cresce (onda 3.1, MELHORIAS_DESCOBERTA.md) ═══
#
# `lateral.py` e `vertical.py` existiam, tinham teste, e NENHUM dos dois era chamado em
# produção. `registrar_alvo` só era chamado de `cli.py` — a fronteira tinha 38 alvos
# fixos e nunca mudava. "Descoberta global" era uma consulta recorrente a lista estática.

_PAGINA_COM_LINKS = (
    b"<html><body><article><p>"
    b"O sindicato dos trabalhadores anunciou greve geral contra a nova lei trabalhista. "
    b"A paralisacao comeca na segunda-feira em todo o pais, segundo o sindicato."
    b"</p>"
    b'<a href="https://veiculo-novo.invalid/materia">outro veiculo</a>'
    b'<a href="https://facebook.com/pagina">rede social</a>'
    b'<a href="https://outro-novo.invalid/x">mais um</a>'
    b'<a href="https://veiculo-novo.invalid/segunda">mesmo dominio de novo</a>'
    b"</article></body></html>"
)


def _preparar_alvo_de_url(conn: sqlite3.Connection, url: str) -> None:
    registrar_alvo(
        conn, tipo="dominio", chave=url, modalidade="vertical",
        dominio="origem.invalid", criado_em=_agora(),
    )


def _mockar(respx_mock: object, url: str, corpo: bytes) -> None:
    from urllib.parse import urlsplit

    origem = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
    respx_mock.get(f"{origem}/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get(url).mock(return_value=httpx.Response(200, content=corpo))


class TestFronteiraCresce:
    def _executar(
        self, conn: sqlite3.Connection, tmp_path: Path, respx_mock: object, url: str
    ) -> object:
        _preparar_alvo_de_url(conn, url)
        _mockar(respx_mock, url, _PAGINA_COM_LINKS)
        with Fetcher(user_agent="teste") as fetcher:
            return executar(
                conn,
                gazetteer_descoberta=_gazetteer_descoberta(),
                fetcher=fetcher,
                raw_base=tmp_path,
                run_id=None,
                orcamento_fetches=20,
                orcamento_llm=0,
                orcamento_revisao=0,
                provedor_busca=_ProvedorFalso([]),
            )

    def test_lateral_registra_dominio_novo_e_ignora_rede_social(
        self, migrated_conn: sqlite3.Connection, tmp_path: Path, respx_mock: object
    ) -> None:
        url = "https://origem.invalid/noticias/2026/08/greve"
        resultado = self._executar(migrated_conn, tmp_path, respx_mock, url)

        dominios = {
            linha["dominio"]
            for linha in migrated_conn.execute(
                "SELECT dominio FROM alvo_fronteira WHERE modalidade = 'lateral'"
            ).fetchall()
        }
        assert dominios == {"veiculo-novo.invalid", "outro-novo.invalid"}
        assert "facebook.com" not in dominios
        assert resultado.alvos_laterais_novos == 2  # type: ignore[attr-defined]

    def test_lateral_nao_duplica_o_mesmo_dominio(
        self, migrated_conn: sqlite3.Connection, tmp_path: Path, respx_mock: object
    ) -> None:
        """A página tem DOIS links para veiculo-novo.invalid. `registrar_alvo` é
        idempotente por chave (a URL), não por domínio — sem dedup por domínio, vinte
        artigos do mesmo veículo novo virariam vinte alvos."""
        url = "https://origem.invalid/noticias/2026/08/greve"
        self._executar(migrated_conn, tmp_path, respx_mock, url)
        n = migrated_conn.execute(
            "SELECT COUNT(*) AS n FROM alvo_fronteira "
            "WHERE modalidade = 'lateral' AND dominio = 'veiculo-novo.invalid'"
        ).fetchone()["n"]
        assert n == 1

    def test_vertical_registra_o_arquivo_do_dominio_que_rendeu(
        self, migrated_conn: sqlite3.Connection, tmp_path: Path, respx_mock: object
    ) -> None:
        url = "https://origem.invalid/noticias/2026/08/greve"
        resultado = self._executar(migrated_conn, tmp_path, respx_mock, url)

        chaves = [
            str(linha["chave"])
            for linha in migrated_conn.execute(
                "SELECT chave FROM alvo_fronteira WHERE modalidade = 'vertical' "
                "AND tipo = 'padrao_caminho'"
            ).fetchall()
        ]
        assert chaves, "nenhum alvo de arquivo registrado"
        assert chaves[0].startswith("https://origem.invalid/noticias/")
        assert resultado.alvos_verticais_novos == 1  # type: ignore[attr-defined]

    def test_url_sem_padrao_de_data_nao_gera_alvo_vertical(
        self, migrated_conn: sqlite3.Connection, tmp_path: Path, respx_mock: object
    ) -> None:
        """`inferir_padrao_caminho` só reconhece caminho com /aaaa/mm/ — inventar padrão
        onde não há geraria alvo 404 para sempre."""
        url = "https://origem.invalid/sobre-nos"
        resultado = self._executar(migrated_conn, tmp_path, respx_mock, url)
        assert resultado.alvos_verticais_novos == 0  # type: ignore[attr-defined]

    def test_documento_reprovado_no_tier0d_nao_semeia_nada(
        self, migrated_conn: sqlite3.Connection, tmp_path: Path, respx_mock: object
    ) -> None:
        """Semear a partir de candidato reprovado transformaria o Tier 0-D num filtro que
        não filtra nada."""
        url = "https://origem.invalid/noticias/2026/08/receita-de-bolo"
        _preparar_alvo_de_url(migrated_conn, url)
        _mockar(
            respx_mock, url,
            b"<html><body><article><p>Bata os ovos com acucar e leve ao forno por "
            b"quarenta minutos ate dourar bem a superficie do bolo.</p>"
            b'<a href="https://irrelevante.invalid/x">link</a></article></body></html>',
        )
        with Fetcher(user_agent="teste") as fetcher:
            resultado = executar(
                migrated_conn,
                gazetteer_descoberta=_gazetteer_descoberta(),
                fetcher=fetcher,
                raw_base=tmp_path,
                run_id=None,
                orcamento_fetches=20,
                orcamento_llm=0,
                orcamento_revisao=0,
                provedor_busca=_ProvedorFalso([]),
            )
        assert resultado.alvos_laterais_novos == 0
        assert resultado.alvos_verticais_novos == 0


def test_vale_como_alvo_recusa_infraestrutura_e_subdominio() -> None:
    from synditracker.discover.lateral import vale_como_alvo

    for ruim in ("facebook.com", "m.facebook.com", "youtube.com", "bit.ly", "cloudflare.com"):
        assert not vale_como_alvo(ruim), ruim
    for bom in ("uniglobalunion.org", "g1.globo.com", "labornotes.org"):
        assert vale_como_alvo(bom), bom


def test_vale_como_link_recusa_binario_sem_banir_o_dominio() -> None:
    """A primeira execução ao vivo (2026-08-26) registrou um PDF do `courtlistener.com`
    como alvo lateral. Banir o domínio seria errado — é fonte legítima para as queixas
    institucionais que o projeto rastreia; o que não serve é o PDF cru."""
    from synditracker.discover.lateral import vale_como_alvo, vale_como_link

    pdf = "https://storage.courtlistener.com/recap/gov.uscourts.mnd.234416/doc.pdf"
    assert vale_como_alvo("storage.courtlistener.com"), "o domínio continua aceitável"
    assert not vale_como_link(pdf), "mas o link para o binário, não"

    for ruim in ("https://x.invalid/a.PDF", "https://x.invalid/b.zip", "https://x.invalid/c.jpg"):
        assert not vale_como_link(ruim), ruim
    for bom in ("https://x.invalid/noticia", "https://x.invalid/2026/08/materia"):
        assert vale_como_link(bom), bom
