"""Cascata de provedores de busca — item 3.3 do MELHORIAS_DESCOBERTA.md.

`ProvedorBusca` já era `Protocol` desde o M2.6 "para que um segundo provedor possa
entrar depois sem mudar quem chama". Este módulo é o que faz esse segundo provedor
valer alguma coisa: sem cascata, ter dois provedores só significa escolher qual vai
falhar sozinho.

Duas regras, e as duas vêm de medição, não de gosto:

1. **Falha de um provedor tenta o próximo.** Medido em 2026-08-26: o GDELT devolveu
   429 mesmo com 8 s de espaçamento, teve handshake TLS de até 52 s e `WinError 10060`
   intermitente. Com provedor único, cada um desses é um braço da fronteira perdido.

2. **Provedor que devolveu 429 sai de cena pelo resto da execução.** O 429 do GDELT não
   é por consulta, é por cliente — insistir no braço seguinte só gasta tempo para levar
   429 de novo. Isto é memória de EXECUÇÃO, em RAM, não estado persistido: a próxima
   varredura recomeça com todos os provedores disponíveis, porque rate limit passa.

O que a cascata NÃO faz: mascarar a falha. Se todos falharem, ela devolve o resultado do
PRIMEIRO provedor, preservando o `status="429"` que `discover/sweep.py` usa para aplicar
backoff no alvo. Uma cascata que engolisse o 429 quebraria a regra do PRECOLETA.md §11.
"""

from __future__ import annotations

from dataclasses import dataclass

from synditracker.discover.gdelt import ProvedorBusca, ResultadoBusca


@dataclass(frozen=True)
class TentativaProvedor:
    """Resultado sanitizado de uma tentativa da consulta corrente.

    O texto de erro do provedor não entra aqui: ele pode carregar detalhes de rede que
    não pertencem à telemetria persistida. O status já distingue resposta, limite de
    taxa e falha técnica.
    """

    provedor: str
    status: str
    suspenso_apos: bool


class ProvedorEmCascata:
    """Tenta os provedores na ordem dada e devolve a primeira resposta `ok`.

    Uma instância por execução de varredura — a memória de quem levou 429 vive nela.
    """

    def __init__(self, provedores: list[ProvedorBusca]) -> None:
        if not provedores:
            raise ValueError("cascata precisa de ao menos um provedor")
        self._provedores = provedores
        self._suspensos: set[str] = set()
        self.tentativas_por_provedor: dict[str, int] = {}
        self.sucessos_por_provedor: dict[str, int] = {}
        self.ultimas_tentativas: tuple[TentativaProvedor, ...] = ()
        self.ultimo_provedor_respondente: str | None = None

    @property
    def nome(self) -> str:
        return "+".join(p.nome for p in self._provedores)

    @property
    def suspensos(self) -> frozenset[str]:
        """Quem saiu de cena por 429 nesta execução — exposto para relatório, porque uma
        varredura que rodou inteira no provedor de reserva precisa dizer isso."""
        return frozenset(self._suspensos)

    def buscar(
        self,
        consulta: str,
        *,
        idioma: str | None = None,
        maxrecords: int = 75,
        timespan: str = "7d",
    ) -> ResultadoBusca:
        primeiro: ResultadoBusca | None = None
        tentativas: list[TentativaProvedor] = []
        self.ultimas_tentativas = ()
        self.ultimo_provedor_respondente = None
        disponiveis = [p for p in self._provedores if p.nome not in self._suspensos]
        # Todos suspensos: ainda assim tenta o primeiro da lista original, para que a
        # varredura devolva um 429 honesto em vez de um erro inventado por nós.
        for provedor in disponiveis or self._provedores[:1]:
            self.tentativas_por_provedor[provedor.nome] = (
                self.tentativas_por_provedor.get(provedor.nome, 0) + 1
            )
            resultado = provedor.buscar(
                consulta, idioma=idioma, maxrecords=maxrecords, timespan=timespan
            )
            if primeiro is None:
                primeiro = resultado
            if resultado.status == "ok":
                self.sucessos_por_provedor[provedor.nome] = (
                    self.sucessos_por_provedor.get(provedor.nome, 0) + 1
                )
                tentativas.append(
                    TentativaProvedor(
                        provedor=provedor.nome, status=resultado.status, suspenso_apos=False
                    )
                )
                self.ultimas_tentativas = tuple(tentativas)
                self.ultimo_provedor_respondente = provedor.nome
                return resultado
            suspenso = resultado.status == "429"
            if resultado.status == "429":
                self._suspensos.add(provedor.nome)
            tentativas.append(
                TentativaProvedor(
                    provedor=provedor.nome, status=resultado.status, suspenso_apos=suspenso
                )
            )
        assert primeiro is not None
        self.ultimas_tentativas = tuple(tentativas)
        return primeiro

    def close(self) -> None:
        for provedor in self._provedores:
            fechar = getattr(provedor, "close", None)
            if callable(fechar):
                fechar()
