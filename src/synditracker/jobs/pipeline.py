"""Orquestra a cadeia de rotina — o que o botão "Buscar novidades" da tela Início
dispara. Chama jobs/stages.py na mesma ordem que o README sempre exigiu rodar na mão
(`ingest --tier 1/2/3` → `process --stage tier0/tier1/tier2/campaign/pra_b/pra_c`);
a única coisa nova é que a ordem agora é imposta pelo código, não pela memória de
quem digita os comandos.

Por que a varredura de descoberta (`sweep`) NÃO está aqui: o Tier 0 chamado abaixo usa
`gazetteer.yaml`, que é a peneira restrita à vertical Amazon. Se `sweep` (que grava
documentos com `varredura_id`, vindos do Tier 0-D bem mais largo) rodasse dentro desta
mesma cadeia, esses documentos cairiam nesta mesma fila de tier0 e seriam descartados
quase todos — sem nenhum erro visível, só "0 eventos novos". Ligar as duas coisas
depende de `process --stage sort` existir (Sorter, M2.7, já implementado mas ainda sem
estágio que o chame — ver README "Limitações conhecidas"); até lá, a varredura é ação
separada e rotulada como experimental (review/routes/inicio.py).
"""

from __future__ import annotations

import threading
from datetime import UTC, datetime

from synditracker.db import repo
from synditracker.db.connection import connect
from synditracker.jobs import stages
from synditracker.jobs.runner import EtapaState, JobState
from synditracker.review import uiconfig
from synditracker.settings import Settings

_ETAPAS: tuple[tuple[str, str], ...] = (
    ("coletar", "Baixando notícias das fontes cadastradas"),
    ("peneirar", "Descartando o que não é do tema"),
    ("triar", "Lendo cada notícia restante"),
    ("extrair", "Extraindo eventos"),
    ("agrupar", "Agrupando em campanhas"),
    ("codificar", "Classificando recursos de poder"),
)


def _agora() -> str:
    return datetime.now(UTC).isoformat()


def etapas_iniciais() -> list[EtapaState]:
    return [EtapaState(chave=chave, rotulo=rotulo) for chave, rotulo in _ETAPAS]


def _etapa(estado: JobState, chave: str) -> EtapaState:
    return next(e for e in estado.etapas if e.chave == chave)


def _progress_de(estado: JobState, chave: str) -> stages.ProgressCB:
    etapa = _etapa(estado, chave)

    def _cb(atual: int, total: int, detalhe: str) -> None:
        etapa.atual = atual
        etapa.total = total
        etapa.detalhe = detalhe

    return _cb


def _parar(estado: JobState, chave: str, parada: stages.Parada) -> None:
    """`parada` vem de um ResultadoXxx.parada — 'cancelado' ou 'orcamento'. Marca a
    etapa corrente como interrompida (não como erro: nada quebrou) e encerra o job."""
    etapa = _etapa(estado, chave)
    etapa.status = "erro" if parada is None else "pendente"
    estado.status = "cancelado" if parada == "cancelado" else "erro"
    if parada == "orcamento":
        estado.erro = "O limite de gasto do mês foi alcançado. O trabalho parou com segurança."
        estado.erro_codigo = "orcamento"


def rodar_cadeia_rotina(
    estado: JobState,
    cancelar: threading.Event,
    settings: Settings,
    *,
    respeitar_cadencia: bool = False,
) -> None:
    """`respeitar_cadencia=True` só coleta de fonte cuja `cadencia_h` já venceu. É o
    que o agendador (jobs/agendador.py) passa: sem isso, um ciclo automático de hora
    em hora bateria de hora em hora num feed declarado como diário. O clique humano em
    "Buscar novidades" continua com False — quem clicou quer agora."""
    config_ui = uiconfig.carregar(settings.ui_config_path)
    teto = config_ui.orcamento_mensal_usd
    vencidas_em = _agora() if respeitar_cadencia else None

    # 1. Coletar — ingest Tier 1/2/3, pulando tiers sem nenhuma fonte ativa.
    etapa = _etapa(estado, "coletar")
    etapa.status = "rodando"
    novos_total = 0
    for tier in (1, 2, 3):
        if cancelar.is_set():
            _parar(estado, "coletar", "cancelado")
            return
        conn = connect(settings.resolved_db_path)
        try:
            if not repo.fontes_ativas_por_tier(conn, tier=tier, vencidas_em=vencidas_em):
                continue
            r = stages.rodar_ingest(
                conn, settings, tier=tier, respeitar_cadencia=respeitar_cadencia,
                progress=_progress_de(estado, "coletar"), cancel=cancelar,
            )
        except stages.EstagioError as exc:
            etapa.status = "erro"
            estado.status = "erro"
            estado.erro = str(exc)
            estado.erro_codigo = exc.codigo
            return
        finally:
            conn.close()
        estado.avisos.extend(r.avisos)
        novos_total += sum(f.novos for f in r.fontes)
        if r.parada:
            _parar(estado, "coletar", r.parada)
            return
    etapa.detalhe = f"{novos_total} documento(s) novo(s)"
    etapa.status = "concluida"

    # 2. Peneirar — Tier 0 (gazetteer, grátis, sem LLM).
    etapa = _etapa(estado, "peneirar")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        r_t0 = stages.rodar_tier0(
            conn, settings, progress=_progress_de(estado, "peneirar"), cancel=cancelar
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        conn.close()
        return
    conn.close()
    if r_t0.parada:
        _parar(estado, "peneirar", r_t0.parada)
        return
    etapa.detalhe = f"{r_t0.total - r_t0.passaram} descartada(s)"
    etapa.status = "concluida"

    # 3. Triar — Tier 1 (LLM barato, é/não é ação sindical).
    etapa = _etapa(estado, "triar")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        r_t1 = stages.rodar_tier1(
            conn, settings, orcamento_mensal_usd=teto,
            progress=_progress_de(estado, "triar"), cancel=cancelar,
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        conn.close()
        return
    conn.close()
    estado.custo_usd += r_t1.custo_usd
    if r_t1.parada:
        _parar(estado, "triar", r_t1.parada)
        return
    etapa.detalhe = f"{r_t1.sucesso} lida(s)" + (f", {r_t1.falha} falharam" if r_t1.falha else "")
    etapa.status = "concluida"

    # 4. Extrair — Tier 2 (LLM, evento estruturado + resolução de entidade).
    etapa = _etapa(estado, "extrair")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        r_t2 = stages.rodar_tier2(
            conn, settings, orcamento_mensal_usd=teto,
            progress=_progress_de(estado, "extrair"), cancel=cancelar,
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        conn.close()
        return
    conn.close()
    estado.custo_usd += r_t2.custo_usd
    if r_t2.parada:
        _parar(estado, "extrair", r_t2.parada)
        return
    etapa.detalhe = f"{r_t2.novos} evento(s) novo(s)" + (
        f", {r_t2.falha} falharam" if r_t2.falha else ""
    )
    etapa.status = "concluida"

    # 5. Agrupar — vínculo de campanha (rápido, em memória, sem LLM).
    etapa = _etapa(estado, "agrupar")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    r_camp = stages.rodar_campaign(
        conn, settings, progress=_progress_de(estado, "agrupar"), cancel=cancelar
    )
    conn.close()
    etapa.detalhe = f"{r_camp.campanhas_propostas} campanha(s) proposta(s)"
    etapa.status = "concluida"

    # 6. Codificar — Camadas B e C do PRA (LLM, sempre propõe, nunca ratifica).
    etapa = _etapa(estado, "codificar")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        r_b = stages.rodar_pra_b(
            conn, settings, orcamento_mensal_usd=teto,
            progress=_progress_de(estado, "codificar"), cancel=cancelar,
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        conn.close()
        return
    estado.custo_usd += r_b.custo_usd
    if r_b.parada:
        conn.close()
        _parar(estado, "codificar", r_b.parada)
        return

    try:
        r_c = stages.rodar_pra_c(
            conn, settings, orcamento_mensal_usd=teto,
            progress=_progress_de(estado, "codificar"), cancel=cancelar,
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        conn.close()
        return
    conn.close()
    estado.custo_usd += r_c.custo_usd
    if r_c.parada:
        _parar(estado, "codificar", r_c.parada)
        return

    falhas_pra = r_b.falha + r_c.falha
    etapa.detalhe = (
        f"{r_b.recursos_propostos} recurso(s) + {r_c.capacidades_presentes} capacidade(s)"
    ) + (f", {falhas_pra} falharam" if falhas_pra else "")
    etapa.status = "concluida"
    estado.status = "concluido"
