"""Proposta de vínculo/fusão de evento — nunca automática. IMPLEMENTATION_PLAN.md §7 M5.

`propor_vinculo()` só PROPÕE: quem chama decide gravar como `evento.status_verificacao
='proposto'`. Nada aqui marca 'ratificado' — essa transição é ação humana exclusiva
(mesma regra que já vale para `campanha.e_transnacional`, IMPLEMENTATION_PLAN.md §3.2).

Limiar calibrado nesta sessão com o modelo real (`cluster/embeddings.py`) contra pares
sintéticos mas realistas — não é um chute:
  mesmo evento (pt vs en, frase completa ou resumo)....... similaridade 0.85–0.92
  evento diferente, mesma empresa/local, data próxima..... similaridade 0.27–0.46
A margem é folgada (~0.4), então 0.75 tem sobra dos dois lados. Isto NÃO substitui
validação contra o gold real da Fase 0 (M0) — que ainda não existe.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from synditracker.cluster.store import VectorStore
from synditracker.resolve.blocking import ChaveBloco, blocos_candidatos

LIMIAR_SIMILARIDADE_EVENTO = 0.75


@dataclass(frozen=True)
class PropostaVinculo:
    evento_id_existente: int | None  # None = propõe abrir evento novo
    similaridade: float | None  # None quando não havia nenhum candidato no bloco


def propor_vinculo(
    vetor: np.ndarray,
    chave: ChaveBloco,
    store: VectorStore,
    *,
    limiar: float = LIMIAR_SIMILARIDADE_EVENTO,
    janela_dias: int = 5,
) -> PropostaVinculo:
    """Busca o evento mais parecido dentro do bloco (e vizinhos, para a borda do bucket
    — ver resolve/blocking.py). Acima do limiar, propõe juntar; senão, propõe novo."""
    candidatos = store.buscar(
        vetor, k=1, blocos=blocos_candidatos(chave, janela_dias=janela_dias)
    )
    if not candidatos:
        return PropostaVinculo(evento_id_existente=None, similaridade=None)
    melhor = candidatos[0]
    if melhor.similaridade >= limiar:
        return PropostaVinculo(
            evento_id_existente=melhor.item_id, similaridade=melhor.similaridade
        )
    return PropostaVinculo(evento_id_existente=None, similaridade=melhor.similaridade)
