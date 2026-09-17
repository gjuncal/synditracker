"""Painel de análise (M9.1) — Pulso e Qualidade. DASHBOARD.md.

Diferente da fila de revisão (`fila.py`, `eventos.py`, `campanhas.py`): estas telas são
para ANALISAR o que já foi coletado/ratificado, não para ratificar. Todo agregado exibe
proveniência via `painel/metrics.py::rodape_de_eventos` — é uma trava, não estilo.
"""

from __future__ import annotations

import csv
import io
import json
import sqlite3
from datetime import datetime

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from synditracker.coding import agreement
from synditracker.coding.codebook import Codebook
from synditracker.db import repo
from synditracker.discover import bandit_gate, candidates
from synditracker.review.deps import agora, get_conn, get_templates
from synditracker.review.painel import metrics
from synditracker.review.painel.charts import (
    ItemBarra,
    ItemEmpilhado,
    Segmento,
    barra_empilhada,
    barra_horizontal,
    legenda_segmentos,
    serie_temporal,
)
from synditracker.sample import service as qa_service
from synditracker.sample.qa import (
    RelatorioQA,
    VereditoQA,
    brier_score,
    metricas_classificacao,
    taxa_erro_ponderada,
)
from synditracker.sort.calibration import ece

router = APIRouter(prefix="/painel")


@router.get("/descoberta", response_class=HTMLResponse)
def descoberta(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    varreduras = [
        dict(row)
        for row in conn.execute(
            """SELECT v.id, v.iniciada_em, v.status, v.estado_metricas,
                      COALESCE(f.candidatos_unicos, 0) AS candidatos_unicos,
                      COALESCE(f.aguardando_fetch, 0) AS aguardando_fetch,
                      COALESCE(f.aguardando_classificacao, 0) AS aguardando_classificacao,
                      COALESCE(f.classificados, 0) AS classificados,
                      COALESCE(f.rejeitados_tier0, 0) AS rejeitados_tier0,
                      COALESCE(f.rejeitados_llm, 0) AS rejeitados_llm,
                      COALESCE(f.rejeitados_fetch, 0) AS rejeitados_fetch,
                      COALESCE(f.expirados, 0) AS expirados,
                      COALESCE(f.duplicados, 0) AS duplicados
               FROM varredura v LEFT JOIN v_funil_candidatos_varredura f
                 ON f.varredura_id = v.id
               ORDER BY v.id DESC LIMIT 20"""
        )
    ]
    cobertura = [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM v_cobertura_descoberta
               ORDER BY varredura_id DESC, candidatos DESC LIMIT 100"""
        )
    ]
    orcamentos = [
        dict(row)
        for row in conn.execute(
            """SELECT * FROM orcamento_descoberta
               WHERE varredura_id = (SELECT MAX(id) FROM varredura)
               ORDER BY dimensao"""
        )
    ]
    return get_templates(request).TemplateResponse(
        request,
        "painel/descoberta.html",
        {
            "varreduras": varreduras,
            "cobertura": cobertura,
            "orcamentos": orcamentos,
            "fila_auditoria": candidates.fila_auditoria(conn),
            "estimativa_rejeicoes": candidates.estimar_rejeicoes(conn),
            "gate_bandit": bandit_gate.avaliar(conn),
        },
    )


@router.post("/descoberta/amostrar")
def descoberta_amostrar(conn: sqlite3.Connection = Depends(get_conn)) -> RedirectResponse:
    instante = agora()
    candidates.sortear_auditoria(
        conn,
        por_estrato=5,
        semente=int(datetime.fromisoformat(instante).timestamp()),
        agora=instante,
    )
    return RedirectResponse(url="/painel/descoberta", status_code=303)


@router.post("/descoberta/auditar/{auditoria_id}")
def descoberta_auditar(
    request: Request,
    auditoria_id: int,
    resultado: str = Form(...),
    nota: str = Form(""),
    conn: sqlite3.Connection = Depends(get_conn),
) -> RedirectResponse:
    candidates.julgar_auditoria(
        conn,
        auditoria_id,
        resultado=resultado,
        revisado_em=agora(),
        revisor_id=request.app.state.codificador_id,
        nota=nota.strip() or None,
    )
    return RedirectResponse(url="/painel/descoberta", status_code=303)


def _relatorio_qa(
    conn: sqlite3.Connection, *, rodada_id: int | None = None
) -> RelatorioQA:
    vereditos = [
        VereditoQA(
            evento_id=v.evento_id,
            estrato=v.estrato,
            peso=v.peso,
            correto=v.correto,
            resultado=v.resultado,
            populacao_estrato=v.populacao_estrato,
            tamanho_amostra_estrato=v.tamanho_amostra_estrato,
        )
        for v in repo.amostra_qa_vereditos(conn, rodada_id=rodada_id)
    ]
    return taxa_erro_ponderada(vereditos)


def _cortes_qa(vereditos: list[repo.VereditoQADB]) -> list[dict[str, object]]:
    cortes: list[dict[str, object]] = []
    for nome, atributo in (
        ("Idioma", "idioma"),
        ("Região", "regiao"),
        ("Fonte", "fonte"),
        ("Modelo", "modelo"),
        ("Prompt", "prompt_versao"),
    ):
        valores = sorted({str(getattr(v, atributo) or "desconhecido") for v in vereditos})
        for valor in valores:
            grupo_db = [
                v
                for v in vereditos
                if str(getattr(v, atributo) or "desconhecido") == valor
            ]
            grupo = [
                VereditoQA(
                    evento_id=v.evento_id, estrato=v.estrato, peso=v.peso,
                    correto=v.correto, resultado=v.resultado,
                    populacao_estrato=v.populacao_estrato,
                    tamanho_amostra_estrato=v.tamanho_amostra_estrato,
                )
                for v in grupo_db
            ]
            relatorio = taxa_erro_ponderada(grupo)
            cortes.append(
                {
                    "corte": nome,
                    "chave": atributo,
                    "valor": valor,
                    "n": relatorio.n_respondido,
                    "amostrado": relatorio.n_amostrado,
                    "taxa": relatorio.taxa_erro_geral_ponderada,
                    "ic": relatorio.ic_95_geral,
                }
            )
    return cortes


@router.get("", response_class=HTMLResponse)
def pulso(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> HTMLResponse:
    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)
    semanas = metrics.eventos_por_semana(conn)
    dominios = metrics.top_dominios(conn)
    ultima = metrics.ultima_varredura(conn)
    saldo_idioma = metrics.saldo_cobertura_idioma(conn)

    repertorios = metrics.repertorio_por_origem(conn)
    transnacional = metrics.saldo_transnacional(conn)
    rota = metrics.rota_de_entrada(conn)

    grafico_serie = serie_temporal([(p.semana, p.n) for p in semanas])
    grafico_dominios = barra_horizontal(
        [ItemBarra(rotulo=d.dominio, valor=d.documentos) for d in dominios]
    )
    grafico_idiomas = barra_horizontal(
        [ItemBarra(rotulo=s.idioma, valor=s.docs) for s in saldo_idioma[:10]]
    )
    # Empilhada e não simples: a barra tem que responder "quantos disso um humano
    # ratificou?" sem o leitor precisar procurar o rodapé (DASHBOARD.md §2).
    rotulos = _rotulos_de_repertorio(request)
    grafico_repertorio = barra_empilhada(
        [
            ItemEmpilhado(
                rotulo=rotulos.get(r.repertorio, r.repertorio),
                segmentos=(
                    Segmento("categoria humana", r.humano),
                    Segmento("categoria de máquina", r.maquina),
                    Segmento("origem legada/desconhecida", r.legado),
                ),
            )
            for r in repertorios
        ]
    )

    return get_templates(request).TemplateResponse(
        request,
        "painel/pulso.html",
        {
            "rodape": rodape,
            "ultima_varredura": ultima,
            "grafico_serie": grafico_serie,
            "grafico_dominios": grafico_dominios,
            "grafico_idiomas": grafico_idiomas,
            "grafico_repertorio": grafico_repertorio,
            "legenda_repertorio": legenda_segmentos(
                ["ratificado por humano", "proposto por máquina"]
            ),
            "repertorios": repertorios,
            "transnacional": transnacional,
            "rota_entrada": rota,
            "funil": repo.funil_geral(conn),
        },
    )


def _rotulos_de_repertorio(request: Request) -> dict[str, str]:
    """`id -> rotulo_pt` do codebook. O gráfico é para o pesquisador ler, não para ele
    traduzir `coalizao_com_ong` de cabeça.

    Sem `getattr` defensivo de propósito: a primeira versão disto encadeava
    `getattr(codebook, "camada_a").categorias` — caminho que não existe (`camada_a` é
    `list[ItemCamadaA]` direto em `Codebook`) — e o fallback devolvia id cru em toda
    linha, para sempre, sem erro nenhum. Acessar o atributo de verdade faz um caminho
    errado quebrar na hora."""
    codebook: Codebook = request.app.state.codebook
    return {item.id: item.rotulo_pt for item in codebook.camada_a}


@router.get("/qualidade", response_class=HTMLResponse)
def qualidade(
    request: Request,
    corte: str | None = None,
    valor: str | None = None,
    tipo_feedback: str | None = None,
    rodada: int | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> HTMLResponse:
    codebook = request.app.state.codebook
    variante = codebook.confiabilidade.metrica_alpha.get("variante", "soft_match")

    # Mesmas chamadas de coding/agreement.py que concordancia.html usa — reproduzir o
    # mesmo número em duas telas é o teste de aceite do M9.1 que prova que a view/
    # agregação não introduziu uma segunda definição da métrica.
    resultado_a = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="A", unidade="evento"), camada="A"
    )
    resultado_b = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="B", unidade="evento"), camada="B", variante=variante
    )
    resultado_c = agreement.alpha(
        repo.matriz_codificacoes(conn, camada="C", unidade="campanha"),
        camada="C",
        variante=variante,
    )

    vereditos = repo.amostra_qa_vereditos(conn, rodada_id=rodada)
    relatorio_qa = _relatorio_qa(conn, rodada_id=rodada)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)

    grafico_estratos = barra_horizontal(
        [
            ItemBarra(
                rotulo=e.estrato,
                valor=round((e.taxa_erro or 0.0) * 100, 1),
                destaque=(e.taxa_erro or 0.0) > 0.1,
            )
            for e in relatorio_qa.por_estrato
            if e.taxa_erro is not None
        ]
    )

    pares_classificacao = [
        (v.valor_novo, v.proposta_valor)
        for v in vereditos
        if v.resultado in {"correto", "incorreto", "parcial"}
        and v.valor_novo is not None
        and v.proposta_valor is not None
    ]
    classificacao = metricas_classificacao(
        [(esperado, previsto) for esperado, previsto in pares_classificacao]
    )
    confiancas: list[float] = []
    acertos: list[bool] = []
    for veredito in vereditos:
        confianca = veredito.proposta_confianca
        correto = veredito.correto
        if confianca is not None and correto is not None:
            confiancas.append(confianca)
            acertos.append(correto)
    ece_bruta = ece(confiancas, [float(acerto) for acerto in acertos]) if confiancas else None
    cortes = _cortes_qa(vereditos)
    def corresponde_ao_corte(veredito: repo.VereditoQADB) -> bool:
        if corte is None:
            return veredito.resultado in {"incorreto", "parcial"}
        if corte == "matriz":
            return f"{veredito.valor_novo}|{veredito.proposta_valor}" == valor
        if corte not in {"estrato", "idioma", "regiao", "fonte", "modelo", "prompt_versao"}:
            return False
        return str(getattr(veredito, corte) or "desconhecido") == valor

    exemplos = [
        v
        for v in vereditos
        if v.resultado in {"correto", "incorreto", "parcial"}
        and corresponde_ao_corte(v)
    ]
    chamadas_conhecidas = [v for v in vereditos if v.json_valido is not None]
    json_validos = sum(v.json_valido is True for v in chamadas_conhecidas)
    calibracoes = repo.listar_calibracoes_versionadas(conn)

    return get_templates(request).TemplateResponse(
        request,
        "painel/qualidade.html",
        {
            "resultado_a": resultado_a,
            "resultado_b": resultado_b,
            "resultado_c": resultado_c,
            "variante": variante,
            "rodape": rodape,
            "relatorio_qa": relatorio_qa,
            "grafico_estratos": grafico_estratos,
            "cortes_qa": cortes,
            "classificacao": classificacao,
            "brier_bruto": brier_score(confiancas, acertos),
            "ece_bruta": ece_bruta,
            "json_validos": json_validos,
            "json_total": len(chamadas_conhecidas),
            "saude_fila": repo.saude_fila_qa(conn, agora=agora()),
            "fila_qa": repo.fila_qa(conn, limit=10),
            "feedback_taxonomia": repo.contagem_taxonomia_feedback(conn),
            "exemplos_feedback": repo.exemplos_feedback(conn, tipo_erro=tipo_feedback),
            "exemplos_erro": exemplos[:25],
            "filtro_corte": corte,
            "filtro_valor": valor,
            "filtro_feedback": tipo_feedback,
            "calibracoes": calibracoes,
            "rodadas_qa": repo.listar_rodadas_qa(conn),
            "rodada_selecionada": rodada,
        },
    )


@router.post("/qualidade/amostrar")
def qualidade_amostrar(
    request: Request,
    tipo: str = Form(...),
    semente: int | None = Form(None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> RedirectResponse:
    if tipo not in {"probabilistica", "dirigida"}:
        return RedirectResponse(url="/painel/qualidade?erro=tipo", status_code=303)
    instante = agora()
    semente_final = (
        semente
        if semente is not None
        else int(datetime.fromisoformat(instante).timestamp())
    )
    conn.execute("BEGIN IMMEDIATE")
    try:
        rodada_id, populacao_n, selecionados = qa_service.criar_rodada(
            conn, tipo=tipo, semente=semente_final, criada_em=instante,
            criada_por=request.app.state.codificador_id,
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    parametro_rodada = (
        f"rodada={rodada_id}" if tipo == "probabilistica" else f"rodada_criada={rodada_id}"
    )
    return RedirectResponse(
        url=(
            f"/painel/qualidade?{parametro_rodada}&populacao={populacao_n}"
            f"&selecionados={selecionados}"
        ),
        status_code=303,
    )


@router.get("/export/eventos.csv")
def exportar_eventos_csv(conn: sqlite3.Connection = Depends(get_conn)) -> StreamingResponse:
    """CSV com o desenho amostral no cabeçalho — mesmo requisito do export do M8
    (DASHBOARD.md §5): quem consome o dado sabe que fração é ratificada vs. proposta."""
    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)

    buffer = io.StringIO()
    buffer.write(
        f"# proveniencia: {rodape.origem_humana} humana, "
        f"{rodape.origem_maquina} maquina, {rodape.origem_legada} "
        f"legado/desconhecido — total {rodape.total}\n"
    )
    buffer.write(
        f"# status_verificacao: {rodape.status_propostos} propostos, "
        f"{rodape.status_ratificados} ratificados, "
        f"{rodape.status_rejeitados} rejeitados\n"
    )
    buffer.write(
        f"# rota_revisao: {rodape.rota_novidade} novidade, "
        f"{rodape.rota_incerto} incerto\n"
    )
    buffer.write(
        f"# taxa_erro_medida: "
        f"{rodape.taxa_erro_medida if rodape.taxa_erro_medida is not None else 'sem amostra'}\n"
    )
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "repertorio", "status", "rota", "alvo_tipo", "paises", "n_documentos"]
    )
    for row in conn.execute("SELECT * FROM v_evento_analitico ORDER BY id"):
        writer.writerow(
            [
                row["id"], row["repertorio_efetivo"], row["status_verificacao"], row["rota"],
                row["alvo_tipo"], row["paises"], row["n_documentos"],
            ]
        )
    buffer.seek(0)
    return StreamingResponse(
        iter([buffer.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=eventos.csv"},
    )


@router.get("/export/eventos.json")
def exportar_eventos_json(conn: sqlite3.Connection = Depends(get_conn)) -> StreamingResponse:
    relatorio_qa = _relatorio_qa(conn)
    rodape = metrics.rodape_de_eventos(conn, relatorio_qa=relatorio_qa)

    eventos = [dict(row) for row in conn.execute("SELECT * FROM v_evento_analitico ORDER BY id")]
    payload = {
        "metadados": {
            "proveniencia": {
                "total": rodape.total,
                "humana": rodape.origem_humana,
                "maquina": rodape.origem_maquina,
                "legado": rodape.origem_legada,
            },
            "status_verificacao": {
                "propostos": rodape.status_propostos,
                "ratificados": rodape.status_ratificados,
                "rejeitados": rodape.status_rejeitados,
            },
            "rota_revisao": {
                "novidade": rodape.rota_novidade,
                "incerto": rodape.rota_incerto,
            },
            "taxa_erro_medida": rodape.taxa_erro_medida,
            "n_amostra_qa": rodape.n_amostra_qa,
        },
        "eventos": eventos,
    }
    return StreamingResponse(
        iter([json.dumps(payload, ensure_ascii=False, indent=2, default=str)]),
        media_type="application/json",
        headers={"Content-Disposition": "attachment; filename=eventos.json"},
    )
