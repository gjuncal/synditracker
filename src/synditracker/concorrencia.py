"""Primitivas de concorrência compartilhadas — `jobs/stages.py` (onda 3.4) e
`eval/harness.py` (avaliação contra o gold) precisam das duas, e o harness não pode
importar `jobs.stages`: isso arrastaria banco, clusterização e vínculo de campanha para
dentro de um módulo cuja razão de existir é ser importável sem nada disso.

O contrato que importa está no docstring de `chamar_em_paralelo`: a ordem de saída é a
ordem de ENTRADA, nunca a de conclusão.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor


def lotes[I](itens: Sequence[I], tamanho: int) -> Iterator[Sequence[I]]:
    """Fatia em blocos. O bloco é a unidade de checagem de cancelamento e orçamento:
    com chamadas em paralelo, o teto pode ser ultrapassado por no máximo UM bloco, nunca
    mais que isso."""
    passo = max(1, tamanho)
    for inicio in range(0, len(itens), passo):
        yield itens[inicio : inicio + passo]


def chamar_em_paralelo[I, R](
    itens: Sequence[I], chamada: Callable[[I], R], *, grau: int
) -> list[tuple[R | None, Exception | None]]:
    """Executa `chamada` sobre os itens concorrentemente e devolve os resultados **na
    ordem original**, cada um como `(valor, erro)`.

    A ordem não é detalhe: o pós-processamento do Tier 2 é dependente de ordem — cada
    evento novo entra no `NumpyVectorStore` e muda o que o `propor_vinculo` do documento
    seguinte enxerga. Paralelizar a PERSISTÊNCIA mudaria o resultado da clusterização;
    paralelizar só a chamada de LLM, não.

    Por isso a divisão: aqui dentro só entra trabalho puro (montar prompt, falar com a
    API). Banco, embeddings e resolução de entidade continuam serializados no chamador,
    exatamente na ordem em que estavam antes.

    `grau <= 1` roda em série no thread atual, sem pool — é o caminho que a CLI usava e
    continua sendo bit-a-bit o mesmo quando a concorrência está desligada.
    """

    def _capturar(item: I) -> tuple[R | None, Exception | None]:
        try:
            return chamada(item), None
        except Exception as exc:  # noqa: BLE001 — o chamador decide o que é falha de item
            return None, exc

    if grau <= 1 or len(itens) <= 1:
        return [_capturar(item) for item in itens]
    with ThreadPoolExecutor(max_workers=grau) as pool:
        return list(pool.map(_capturar, itens))
