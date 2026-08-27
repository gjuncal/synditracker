"""Encoding declarado do feed — §6c do MELHORIAS_DESCOBERTA.md.

Achado ao vivo em 2026-08-27, no feed árabe do LabourStart (30 itens, o único caminho
de entrada existente para um dos cinco idiomas da onda 2):

    declaração XML ......... encoding="utf-8"
    Content-Type ........... application/xml   (sem charset)
    bytes .................. UTF-8, exceto por títulos que o próprio LabourStart trunca
                             no meio de um caractere multibyte
    feedparser.parse(bytes)  encoding='iso-8859-2'  →  'Ř§Ů„ŘšŘ§Ů...'

A cadeia: o `feedparser` tenta UTF-8 estrito, tropeça nos poucos bytes truncados, e cai
para o `charset_normalizer`. O que ele escolhe é um codec de byte único — e codec de
byte único NUNCA falha, porque mapeia qualquer byte para algum caractere. O resultado é
texto plausível e completamente errado: sem exceção, sem `�`, sem nada que
`extract/lang.fracao_corrompida` (onda 1) possa contar.

O efeito no pipeline é o pior possível: um documento em árabe que o gazetteer árabe não
reconhece, e nenhum sinal de que algo deu errado.

É a mesma lição da onda 1 §1.2 com o sinal invertido — lá o defeito era IMPOR um
encoding fixo, aqui é ADIVINHAR um. A correção é a mesma: usar o que o documento declara.
"""

from __future__ import annotations

import feedparser
import pytest

from synditracker.ingest.tier1_rss import _encoding_declarado, _para_feedparser

# Árabe real, em UTF-8 — e com um caractere multibyte cortado ao meio no segundo título,
# que é a condição exata que fazia o `feedparser` desistir do UTF-8.
_ARABE = "إضراب عمال".encode()
_ARABE_TRUNCADO = "إضراب عمال في وزارة".encode()[:-1]


def _feed(declaracao: bytes, titulo: bytes) -> bytes:
    return (
        declaracao
        + b"<rss version='2.0'><channel><title>t</title>"
        + b"<item><title>" + titulo + b"</title>"
        + b"<link>https://exemplo.org/1</link></item>"
        + b"</channel></rss>"
    )


class TestEncodingDeclarado:
    def test_charset_do_content_type_ganha(self) -> None:
        corpo = _feed(b"<?xml version='1.0' encoding='utf-8'?>", _ARABE)
        assert _encoding_declarado(corpo, "application/xml; charset=windows-1256") == "windows-1256"

    def test_declaracao_xml_quando_o_cabecalho_nao_diz(self) -> None:
        corpo = _feed(b'<?xml version="1.0" encoding="utf-8"?>', _ARABE)
        assert _encoding_declarado(corpo, "application/xml") == "utf-8"

    def test_sem_declaracao_nenhuma_devolve_none(self) -> None:
        assert _encoding_declarado(b"<rss><channel/></rss>", None) is None

    def test_so_olha_o_comeco_do_arquivo(self) -> None:
        """`encoding=` que apareça no CORPO de um item não é declaração de documento —
        limitar a busca ao prólogo evita que o texto de uma notícia sequestre a decisão."""
        corpo = b"<rss>" + b"x" * 600 + b"<?xml version='1.0' encoding='utf-8'?></rss>"
        assert _encoding_declarado(corpo, None) is None


class TestParaFeedparser:
    def test_bytes_utf8_truncados_saem_legiveis_e_nao_em_latin2(self) -> None:
        """O caso do LabourStart árabe. Sem a correção, o título vinha como 'Ř§Ů„...'."""
        corpo = _feed(b"<?xml version='1.0' encoding='utf-8'?>", _ARABE_TRUNCADO)
        d = feedparser.parse(_para_feedparser(corpo, "application/xml"))
        titulo = d.entries[0].title
        assert "إضراب" in titulo
        assert "Ř" not in titulo

    def test_o_byte_quebrado_vira_marca_visivel_e_nao_lixo_plausivel(self) -> None:
        """`errors='replace'` é a escolha deliberada: `\\ufffd` é o que
        `extract/lang.fracao_corrompida` sabe contar. Erro visível vale mais que erro
        plausível — foi exatamente por ser plausível que o Latin-2 passava batido."""
        corpo = _feed(b"<?xml version='1.0' encoding='utf-8'?>", _ARABE_TRUNCADO)
        d = feedparser.parse(_para_feedparser(corpo, "application/xml"))
        assert "�" in d.entries[0].title

    def test_feed_latino_declarado_continua_igual(self) -> None:
        corpo = _feed(b"<?xml version='1.0' encoding='utf-8'?>", b"Greve na Amazon")
        d = feedparser.parse(_para_feedparser(corpo, "application/xml; charset=utf-8"))
        assert d.entries[0].title == "Greve na Amazon"

    def test_sem_declaracao_entrega_os_bytes_crus(self) -> None:
        """Sem declaração não há o que honrar, e aí adivinhar é melhor que impor — é o
        comportamento antigo, preservado de propósito."""
        corpo = b"<rss version='2.0'><channel><item><title>ok</title></item></channel></rss>"
        assert _para_feedparser(corpo, None) is corpo

    def test_codec_desconhecido_nao_derruba_a_ingestao(self) -> None:
        corpo = _feed(b"<?xml version='1.0' encoding='x-inventado-42'?>", b"ok")
        assert _para_feedparser(corpo, None) is corpo

    @pytest.mark.parametrize("declarado", ["utf-8", "UTF-8", "windows-1256", "iso-8859-1"])
    def test_qualquer_declaracao_conhecida_e_honrada(self, declarado: str) -> None:
        corpo = _feed(b"<?xml version='1.0'?>", b"ok")
        assert isinstance(_para_feedparser(corpo, f"text/xml; charset={declarado}"), str)
