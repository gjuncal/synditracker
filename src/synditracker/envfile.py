"""Leitura/escrita pontual de `.env` — usado pelo assistente de primeira execução
(review/routes/comecar.py) e por Configuração para gravar/atualizar a chave de API sem
apagar o resto do arquivo (comentários, outras variáveis já definidas).
"""

from __future__ import annotations

from pathlib import Path


def definir_variavel(path: Path, chave: str, valor: str) -> None:
    """Substitui `chave=...` se já existir uma linha para ela (mesmo comentada com
    `#chave=`), senão acrescenta ao final. Preserva todas as outras linhas como estão."""
    linhas = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    nova_linha = f"{chave}={valor}"
    substituida = False
    for i, linha in enumerate(linhas):
        despida = linha.lstrip("#").strip()
        if despida.startswith(f"{chave}="):
            linhas[i] = nova_linha
            substituida = True
            break
    if not substituida:
        linhas.append(nova_linha)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(linhas) + "\n", encoding="utf-8")


def valor_mascarado(valor: str | None) -> str | None:
    """`sk-abc...9f3a` — só os 4 últimos caracteres, para exibir sem reexpor a chave."""
    if not valor:
        return None
    if len(valor) <= 8:
        return "•" * len(valor)
    return "•" * 10 + valor[-4:]
