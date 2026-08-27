"""IMPLEMENTATION_PLAN.md §7 M6. Cobre explicitamente o caso exigido pelo critério de
aceite: distinguir coordenação real (ator comum) de coincidência temporal (sem ator
comum) — é para isso que `evidencia_coordenacao` existe.

Alvo polimórfico (PRECOLETA.md §6.2, 2026-08-05): os testes de empresa usam
`_evento_empresa` (o caso legado, mais comum); `_evento_setor`/`_evento_estado` cobrem
os casos que `empresa_id` cru deixava de fora — greve geral setorial, campanha
legislativa contra um Estado."""

from __future__ import annotations

from synditracker.campaign.link import (
    AtorDoEvento,
    ChaveAlvo,
    EventoParaCampanha,
    propor_campanhas,
)

UNI = AtorDoEvento(organizacao_id=1, nivel="internacional")
LOCAL_BR = AtorDoEvento(organizacao_id=2, nivel="local")
LOCAL_DE = AtorDoEvento(organizacao_id=3, nivel="local")
NACIONAL_US = AtorDoEvento(organizacao_id=4, nivel="nacional")


def _evento_empresa(
    evento_id: int, empresa_id: int, data: str, pais: str, atores: frozenset[AtorDoEvento]
) -> EventoParaCampanha:
    return EventoParaCampanha(
        evento_id=evento_id,
        alvo=ChaveAlvo(tipo="empresa", empresa_id=empresa_id),
        data_inicio=data,
        paises=frozenset({pais}),
        atores=atores,
    )


def test_propoe_campanha_com_coordenador_quando_ha_ator_comum() -> None:
    e1 = _evento_empresa(1, 100, "2025-11-28", "BR", frozenset({UNI, LOCAL_BR}))
    e2 = _evento_empresa(2, 100, "2025-11-28", "DE", frozenset({UNI, LOCAL_DE}))

    propostas = propor_campanhas([e1, e2])

    assert len(propostas) == 1
    proposta = propostas[0]
    assert proposta.alvo == ChaveAlvo(tipo="empresa", empresa_id=100)
    assert set(proposta.paises) == {"BR", "DE"}
    assert proposta.corpo_coordenador_id == UNI.organizacao_id
    assert "coordenação real" in proposta.evidencia_coordenacao


def test_propoe_campanha_sem_coordenador_quando_coincidencia_temporal() -> None:
    """O caso central do critério de aceite: mesmo alvo, janela, ≥2 países — mas
    NENHUM ator em comum entre os eventos. Não deveria propor um corpo_coordenador nem
    afirmar coordenação; deveria sinalizar suspeita de coincidência."""
    e1 = _evento_empresa(1, 200, "2025-12-01", "FR", frozenset({LOCAL_BR}))
    e2 = _evento_empresa(2, 200, "2025-12-03", "IT", frozenset({LOCAL_DE}))

    propostas = propor_campanhas([e1, e2])

    assert len(propostas) == 1
    proposta = propostas[0]
    assert proposta.corpo_coordenador_id is None
    assert "coincidência" in proposta.evidencia_coordenacao
    assert "revisar manualmente" in proposta.evidencia_coordenacao


def test_nao_propoe_quando_so_um_pais() -> None:
    e1 = _evento_empresa(1, 300, "2025-11-01", "BR", frozenset())
    e2 = _evento_empresa(2, 300, "2025-11-02", "BR", frozenset())
    assert propor_campanhas([e1, e2]) == []


def test_nao_propoe_quando_eventos_fora_da_janela() -> None:
    e1 = _evento_empresa(1, 400, "2025-01-01", "BR", frozenset())
    e2 = _evento_empresa(2, 400, "2025-06-01", "DE", frozenset())
    assert propor_campanhas([e1, e2], janela_dias=10) == []


def test_empresas_diferentes_geram_propostas_separadas() -> None:
    e1 = _evento_empresa(1, 500, "2025-11-28", "BR", frozenset({UNI}))
    e2 = _evento_empresa(2, 500, "2025-11-28", "DE", frozenset({UNI}))
    e3 = _evento_empresa(3, 600, "2025-11-28", "US", frozenset({UNI}))
    e4 = _evento_empresa(4, 600, "2025-11-28", "FR", frozenset({UNI}))

    propostas = propor_campanhas([e1, e2, e3, e4])

    assert len(propostas) == 2
    empresas = {p.alvo.empresa_id for p in propostas}
    assert empresas == {500, 600}


def test_coordenador_prefere_nivel_mais_internacional() -> None:
    """Quando há mais de um ator comum, o mais internacional é o proposto —
    coordenadores de campanha transnacional tendem a ser atores de nível mais alto."""
    ambos = frozenset({UNI, NACIONAL_US})
    e1 = _evento_empresa(1, 700, "2025-11-28", "BR", ambos)
    e2 = _evento_empresa(2, 700, "2025-11-28", "DE", ambos)

    propostas = propor_campanhas([e1, e2])

    assert propostas[0].corpo_coordenador_id == UNI.organizacao_id


def test_agrupa_mais_de_dois_eventos_no_mesmo_grupo() -> None:
    e1 = _evento_empresa(1, 800, "2025-11-28", "BR", frozenset({UNI}))
    e2 = _evento_empresa(2, 800, "2025-11-29", "DE", frozenset({UNI}))
    e3 = _evento_empresa(3, 800, "2025-11-30", "US", frozenset({UNI}))

    propostas = propor_campanhas([e1, e2, e3])

    assert len(propostas) == 1
    assert set(propostas[0].evento_ids) == {1, 2, 3}
    assert set(propostas[0].paises) == {"BR", "DE", "US"}


def test_evento_com_multiplos_paises_conta_para_o_total() -> None:
    """Um evento já com 2 países extraídos pelo Tier 2 basta sozinho para propor
    campanha, mesmo sem nenhum segundo evento."""
    multi_pais = EventoParaCampanha(
        evento_id=1,
        alvo=ChaveAlvo(tipo="empresa", empresa_id=900),
        data_inicio="2025-11-28",
        paises=frozenset({"BR", "DE"}),
        atores=frozenset({UNI}),
    )
    propostas = propor_campanhas([multi_pais])
    assert len(propostas) == 1
    assert set(propostas[0].paises) == {"BR", "DE"}


def test_lista_vazia_nao_propoe_nada() -> None:
    assert propor_campanhas([]) == []


# ─────────── Alvo polimórfico: setor e estado (PRECOLETA.md §6.2) ───────────


def _evento_setor(
    evento_id: int, setor: str, data: str, pais: str, atores: frozenset[AtorDoEvento]
) -> EventoParaCampanha:
    return EventoParaCampanha(
        evento_id=evento_id,
        alvo=ChaveAlvo(tipo="setor", setor=setor),
        data_inicio=data,
        paises=frozenset({pais}),
        atores=atores,
    )


def _evento_estado(
    evento_id: int, pais_alvo: str, data: str, pais_evento: str, atores: frozenset[AtorDoEvento]
) -> EventoParaCampanha:
    return EventoParaCampanha(
        evento_id=evento_id,
        alvo=ChaveAlvo(tipo="estado", pais=pais_alvo),
        data_inicio=data,
        paises=frozenset({pais_evento}),
        atores=atores,
    )


def test_greve_setorial_sem_empresa_e_agrupada_por_setor() -> None:
    """Greve geral/rodada setorial não tem empresa única — antes desta mudança, um
    evento assim nem entrava no agrupamento (empresa_id era obrigatório)."""
    e1 = _evento_setor(1, "logistica", "2025-11-28", "BR", frozenset({UNI}))
    e2 = _evento_setor(2, "logistica", "2025-11-28", "AR", frozenset({UNI}))

    propostas = propor_campanhas([e1, e2])

    assert len(propostas) == 1
    assert propostas[0].alvo == ChaveAlvo(tipo="setor", setor="logistica")


def test_campanha_legislativa_contra_estado_e_agrupada_por_pais() -> None:
    """Campanha por lei de diligência devida (CSDDD, Lieferkettengesetz) ou queixa à
    OIT: o alvo é o Estado, não uma empresa."""
    e1 = _evento_estado(1, "DE", "2025-11-28", "DE", frozenset({UNI}))
    e2 = _evento_estado(2, "DE", "2025-12-02", "FR", frozenset({UNI}))

    propostas = propor_campanhas([e1, e2])

    assert len(propostas) == 1
    assert propostas[0].alvo == ChaveAlvo(tipo="estado", pais="DE")


def test_setor_e_estado_nao_se_misturam_mesmo_com_paises_coincidentes() -> None:
    setor = _evento_setor(1, "logistica", "2025-11-28", "BR", frozenset({UNI}))
    estado = _evento_estado(2, "BR", "2025-11-28", "BR", frozenset({UNI}))
    # cada um sozinho só tem 1 país -> nenhuma proposta, mas o teste real é que eles
    # não se combinam entre si (chaves de alvo diferentes) mesmo compartilhando data/país
    assert propor_campanhas([setor, estado]) == []


def test_alvo_tipo_nenhum_nunca_se_agrupa() -> None:
    """Sem alvo identificável, não há base para inferir 'mesmo alvo' — a decisão
    travada nº 3 exige derivação por junção, e junção precisa de algo em comum."""
    e1 = EventoParaCampanha(
        evento_id=1, alvo=ChaveAlvo(tipo="nenhum"), data_inicio="2025-11-28",
        paises=frozenset({"BR"}), atores=frozenset({UNI}),
    )
    e2 = EventoParaCampanha(
        evento_id=2, alvo=ChaveAlvo(tipo="nenhum"), data_inicio="2025-11-28",
        paises=frozenset({"DE"}), atores=frozenset({UNI}),
    )
    assert propor_campanhas([e1, e2]) == []


def test_chave_alvo_valida_campos_obrigatorios_por_tipo() -> None:
    import pytest

    with pytest.raises(ValueError, match="empresa_id"):
        ChaveAlvo(tipo="empresa")
    with pytest.raises(ValueError, match="setor"):
        ChaveAlvo(tipo="setor")
    with pytest.raises(ValueError, match="pais"):
        ChaveAlvo(tipo="estado")
    ChaveAlvo(tipo="nenhum")  # não levanta


def test_evento_com_data_ilegivel_fica_de_fora_sem_derrubar_o_estagio() -> None:
    """Regressão de 2026-08-25: uma data com precisão parcial gravada por um LLM
    ("2025-07") derrubava a cadeia inteira da UI em `date.fromisoformat`. Campanha é
    definida por janela temporal (CLAUDE.md, decisão travada nº 3), então evento sem
    data situável não entra no agrupamento — mas os outros continuam sendo agrupados."""
    e1 = _evento_empresa(1, 100, "2025-11-28", "BR", frozenset({UNI, LOCAL_BR}))
    e2 = _evento_empresa(2, 100, "2025-11-28", "DE", frozenset({UNI, LOCAL_DE}))
    ruim = _evento_empresa(3, 100, "2025-11", "FR", frozenset({UNI}))

    propostas = propor_campanhas([e1, e2, ruim])

    agrupados = {eid for p in propostas for eid in p.evento_ids}
    assert 3 not in agrupados, "evento com data ilegível não deveria ser agrupado"
    assert {1, 2} <= agrupados, "os eventos válidos continuam formando campanha"
