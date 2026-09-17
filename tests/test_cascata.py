"""Cascata de provedores de busca — item 3.3 do MELHORIAS_DESCOBERTA.md.

Ter dois provedores sem cascata só significa escolher qual vai falhar sozinho. O que
esta suíte prende é a diferença: falha de um tenta o próximo, 429 tira o provedor de
cena pelo resto da execução, e a cascata NUNCA engole um 429 quando todos falham —
`discover/sweep.py` usa esse status para aplicar backoff no alvo (PRECOLETA.md §11).
"""

from __future__ import annotations

import pytest

from synditracker.discover.cascata import ProvedorEmCascata
from synditracker.discover.gdelt import ArtigoBusca, ResultadoBusca


class _Falso:
    def __init__(self, nome: str, respostas: list[ResultadoBusca]) -> None:
        self.nome = nome
        self._respostas = respostas
        self.chamadas = 0
        self.fechado = False

    def buscar(
        self,
        consulta: str,
        *,
        idioma: str | None = None,
        maxrecords: int = 75,
        timespan: str = "7d",
    ) -> ResultadoBusca:
        self.chamadas += 1
        indice = min(self.chamadas - 1, len(self._respostas) - 1)
        return self._respostas[indice]

    def close(self) -> None:
        self.fechado = True


def _ok(n: int = 1) -> ResultadoBusca:
    return ResultadoBusca(
        status="ok",
        artigos=tuple(
            ArtigoBusca(url=f"https://x.invalid/{i}", titulo=None, idioma=None,
                        pais_fonte=None, publicado_em=None)
            for i in range(n)
        ),
    )


_ERRO = ResultadoBusca(status="erro", erro="handshake timeout")
_429 = ResultadoBusca(status="429", erro="rate limit")


def test_exige_ao_menos_um_provedor() -> None:
    with pytest.raises(ValueError, match="ao menos um"):
        ProvedorEmCascata([])


def test_primeiro_provedor_ok_nao_chama_o_segundo() -> None:
    a, b = _Falso("a", [_ok(3)]), _Falso("b", [_ok(9)])
    r = ProvedorEmCascata([a, b]).buscar("greve")
    assert r.status == "ok"
    assert len(r.artigos) == 3
    assert b.chamadas == 0, "reserva não deve ser acionada à toa"


def test_erro_no_primeiro_cai_para_o_segundo() -> None:
    a, b = _Falso("a", [_ERRO]), _Falso("b", [_ok(2)])
    r = ProvedorEmCascata([a, b]).buscar("greve")
    assert r.status == "ok"
    assert len(r.artigos) == 2
    assert a.chamadas == 1 and b.chamadas == 1


def test_429_suspende_o_provedor_pelo_resto_da_execucao() -> None:
    """O 429 do GDELT é por CLIENTE, não por consulta — insistir no braço seguinte só
    gasta tempo para levar 429 de novo."""
    a, b = _Falso("a", [_429]), _Falso("b", [_ok(1)])
    cascata = ProvedorEmCascata([a, b])

    cascata.buscar("primeira")
    cascata.buscar("segunda")
    cascata.buscar("terceira")

    assert a.chamadas == 1, "suspenso depois do primeiro 429"
    assert b.chamadas == 3
    assert cascata.suspensos == frozenset({"a"})


def test_erro_nao_suspende_so_429_suspende() -> None:
    """Erro de rede é soluço; 429 é o servidor pedindo para parar. Só o segundo merece
    tirar o provedor de cena."""
    a, b = _Falso("a", [_ERRO]), _Falso("b", [_ok(1)])
    cascata = ProvedorEmCascata([a, b])
    cascata.buscar("primeira")
    cascata.buscar("segunda")
    assert a.chamadas == 2
    assert cascata.suspensos == frozenset()


def test_todos_falham_devolve_o_primeiro_preservando_o_429() -> None:
    """A cascata não pode mascarar a falha: `sweep` aplica backoff no alvo olhando o
    `status="429"`, e engoli-lo quebraria o PRECOLETA.md §11."""
    a, b = _Falso("a", [_429]), _Falso("b", [_ERRO])
    r = ProvedorEmCascata([a, b]).buscar("greve")
    assert r.status == "429"


def test_todos_suspensos_ainda_devolve_status_honesto() -> None:
    a, b = _Falso("a", [_429]), _Falso("b", [_429])
    cascata = ProvedorEmCascata([a, b])
    cascata.buscar("primeira")
    assert cascata.suspensos == frozenset({"a", "b"})
    r = cascata.buscar("segunda")
    assert r.status == "429", "sem provedor disponível, o status ainda tem que ser real"


def test_contabiliza_quem_respondeu() -> None:
    """Uma varredura que rodou inteira no provedor de reserva precisa poder dizer isso."""
    a, b = _Falso("a", [_ERRO]), _Falso("b", [_ok(1)])
    cascata = ProvedorEmCascata([a, b])
    cascata.buscar("x")
    cascata.buscar("y")
    assert cascata.sucessos_por_provedor == {"b": 2}
    assert cascata.tentativas_por_provedor == {"a": 2, "b": 2}


def test_telemetria_reflete_a_consulta_corrente_e_nao_sucesso_acumulado() -> None:
    a = _Falso("a", [_ok(), _ERRO])
    b = _Falso("b", [_ok()])
    cascata = ProvedorEmCascata([a, b])

    cascata.buscar("primeira")
    cascata.buscar("segunda")

    assert cascata.ultimo_provedor_respondente == "b"
    assert [
        (t.provedor, t.status, t.suspenso_apos) for t in cascata.ultimas_tentativas
    ] == [("a", "erro", False), ("b", "ok", False)]


def test_telemetria_preserva_429_quando_fallback_responde() -> None:
    cascata = ProvedorEmCascata([_Falso("a", [_429]), _Falso("b", [_ok()])])

    cascata.buscar("greve")

    assert cascata.ultimo_provedor_respondente == "b"
    assert [
        (t.provedor, t.status, t.suspenso_apos) for t in cascata.ultimas_tentativas
    ] == [("a", "429", True), ("b", "ok", False)]


def test_nome_lista_a_ordem_da_cascata() -> None:
    assert ProvedorEmCascata([_Falso("gdelt", [_ok()]), _Falso("bing", [_ok()])]).nome == (
        "gdelt+bing"
    )


def test_close_propaga_para_todos() -> None:
    a, b = _Falso("a", [_ok()]), _Falso("b", [_ok()])
    ProvedorEmCascata([a, b]).close()
    assert a.fechado and b.fechado


def test_argumentos_sao_repassados_intactos() -> None:
    recebidos: dict[str, object] = {}

    class _Espiao(_Falso):
        def buscar(
            self, consulta: str, *, idioma: str | None = None,
            maxrecords: int = 75, timespan: str = "7d",
        ) -> ResultadoBusca:
            recebidos.update(
                {"consulta": consulta, "idioma": idioma,
                 "maxrecords": maxrecords, "timespan": timespan}
            )
            return _ok()

    ProvedorEmCascata([_Espiao("e", [])]).buscar(
        "greve geral", idioma="pt", maxrecords=30, timespan="14d"
    )
    assert recebidos == {
        "consulta": "greve geral", "idioma": "pt", "maxrecords": 30, "timespan": "14d",
    }
