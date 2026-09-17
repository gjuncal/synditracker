"""Resolução de entidade: nome de organização/empresa (texto livre do LLM) → ID canônico.
IMPLEMENTATION_PLAN.md §7 M5.

Achado empírico desta sessão, medido contra pares reais do gazetteer
(config/sindical/gazetteer.yaml) antes de fixar o limiar abaixo: similaridade trigram
pura NÃO separa "mesma entidade" de "entidade diferente" com um único limiar confiável.
Ex.: sim("Amazon", "Amazon.com") = 0.43 (MESMA entidade, mas resolve por alias exato, não
por isso) é MENOR que sim("Amazon", "Amazon Flex") = 0.50 (entidades DIFERENTES no nosso
gazetteer — programa de entrega, modelado como `empresa` própria). Uma varredura
completa contra todo o gazetteer real (script desta sessão, não refeito automaticamente)
achou exatamente esse par como o único acima de 0.4 entre entidades distintas — por
isso o limiar final é 0.55, não 0.5: fica acima de 0.50 (evita fundir Amazon/Amazon
Flex) e ainda abaixo de 0.571 (pega "Whole Foods"/"Whole Foods Market"). Siglas como
"AMZN"/"AWS" não compartilham trigrama nenhum com o nome por extenso — isso é limitação
estrutural de comparação de string, não erro de calibração.

Decisão de design: resolução de entidade erra para o lado da PRECISÃO, não do recall —
o oposto do filtro Tier 0. Fundir duas organizações diferentes sob um único ID corrompe
Evento → Campanha → Codificação de um jeito difícil de detectar depois; deixar de fundir
só cria uma linha canônica duplicada, que um humano resolve depois (M7). Por isso:
1. Match exato (normalizado) primeiro — pega repetição literal e alias já cadastrado.
2. Match fuzzy por trigram com limiar conservador (0.55) — pega variação pequena
   ("Whole Foods" / "Whole Foods Market"), não tenta expandir sigla nem funde
   sub-marca/programa com a empresa-mãe.
3. Abaixo do limiar → cria entidade canônica nova. Sigla/abreviação (AWS, AMZN, ver.di
   como "verdi") só resolve certo se já estiver cadastrada como alias — por isso
   `seed_from_gazetteer()` existe e é chamada por `synditracker init`: carrega os
   aliases curados do gazetteer.yaml antes de qualquer extração real rodar.

**Mundo aberto (PRECOLETA.md §6.1, 2026-08-05).** A arquitetura já era mundo aberto —
abaixo do limiar sempre cria entidade nova. O que muda com escopo global: o limiar
0,55 foi derivado só do par Amazon/Amazon Flex (0,50) e Whole Foods/Whole Foods Market
(0,571), contra o gazetteer da Amazon — com milhares de organizações no mundo, colisões
de trigrama entre entidades DISTINTAS ficam mais densas e essa janela pode não valer
mais. **Não recalibrado aqui** — precisa de um gold global que ainda não existe
(PRECOLETA.md §11, item 3); mudar o número sem dado seria chute, não correção.

O que ESTE módulo resolve agora é blocagem: `resolver_organizacao` reduz o universo de
candidatos por `nivel` antes de comparar trigram — com milhares de organizações, varrer
todas a cada resolução devolve poder ao limiar (menos ruído de colisão cross-nível) e
economiza trabalho. `resolver_empresa` fica SEM blocagem por enquanto: `empresa` não
tem um campo de país/setor singular e confiável para blocar (só
`paises_operacao`, uma lista serializada) — fabricar uma chave de blocagem fraca aqui
seria pior que não ter nenhuma. Ver PRECOLETA.md §6.1.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from synditracker.filter.gazetteer import GazetteerConfig
from synditracker.filter.tier0 import normalizar
from synditracker.models import Nivel, TipoOrganizacao

LIMIAR_SIMILARIDADE = 0.55


def _trigramas(s: str) -> set[str]:
    s = f"  {s}  "
    return {s[i : i + 3] for i in range(len(s) - 2)}


def similaridade_trigram(a: str, b: str) -> float:
    ta, tb = _trigramas(normalizar(a)), _trigramas(normalizar(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


@dataclass(frozen=True)
class _Candidato:
    id: int
    nome: str


def _melhor_match(nome: str, candidatos: list[_Candidato]) -> tuple[int, float] | None:
    nome_norm = normalizar(nome)
    # match exato primeiro — mais barato e mais confiável que fuzzy
    for cand in candidatos:
        if normalizar(cand.nome) == nome_norm:
            return cand.id, 1.0
    melhor: tuple[int, float] | None = None
    for cand in candidatos:
        score = similaridade_trigram(nome, cand.nome)
        if melhor is None or score > melhor[1]:
            melhor = (cand.id, score)
    return melhor


def resolver_organizacao(
    conn: sqlite3.Connection,
    nome: str,
    *,
    nivel: Nivel,
    tipo: TipoOrganizacao = "sindicato",
) -> int:
    """Blocagem por `nivel` (PRECOLETA.md §6.1): só compara contra organizações do
    MESMO nível declarado pelo LLM. Reduz o universo de candidatos e evita colisão de
    trigrama entre um sindicato local e uma GUF internacional que por acaso
    compartilham substring — o tipo de falso positivo que fica mais provável, não
    menos, à medida que o número de organizações cadastradas cresce com escopo
    global. `nivel` já é obrigatório neste parâmetro há muito tempo (organizacao.nivel
    é NOT NULL no banco); usá-lo para blocar é aproveitar um dado que já existia."""
    nome = nome.strip()
    candidatos = [
        _Candidato(id=row["id"], nome=row["nome_ou_alias"])
        for row in conn.execute(
            "SELECT o.id, o.nome AS nome_ou_alias FROM organizacao o WHERE o.nivel = :nivel "
            "UNION ALL "
            "SELECT oa.organizacao_id AS id, oa.alias AS nome_ou_alias "
            "FROM organizacao_alias oa JOIN organizacao o ON o.id = oa.organizacao_id "
            "WHERE o.nivel = :nivel",
            {"nivel": nivel},
        ).fetchall()
    ]
    match = _melhor_match(nome, candidatos)
    if match is not None and match[1] >= LIMIAR_SIMILARIDADE:
        return match[0]
    cursor = conn.execute(
        "INSERT INTO organizacao (nome, tipo, nivel, setores) VALUES (?, ?, ?, '[]')",
        (nome, tipo, nivel),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def resolver_empresa(conn: sqlite3.Connection, nome: str) -> int:
    nome = nome.strip()
    candidatos = [
        _Candidato(id=row["id"], nome=row["nome_ou_alias"])
        for row in conn.execute(
            "SELECT id, nome AS nome_ou_alias FROM empresa "
            "UNION ALL "
            "SELECT empresa_id AS id, alias AS nome_ou_alias FROM empresa_alias"
        ).fetchall()
    ]
    match = _melhor_match(nome, candidatos)
    if match is not None and match[1] >= LIMIAR_SIMILARIDADE:
        return match[0]
    cursor = conn.execute(
        "INSERT INTO empresa (nome, setores, paises_operacao) VALUES (?, '[]', '[]')", (nome,)
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def seed_from_gazetteer(conn: sqlite3.Connection, gazetteer: GazetteerConfig) -> None:
    """Pré-carrega entidades canônicas + aliases curados do gazetteer.yaml. Sem isso,
    resolver_* só aprende um alias (AWS, AMZN, ver.di) se ele aparecer primeiro sozinho
    e depois for repetido — o que não é garantido. Idempotente: match exato evita
    duplicar em reruns."""
    for item in gazetteer.empresas:
        empresa_id = resolver_empresa(conn, item.termo)
        for alias in item.aliases:
            conn.execute(
                "INSERT OR IGNORE INTO empresa_alias (empresa_id, alias) VALUES (?, ?)",
                (empresa_id, alias),
            )
    for ator in gazetteer.sindicatos_atores:
        organizacao_id = resolver_organizacao(
            conn, ator.termo, nivel=ator.nivel, tipo=ator.tipo
        )
        # O gazetteer é curado; corrige inclusive linhas semeadas por versões antigas,
        # que gravavam toda organização como sindicato.
        conn.execute(
            "UPDATE organizacao SET tipo = ? WHERE id = ?", (ator.tipo, organizacao_id)
        )
        for alias in ator.aliases:
            conn.execute(
                "INSERT OR IGNORE INTO organizacao_alias (organizacao_id, alias) VALUES (?, ?)",
                (organizacao_id, alias),
            )
