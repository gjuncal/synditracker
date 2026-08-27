"""Primitivas de gráfico em SVG renderizado no servidor. DASHBOARD.md §5.

Decisão de projeto: SVG do servidor, não lib JS. O gráfico vira artefato de pesquisa —
baixável, direto para o paper — e a distribuição do projeto (pipx/Docker) não tem CDN
disponível. Cores via `var(--accent)` etc.: como o SVG é embutido inline no HTML (não
carregado via `<img src>`), ele herda as custom properties do documento e tema
claro/escuro automaticamente — nenhuma cor hardcoded aqui.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

_ALTURA_BARRA = 28
_GAP_BARRA = 8
_PAD_ESQUERDA = 160
_PAD_DIREITA = 48


@dataclass(frozen=True)
class ItemBarra:
    rotulo: str
    valor: float
    destaque: bool = False


def barra_horizontal(itens: list[ItemBarra], *, largura: int = 640) -> str:
    """Uma barra por item, rótulo à esquerda, valor à direita. `destaque=True` usa
    `--warn` em vez de `--accent` — usado para sinalizar estrato/categoria de atenção
    (ex.: taxa de erro acima do esperado) sem precisar de uma segunda função."""
    if not itens:
        return _svg_vazio(largura)

    altura = len(itens) * (_ALTURA_BARRA + _GAP_BARRA) + _GAP_BARRA
    largura_util = largura - _PAD_ESQUERDA - _PAD_DIREITA
    maximo = max(item.valor for item in itens) or 1.0

    partes = [_abrir_svg(largura, altura)]
    for i, item in enumerate(itens):
        y = _GAP_BARRA + i * (_ALTURA_BARRA + _GAP_BARRA)
        largura_barra = max(2.0, (item.valor / maximo) * largura_util)
        cor = "var(--warn)" if item.destaque else "var(--accent)"
        partes.append(
            f'<text x="{_PAD_ESQUERDA - 10}" y="{y + _ALTURA_BARRA / 2 + 4}" '
            f'text-anchor="end" font-size="12" fill="var(--text)">{escape(item.rotulo)}</text>'
        )
        partes.append(
            f'<rect x="{_PAD_ESQUERDA}" y="{y}" width="{largura_barra:.1f}" '
            f'height="{_ALTURA_BARRA}" rx="3" fill="{cor}" />'
        )
        partes.append(
            f'<text x="{_PAD_ESQUERDA + largura_barra + 8}" y="{y + _ALTURA_BARRA / 2 + 4}" '
            f'font-size="12" fill="var(--text-muted)">{_formatar_valor(item.valor)}</text>'
        )
    partes.append("</svg>")
    return "".join(partes)


@dataclass(frozen=True)
class Segmento:
    rotulo: str
    valor: float


@dataclass(frozen=True)
class ItemEmpilhado:
    rotulo: str
    segmentos: tuple[Segmento, ...]

    @property
    def total(self) -> float:
        return sum(s.valor for s in self.segmentos)


# Ordem semântica, não decorativa: o PRIMEIRO segmento é o mais "firme" (ratificado por
# humano) e os seguintes vão clareando (proposto por máquina). Assim a barra responde à
# pergunta de proveniência sem precisar ler legenda — é a exigência do DASHBOARD.md §2
# ("todo número exibido carrega proveniência") aplicada DENTRO do gráfico, não só num
# rodapé que o olho pula.
_CORES_SEGMENTO = ("var(--accent)", "var(--accent-hi)", "var(--warn)")


def barra_empilhada(itens: list[ItemEmpilhado], *, largura: int = 640) -> str:
    """Uma barra por item, dividida pelos segmentos. A escala é o TOTAL da maior barra,
    então o comprimento continua comparável entre linhas."""
    if not itens:
        return _svg_vazio(largura)

    altura = len(itens) * (_ALTURA_BARRA + _GAP_BARRA) + _GAP_BARRA
    largura_util = largura - _PAD_ESQUERDA - _PAD_DIREITA
    maximo = max(item.total for item in itens) or 1.0

    partes = [_abrir_svg(largura, altura)]
    for i, item in enumerate(itens):
        y = _GAP_BARRA + i * (_ALTURA_BARRA + _GAP_BARRA)
        partes.append(
            f'<text x="{_PAD_ESQUERDA - 10}" y="{y + _ALTURA_BARRA / 2 + 4}" '
            f'text-anchor="end" font-size="12" fill="var(--text)">{escape(item.rotulo)}</text>'
        )
        x = float(_PAD_ESQUERDA)
        for j, segmento in enumerate(item.segmentos):
            if segmento.valor <= 0:
                continue
            w = (segmento.valor / maximo) * largura_util
            cor = _CORES_SEGMENTO[min(j, len(_CORES_SEGMENTO) - 1)]
            partes.append(
                f'<rect x="{x:.1f}" y="{y}" width="{max(2.0, w):.1f}" '
                f'height="{_ALTURA_BARRA}" rx="3" fill="{cor}">'
                f"<title>{escape(item.rotulo)} — {escape(segmento.rotulo)}: "
                f"{_formatar_valor(segmento.valor)}</title></rect>"
            )
            x += w
        partes.append(
            f'<text x="{x + 8:.1f}" y="{y + _ALTURA_BARRA / 2 + 4}" '
            f'font-size="12" fill="var(--text-muted)">{_formatar_valor(item.total)}</text>'
        )
    partes.append("</svg>")
    return "".join(partes)


def legenda_segmentos(rotulos: list[str]) -> str:
    """Legenda das cores de `barra_empilhada`. Separada da função do gráfico porque o
    SVG é baixável como artefato e uma legenda embutida atrapalharia recortá-lo."""
    itens = []
    for i, rotulo in enumerate(rotulos):
        cor = _CORES_SEGMENTO[min(i, len(_CORES_SEGMENTO) - 1)]
        itens.append(
            '<span style="display:inline-flex; align-items:center; gap:6px">'
            f'<span style="width:12px; height:12px; border-radius:3px; background:{cor}"></span>'
            f"<span>{escape(rotulo)}</span></span>"
        )
    return (
        '<div style="display:flex; gap:16px; flex-wrap:wrap; font-size:0.85rem; '
        'color:var(--text-muted)">' + "".join(itens) + "</div>"
    )


def serie_temporal(
    pontos: list[tuple[str, float]], *, largura: int = 640, altura: int = 200
) -> str:
    """Linha simples com preenchimento leve. `pontos` já vêm ordenados por quem chama —
    esta função não ordena (evita reordenar silenciosamente uma série que já tinha
    ordem intencional, ex.: rótulo não-cronológico)."""
    if not pontos:
        return _svg_vazio(largura, altura)

    pad = 24
    largura_util = largura - 2 * pad
    altura_util = altura - 2 * pad
    maximo = max(v for _, v in pontos) or 1.0
    n = len(pontos)
    passo = largura_util / max(1, n - 1)

    coords = [
        (pad + i * passo, pad + altura_util - (v / maximo) * altura_util)
        for i, (_, v) in enumerate(pontos)
    ]

    linha = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    base_y = pad + altura_util
    ultimo_x = pad + (n - 1) * passo
    area = f"{pad},{base_y} {linha} {ultimo_x:.1f},{base_y}"

    partes = [_abrir_svg(largura, altura)]
    partes.append(f'<polygon points="{area}" fill="var(--accent-soft)" />')
    partes.append(
        f'<polyline points="{linha}" fill="none" stroke="var(--accent)" stroke-width="2" />'
    )
    for (x, y), (rotulo, v) in zip(coords, pontos, strict=True):
        partes.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.5" fill="var(--accent)">'
                       f"<title>{escape(rotulo)}: {_formatar_valor(v)}</title></circle>")
    partes.append("</svg>")
    return "".join(partes)


def _abrir_svg(largura: int, altura: int) -> str:
    return (
        f'<svg viewBox="0 0 {largura} {altura}" width="100%" height="{altura}" '
        f'xmlns="http://www.w3.org/2000/svg" role="img">'
    )


def _svg_vazio(largura: int, altura: int = 60) -> str:
    return (
        _abrir_svg(largura, altura)
        + f'<text x="{largura / 2}" y="{altura / 2}" text-anchor="middle" '
        f'font-size="13" fill="var(--text-muted)">sem dados</text></svg>'
    )


def _formatar_valor(v: float) -> str:
    if v == int(v):
        return str(int(v))
    return f"{v:.2f}"
