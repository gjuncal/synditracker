"""Testes de integração da ingestão Tier 1, com fixtures congelados dos feeds reais
(UNI Global, ITF, LabourStart — ver tests/fixtures/ e as notas em config/sindical/sources.yaml)
e HTTP inteiramente mockado via respx. Nenhum destes testes toca a rede."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import httpx

from synditracker.db import repo
from synditracker.db.repo import FonteDB
from synditracker.ingest.fetch import Fetcher
from synditracker.ingest.tier1_rss import (
    _buscar_pagina_de_origem,
    _Extraido,
    ingest_fonte,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _seed_fonte(conn: sqlite3.Connection, *, slug: str, url: str, idioma: str = "en") -> FonteDB:
    repo.upsert_fonte(
        conn,
        slug=slug,
        url=url,
        publisher="Teste",
        idioma=idioma,
        tier=1,
        nivel="internacional",
        pais=None,
        cadencia_h=6,
    )
    return next(f for f in repo.fontes_ativas_por_tier(conn, tier=1) if f.slug == slug)


def test_uni_usa_conteudo_do_feed_sem_segunda_requisicao(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="uni-teste", url="https://feed.teste.invalid/uni")
    corpo = (FIXTURES_DIR / "uni_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    # Só a URL do feed está mockada (além do robots.txt do próprio host). Se o código
    # tentasse buscar a página do artigo (uniglobalunion.org, que está dentro do fixture
    # mas não mockada aqui), o respx levantaria erro de rota não coberta — provando que
    # o content:encoded já bastou.
    respx_mock.get("https://feed.teste.invalid/uni").mock(
        return_value=httpx.Response(200, content=corpo, headers={"etag": '"v1"'})
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 2
    assert resultado.novos == 2
    assert resultado.vazios == 0


def test_itf_extrai_do_description_sem_segunda_requisicao(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="itf-teste", url="https://feed.teste.invalid/itf")
    corpo = (FIXTURES_DIR / "itf_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/itf").mock(
        return_value=httpx.Response(200, content=corpo)
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 2
    assert resultado.novos == 2
    assert resultado.vazios == 0


def _artigo_html(assunto: str) -> bytes:
    paragrafo = f"Trabalhadores organizaram uma acao relacionada a {assunto}. " * 8
    return f"<html><body><article><p>{paragrafo}</p></article></body></html>".encode()


def test_labourstart_busca_pagina_quando_feed_so_tem_stub(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """Replica o achado real de ago/2026 (ver sources.yaml): o feed do LabourStart só dá um
    stub por item; a página de origem precisa ser buscada — e uma delas (buzzsprout.com)
    bloqueia via robots.txt, exatamente como acontece com o feed real."""
    fonte = _seed_fonte(migrated_conn, slug="labourstart-teste", url="https://feed.teste.invalid/ls")
    corpo = (FIXTURES_DIR / "labourstart_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ls").mock(
        return_value=httpx.Response(200, content=corpo)
    )

    respx_mock.get("https://www.buzzsprout.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    for host in ("www.industriall-union.org", "theconversation.com", "uniglobalunion.org"):
        respx_mock.get(f"https://{host}/robots.txt").mock(return_value=httpx.Response(404))

    respx_mock.get(
        "https://www.industriall-union.org/mineworkers-ratify-mining-safety-convention"
    ).mock(
        return_value=httpx.Response(200, content=_artigo_html("saude e seguranca na mineracao"))
    )
    respx_mock.get(
        "https://theconversation.com/after-a-decade-leading-the-actu-what-is-the-legacy-of-"
        "sally-mcmanus-and-michele-oneil-288492"
    ).mock(
        return_value=httpx.Response(200, content=_artigo_html("lideranca sindical na Australia"))
    )
    respx_mock.get(
        "https://uniglobalunion.org/news/amazon-workers-in-italy-win-first-national-agreement-"
        "in-any-country/"
    ).mock(
        return_value=httpx.Response(200, content=_artigo_html("acordo com trabalhadores da Amazon"))
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 4
    assert resultado.novos == 4
    assert resultado.vazios == 1, "só o item do buzzsprout, bloqueado por robots.txt"

    bloqueado = migrated_conn.execute(
        "SELECT titulo, texto FROM documento WHERE url_canonica LIKE '%buzzsprout%'"
    ).fetchone()
    assert bloqueado["texto"] is None
    assert "Taiwan" in bloqueado["titulo"]  # titulo sobrevive mesmo sem corpo

    italia = migrated_conn.execute(
        "SELECT texto FROM documento WHERE url_canonica LIKE '%amazon-workers-in-italy%'"
    ).fetchone()
    assert italia["texto"] and "Amazon" in italia["texto"]


def test_segunda_rodada_not_modified_nao_gera_documentos_novos(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="uni-teste", url="https://feed.teste.invalid/uni2")
    corpo = (FIXTURES_DIR / "uni_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/uni2").mock(
        return_value=httpx.Response(200, content=corpo, headers={"etag": '"v1"'})
    )

    with Fetcher(user_agent="teste") as fetcher:
        primeira = ingest_fonte(migrated_conn, fonte, fetcher)
        assert primeira.novos == 2

        fonte_atualizada = next(
            f for f in repo.fontes_ativas_por_tier(migrated_conn, tier=1) if f.slug == "uni-teste"
        )
        assert fonte_atualizada.etag == '"v1"'

        respx_mock.get("https://feed.teste.invalid/uni2").mock(return_value=httpx.Response(304))
        segunda = ingest_fonte(migrated_conn, fonte_atualizada, fetcher)

    assert segunda.status == "not_modified"
    assert segunda.novos == 0


def test_dedup_por_url_mesmo_sem_get_condicional(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """Critério de aceite do M2: rodar duas vezes seguidas gera ~0 documentos novos —
    mesmo se o servidor não honrar o ETag e devolver 200 de novo com os mesmos itens."""
    fonte = _seed_fonte(migrated_conn, slug="itf-teste2", url="https://feed.teste.invalid/itf2")
    corpo = (FIXTURES_DIR / "itf_sample.xml").read_bytes()
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/itf2").mock(
        return_value=httpx.Response(200, content=corpo)
    )

    with Fetcher(user_agent="teste") as fetcher:
        primeira = ingest_fonte(migrated_conn, fonte, fetcher)
        segunda = ingest_fonte(migrated_conn, fonte, fetcher)

    assert primeira.novos == 2
    assert segunda.novos == 0
    assert segunda.duplicados == 2


def test_feed_vazio_nao_quebra(respx_mock: object, migrated_conn: sqlite3.Connection) -> None:
    """Replica o achado real do labourstart-pt: feed existe (200) mas 0 bytes agora."""
    fonte = _seed_fonte(
        migrated_conn, slug="labourstart-pt-teste", url="https://feed.teste.invalid/pt"
    )
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/pt").mock(
        return_value=httpx.Response(200, content=b"")
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "ok"
    assert resultado.itens_no_feed == 0


# ════════════════════ Escada de extração no Tier 1 ════════════════════
#
# Até aqui o Tier 1 chamava trafilatura direto, enquanto Tier 2/3 e a varredura já
# usavam extract/ladder.py (JSON-LD → meta → trafilatura). Era o buraco de recall mais
# concreto da coleta: as notas de `labourstart` em sources.yaml registram ~25-30% de
# itens sem texto, e parte deles é página de terceiro que publica NewsArticle em
# JSON-LD — dado limpo, de graça, que o Tier 1 jogava fora.


def _feed_com_stub(link: str) -> bytes:
    """Feed no formato do LabourStart: `description` é só um rótulo de origem, curto
    demais para ser corpo de artigo — é o que dispara a busca da página."""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Agregador</title>
      <item>
        <title>Greve nos centros de distribuicao</title>
        <link>{link}</link>
        <description>LabourStart headline - Source: Veiculo X</description>
      </item>
    </channel></rss>""".encode()


def _pagina_jsonld(corpo: str) -> bytes:
    """Página cujo texto só existe no JSON-LD. O `<body>` é curto de propósito: o
    trafilatura não devolve artigo dele, então a única forma de o texto entrar no
    banco é a escada ter lido o `articleBody`."""
    ld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "NewsArticle",
            "headline": "Titulo interno do veiculo",
            "datePublished": "2026-08-20",
            "articleBody": corpo,
        }
    )
    return (
        f'<html><head><script type="application/ld+json">{ld}</script></head>'
        f"<body><div>menu</div></body></html>"
    ).encode()


def test_tier1_usa_jsonld_quando_trafilatura_nao_rende(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    fonte = _seed_fonte(migrated_conn, slug="agreg", url="https://feed.teste.invalid/ag")
    url_item = "https://veiculo.invalid/greve-cd"
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://veiculo.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ag").mock(
        return_value=httpx.Response(200, content=_feed_com_stub(url_item))
    )
    respx_mock.get(url_item).mock(
        return_value=httpx.Response(
            200, content=_pagina_jsonld("Trabalhadores pararam o centro de distribuicao.")
        )
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher, raw_base=tmp_path)

    assert resultado.novos == 1
    assert resultado.vazios == 0, "sem a escada este item entraria sem texto"
    doc = migrated_conn.execute("SELECT * FROM documento").fetchone()
    assert doc["texto"] == "Trabalhadores pararam o centro de distribuicao."
    assert doc["via_extracao"] == "jsonld"
    assert doc["data_pub"] == "2026-08-20"


def test_titulo_do_feed_continua_ganhando_do_titulo_da_pagina(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """A regra de `_titulo_do_entry` não pode ter sido perdida na troca para a escada:
    num agregador, o feed é quem sabe qual item é este; a página de terceiro devolve o
    nome do veículo (o bug do "The Boar", ago/2026)."""
    fonte = _seed_fonte(migrated_conn, slug="agreg2", url="https://feed.teste.invalid/ag2")
    url_item = "https://veiculo.invalid/outra"
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://veiculo.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ag2").mock(
        return_value=httpx.Response(200, content=_feed_com_stub(url_item))
    )
    respx_mock.get(url_item).mock(
        return_value=httpx.Response(200, content=_pagina_jsonld("Corpo qualquer."))
    )

    with Fetcher(user_agent="teste") as fetcher:
        ingest_fonte(migrated_conn, fonte, fetcher, raw_base=tmp_path)

    titulo = migrated_conn.execute("SELECT titulo FROM documento").fetchone()["titulo"]
    assert titulo == "Greve nos centros de distribuicao"


class TestPreferenciaDeTexto:
    """Exercita `_buscar_pagina_de_origem` direto, não pelo `ingest_fonte`, porque o
    estado que importa aqui — o feed JÁ ter entregue texto e mesmo assim a página ser
    buscada — é difícil de montar por um feed de mentira: `trafilatura` não extrai de
    fragmento curto de RSS, então um `<description>` pequeno chega como None de
    qualquer jeito. Montar o `_Extraido` na mão testa a regra, não o fixture."""

    def _fetcher_devolvendo(self, respx_mock: object, url: str, corpo: bytes) -> Fetcher:
        respx_mock.get("https://veiculo.invalid/robots.txt").mock(
            return_value=httpx.Response(404)
        )
        respx_mock.get(url).mock(return_value=httpx.Response(200, content=corpo))
        return Fetcher(user_agent="teste")

    def test_pagina_quase_so_navegacao_nao_apaga_o_resumo_do_feed(
        self, respx_mock: object
    ) -> None:
        """`trafilatura` roda com `favor_recall=True`, então uma página de menu devolve
        "menu". A troca incondicional gravava esses quatro caracteres no lugar de um
        resumo de verdade — e é esse texto que vai no prompt dos Tiers 1 e 2."""
        url = "https://veiculo.invalid/menu"
        do_feed = _Extraido(texto="Resumo curto que o feed trouxe.", titulo="T", data_pub=None)
        with self._fetcher_devolvendo(
            respx_mock, url, b"<html><body><nav>menu</nav></body></html>"
        ) as fetcher:
            r = _buscar_pagina_de_origem(fetcher, url, do_feed)
        assert r.texto == "Resumo curto que o feed trouxe."
        assert r.bruto is not None, "arquiva o HTML mesmo quando o texto dele foi recusado"

    def test_artigo_de_verdade_ganha_do_stub(self, respx_mock: object) -> None:
        """O caso normal não pode ter mudado: buscar a página existe para justamente
        trocar o stub pelo corpo do artigo."""
        url = "https://veiculo.invalid/artigo"
        do_feed = _Extraido(texto="Stub.", titulo="T", data_pub=None)
        with self._fetcher_devolvendo(
            respx_mock, url, _artigo_html("greve nos centros de distribuicao")
        ) as fetcher:
            r = _buscar_pagina_de_origem(fetcher, url, do_feed)
        assert r.texto and len(r.texto) > 100
        assert r.via == "trafilatura"

    def test_falha_de_rede_mantem_o_que_o_feed_deu(self, respx_mock: object) -> None:
        respx_mock.get("https://veiculo.invalid/robots.txt").mock(
            return_value=httpx.Response(404)
        )
        respx_mock.get("https://veiculo.invalid/fora").mock(return_value=httpx.Response(500))
        do_feed = _Extraido(texto="Resumo.", titulo="T", data_pub=None)
        with Fetcher(user_agent="teste") as fetcher:
            r = _buscar_pagina_de_origem(fetcher, "https://veiculo.invalid/fora", do_feed)
        assert r.texto == "Resumo."
        assert r.bruto is None


def test_dedup_por_url_normalizada_pega_variante_com_utm(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """O Tier 1 deduplicava só por `url_canonica` exata. O mesmo artigo republicado com
    rastreamento diferente passava direto — `content_hash` não salva, porque o HTML de
    duas variantes raramente é byte-idêntico."""
    fonte = _seed_fonte(migrated_conn, slug="agreg4", url="https://feed.teste.invalid/ag4")
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://veiculo.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://veiculo.invalid/greve").mock(
        return_value=httpx.Response(200, content=_pagina_jsonld("Primeira versao do corpo."))
    )
    respx_mock.get("https://veiculo.invalid/greve?utm_source=newsletter").mock(
        return_value=httpx.Response(200, content=_pagina_jsonld("Segunda versao, outro HTML."))
    )

    with Fetcher(user_agent="teste") as fetcher:
        respx_mock.get("https://feed.teste.invalid/ag4").mock(
            return_value=httpx.Response(
                200, content=_feed_com_stub("https://veiculo.invalid/greve")
            )
        )
        primeira = ingest_fonte(migrated_conn, fonte, fetcher, raw_base=tmp_path)

        respx_mock.get("https://feed.teste.invalid/ag4").mock(
            return_value=httpx.Response(
                200,
                content=_feed_com_stub("https://veiculo.invalid/greve?utm_source=newsletter"),
            )
        )
        segunda = ingest_fonte(migrated_conn, fonte, fetcher, raw_base=tmp_path)

    assert primeira.novos == 1
    assert segunda.novos == 0
    assert segunda.duplicados == 1


def test_html_da_pagina_e_arquivado_para_reprocessamento(
    respx_mock: object, migrated_conn: sqlite3.Connection, tmp_path: Path
) -> None:
    """`html_bruto_path` era escrito só por Tier 2/3 — documento vindo de feed não
    tinha o que `reextract` reprocessar."""
    fonte = _seed_fonte(migrated_conn, slug="agreg5", url="https://feed.teste.invalid/ag5")
    url_item = "https://veiculo.invalid/arquivada"
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://veiculo.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ag5").mock(
        return_value=httpx.Response(200, content=_feed_com_stub(url_item))
    )
    respx_mock.get(url_item).mock(
        return_value=httpx.Response(200, content=_pagina_jsonld("Corpo arquivado."))
    )

    with Fetcher(user_agent="teste") as fetcher:
        ingest_fonte(migrated_conn, fonte, fetcher, raw_base=tmp_path)

    doc = migrated_conn.execute("SELECT html_bruto_path, dominio FROM documento").fetchone()
    assert doc["dominio"] == "veiculo.invalid"
    assert doc["html_bruto_path"]
    assert (tmp_path / doc["html_bruto_path"]).exists()


def test_sem_raw_base_nao_arquiva_mas_coleta_igual(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """`raw_base=None` é o default — quem chama sem diretório de arquivo (teste, ou um
    chamador antigo) continua coletando, só não guarda o HTML."""
    fonte = _seed_fonte(migrated_conn, slug="agreg6", url="https://feed.teste.invalid/ag6")
    url_item = "https://veiculo.invalid/sem-arquivo"
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://veiculo.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ag6").mock(
        return_value=httpx.Response(200, content=_feed_com_stub(url_item))
    )
    respx_mock.get(url_item).mock(
        return_value=httpx.Response(200, content=_pagina_jsonld("Corpo qualquer."))
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.novos == 1
    doc = migrated_conn.execute("SELECT html_bruto_path, texto FROM documento").fetchone()
    assert doc["html_bruto_path"] is None
    assert doc["texto"] == "Corpo qualquer."


def test_feed_com_limite_de_taxa_nao_quebra_o_run(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """`limite_taxa` é status novo. Sem entrar em STATUS_SEM_CORPO, o Tier 1 seguiria
    para o `assert resultado.body is not None` e derrubaria o estágio inteiro."""
    fonte = _seed_fonte(migrated_conn, slug="agreg7", url="https://feed.teste.invalid/ag7")
    respx_mock.get("https://feed.teste.invalid/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ag7").mock(
        return_value=httpx.Response(429, headers={"retry-after": "0"})
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.status == "limite_taxa"
    assert resultado.novos == 0
    assert resultado.novos == 0


def test_titulo_do_feed_ganha_do_titulo_da_pagina_de_terceiro(
    respx_mock: object, migrated_conn: sqlite3.Connection
) -> None:
    """Regressão: num agregador (LabourStart) o link vai para o site de um terceiro, e
    o `extract_metadata` do trafilatura devolve o nome do VEÍCULO quando a página não
    marca a manchete de forma reconhecível. Antes de 2026-08-25 esse nome sobrescrevia
    a manchete que o próprio feed já trazia — o documento entrava no banco chamado
    "The Boar". O título vai no prompt dos Tiers 1 e 2, então não é cosmético."""
    fonte = _seed_fonte(migrated_conn, slug="agregador", url="https://feed.teste.invalid/ls")

    manchete = "Amazon workers in Coventry resist digital surveillance"
    feed = f"""<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><title>Agregador</title>
      <item>
        <title>{manchete}</title>
        <link>https://veiculo.teste.invalid/artigo</link>
        <description>Agregador headline - Source: The Boar</description>
      </item>
    </channel></rss>""".encode()

    # `<title>` da página é o nome do veículo, não a manchete — o caso real.
    pagina = (
        b"<html><head><title>The Boar</title></head><body><article>"
        b"<p>" + (b"Amazon workers in Coventry have been at the cutting edge of a fight. " * 12)
        + b"</p></article></body></html>"
    )

    for host in ("feed.teste.invalid", "veiculo.teste.invalid"):
        respx_mock.get(f"https://{host}/robots.txt").mock(return_value=httpx.Response(404))
    respx_mock.get("https://feed.teste.invalid/ls").mock(
        return_value=httpx.Response(200, content=feed)
    )
    respx_mock.get("https://veiculo.teste.invalid/artigo").mock(
        return_value=httpx.Response(200, content=pagina)
    )

    with Fetcher(user_agent="teste") as fetcher:
        resultado = ingest_fonte(migrated_conn, fonte, fetcher)

    assert resultado.novos == 1
    gravado = migrated_conn.execute(
        "SELECT titulo, texto FROM documento WHERE url_canonica LIKE '%veiculo%'"
    ).fetchone()
    assert gravado["titulo"] == manchete, "título da página sobrescreveu a manchete do feed"
    assert gravado["texto"] and "Coventry" in gravado["texto"], "corpo veio da página, como antes"
