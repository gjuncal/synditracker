"""Vínculo de campanha — detecção de transnacionalidade por junção entre Eventos.
IMPLEMENTATION_PLAN.md §7 M6.

Regra (CLAUDE.md decisão travada #3 / DESIGN.md §5b): |distinct(países)| ≥ 2 AND mesmo
ALVO AND janela temporal ≤ N dias. O pipeline PROPÕE — nunca escreve
`campanha.e_transnacional` diretamente (IMPLEMENTATION_PLAN.md §3.2); essa transição é
ação humana exclusiva (M7).

`evidencia_coordenacao` carrega a distinção teórica que interessa: um ator presente em
TODOS os eventos do grupo é sinal de coordenação real; um grupo sem nenhum ator comum é
sinalizado como possível coincidência temporal, não coordenação — é o falso-positivo que
este campo existe para pegar (ver IMPLEMENTATION_PLAN.md §7 M6, critério de aceite).

Janela: cada grupo tem o span total limitado a `janela_dias` a partir do PRIMEIRO evento
do grupo (não é uma cadeia de pares consecutivos) — evita que uma sequência de eventos
não relacionados, cada um a poucos dias do anterior, vire uma campanha de meses por
encadeamento transitivo.

**Alvo polimórfico (PRECOLETA.md §6.2, 2026-08-05).** `empresa_id` cru deixava de fora
classes inteiras de ação sindical transnacional: greve geral/rodada setorial (sem
empresa única), campanha legislativa (CSDDD, Lieferkettengesetz — alvo é o ESTADO),
queixa à OIT sobre liberdade sindical (alvo é o ESTADO). `ChaveAlvo` generaliza
`empresa_id` para `empresa | setor | estado | nenhum` — a regra de agrupamento em si
não muda, só o que conta como "mesmo alvo". Eventos com `alvo.tipo == "nenhum"` NUNCA
se agrupam entre si: sem alvo em comum não há base para inferir coordenação nenhuma.

Achado real desta sessão (demo de ponta a ponta com 4 documentos sintéticos, ver
sessão do M6): agrupar só por (alvo, janela) é mais grosso que "pertence à mesma
campanha" de fato. Um evento SEM NENHUM ator (ex.: nota de contratação de temporários,
`tipo_repertorio='outro'`) que cai na mesma janela de duas greves reais em países
diferentes "envenena" a interseção — mesmo as duas greves compartilhando um ator comum
de verdade, a interseção com o conjunto vazio do terceiro evento zera tudo, e o sistema
corretamente reporta "possível coincidência" em vez de afirmar coordenação. Isto é
INTENCIONAL, não um bug: errar para a cautela aqui é o comportamento certo (mesma lógica
de resolve/entities.py — fusão errada corrompe a cadeia, deixar de fundir só adia para
revisão humana, M7). Refinar isto exigiria pré-filtrar candidatos por relevância
temática antes de agrupar — com volume de escopo global isso deixa de ser "milestone
futuro" e vira necessário, mas os embeddings do M5 já estão no pipeline para viabilizar
quando for feito; não é escopo desta mudança.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from synditracker.models import Nivel

JANELA_PADRAO_DIAS = 10

TipoAlvo = Literal["empresa", "setor", "estado", "nenhum"]

_ORDEM_NIVEL: dict[str, int] = {"internacional": 0, "regional": 1, "nacional": 2, "local": 3}


@dataclass(frozen=True)
class ChaveAlvo:
    """Chave de agrupamento — substitui `empresa_id` cru. Validação no `__post_init__`
    espelha o CHECK constraint da tabela `alvo` (003_descoberta.sql): cada tipo exige
    exatamente o campo que o identifica."""

    tipo: TipoAlvo
    empresa_id: int | None = None
    setor: str | None = None
    pais: str | None = None

    def __post_init__(self) -> None:
        if self.tipo == "empresa" and self.empresa_id is None:
            raise ValueError("ChaveAlvo tipo='empresa' exige empresa_id")
        if self.tipo == "setor" and self.setor is None:
            raise ValueError("ChaveAlvo tipo='setor' exige setor")
        if self.tipo == "estado" and self.pais is None:
            raise ValueError("ChaveAlvo tipo='estado' exige pais")

    def rotulo(self) -> str:
        if self.tipo == "empresa":
            return f"empresa:{self.empresa_id}"
        if self.tipo == "setor":
            return f"setor:{self.setor}"
        if self.tipo == "estado":
            return f"estado:{self.pais}"
        return "nenhum"


@dataclass(frozen=True)
class AtorDoEvento:
    organizacao_id: int
    nivel: Nivel


@dataclass(frozen=True)
class EventoParaCampanha:
    evento_id: int
    alvo: ChaveAlvo
    data_inicio: str  # ISO-8601; eventos sem data não entram no agrupamento
    paises: frozenset[str]
    atores: frozenset[AtorDoEvento]


@dataclass(frozen=True)
class PropostaCampanha:
    alvo: ChaveAlvo
    evento_ids: tuple[int, ...]
    paises: tuple[str, ...]
    data_inicio: str
    data_fim: str
    corpo_coordenador_id: int | None
    evidencia_coordenacao: str


def propor_campanhas(
    eventos: list[EventoParaCampanha], *, janela_dias: int = JANELA_PADRAO_DIAS
) -> list[PropostaCampanha]:
    por_alvo: dict[str, list[EventoParaCampanha]] = {}
    for evento in eventos:
        if evento.alvo.tipo == "nenhum":
            continue  # sem alvo identificável, não há "mesmo alvo" para agrupar contra
        por_alvo.setdefault(evento.alvo.rotulo(), []).append(evento)

    propostas: list[PropostaCampanha] = []
    for lista in por_alvo.values():
        for grupo in _agrupar_por_janela(lista, janela_dias):
            paises = frozenset().union(*(e.paises for e in grupo))
            if len(paises) < 2:
                continue
            propostas.append(_montar_proposta(grupo[0].alvo, grupo, paises))
    return propostas


def _data_valida(valor: str | None) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(valor[:10])
    except ValueError:
        return None


def _agrupar_por_janela(
    eventos: list[EventoParaCampanha], janela_dias: int
) -> list[list[EventoParaCampanha]]:
    # Evento com data ilegível fica FORA do agrupamento em vez de derrubar o estágio.
    # Campanha é definida por janela temporal (CLAUDE.md, decisão travada nº 3) — sem
    # data válida não há como situar o evento numa janela, então agrupá-lo seria pior
    # que deixá-lo de fora. Ver extract/datas.py para de onde vinham essas datas.
    datados = [e for e in eventos if _data_valida(e.data_inicio) is not None]
    ordenados = sorted(datados, key=lambda e: e.data_inicio)
    grupos: list[list[EventoParaCampanha]] = []
    grupo_atual: list[EventoParaCampanha] = []
    ancora: date | None = None

    for evento in ordenados:
        data_evento = _data_valida(evento.data_inicio)
        assert data_evento is not None  # filtrado acima
        if grupo_atual and ancora is not None and (data_evento - ancora).days <= janela_dias:
            grupo_atual.append(evento)
        else:
            if grupo_atual:
                grupos.append(grupo_atual)
            grupo_atual = [evento]
            ancora = data_evento

    if grupo_atual:
        grupos.append(grupo_atual)
    return grupos


def _montar_proposta(
    alvo: ChaveAlvo, grupo: list[EventoParaCampanha], paises: frozenset[str]
) -> PropostaCampanha:
    atores_comuns: set[AtorDoEvento] = set(grupo[0].atores)
    for evento in grupo[1:]:
        atores_comuns &= evento.atores

    datas = sorted(e.data_inicio for e in grupo)
    corpo_coordenador_id = _melhor_coordenador(atores_comuns)

    if corpo_coordenador_id is not None:
        evidencia = (
            f"{len(grupo)} eventos em {len(paises)} países ({', '.join(sorted(paises))}) "
            f"entre {datas[0]} e {datas[-1]}, visando o mesmo alvo ({alvo.rotulo()}). Ator "
            f"presente em TODOS os eventos do grupo: organizacao_id={corpo_coordenador_id} "
            "— sinal de coordenação real, não coincidência."
        )
    else:
        evidencia = (
            f"{len(grupo)} eventos em {len(paises)} países ({', '.join(sorted(paises))}) "
            f"entre {datas[0]} e {datas[-1]}, visando o mesmo alvo ({alvo.rotulo()}), dentro "
            "da janela temporal — mas SEM nenhum ator em comum entre todos os eventos. Pode "
            "ser coincidência temporal, não coordenação: revisar manualmente antes de "
            "considerar transnacional."
        )

    return PropostaCampanha(
        alvo=alvo,
        evento_ids=tuple(e.evento_id for e in grupo),
        paises=tuple(sorted(paises)),
        data_inicio=datas[0],
        data_fim=datas[-1],
        corpo_coordenador_id=corpo_coordenador_id,
        evidencia_coordenacao=evidencia,
    )


def _melhor_coordenador(atores_comuns: set[AtorDoEvento]) -> int | None:
    if not atores_comuns:
        return None
    melhor = min(atores_comuns, key=lambda a: _ORDEM_NIVEL.get(a.nivel, 99))
    return melhor.organizacao_id
