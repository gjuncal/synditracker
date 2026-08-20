from __future__ import annotations

from synditracker.resolve.blocking import blocos_candidatos, chave_bloco


def test_mesma_data_mesmo_bucket() -> None:
    a = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    b = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    assert a == b


def test_datas_proximas_dentro_da_janela_podem_cair_no_mesmo_bucket() -> None:
    # conferido: com janela=5 e época 1970-01-01, essas duas datas caem no mesmo bucket
    a = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-03", janela_dias=5)
    b = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-06", janela_dias=5)
    assert a == b


def test_empresa_ou_pais_diferentes_geram_bucket_diferente() -> None:
    base = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    outra_empresa = chave_bloco(empresa_id=2, pais="BR", data_evento="2025-11-28")
    outro_pais = chave_bloco(empresa_id=1, pais="US", data_evento="2025-11-28")
    assert base != outra_empresa
    assert base != outro_pais


def test_blocos_candidatos_inclui_vizinhos() -> None:
    chave = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28", janela_dias=5)
    candidatos = blocos_candidatos(chave, janela_dias=5)
    assert len(candidatos) == 3
    assert chave in candidatos


def test_blocos_candidatos_cobre_borda_de_bucket() -> None:
    """Problema de borda documentado em resolve/blocking.py: duas datas a poucos dias de
    distância podem cair em buckets fixos diferentes. blocos_candidatos() do lado de UMA
    delas tem que enxergar o bucket da outra. Datas conferidas: com janela=5 e a época em
    1970-01-01, 2025-11-01 e 2025-11-03 caem em buckets fixos diferentes apesar de só 2
    dias de distância — exatamente o caso que blocos_candidatos() existe para cobrir."""
    janela = 5
    a = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-01", janela_dias=janela)
    b = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-03", janela_dias=janela)
    assert a != b
    assert b in blocos_candidatos(a, janela_dias=janela)
    assert a in blocos_candidatos(b, janela_dias=janela)


def test_aceita_data_com_horario_iso() -> None:
    a = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28")
    b = chave_bloco(empresa_id=1, pais="BR", data_evento="2025-11-28T14:30:00")
    assert a == b
