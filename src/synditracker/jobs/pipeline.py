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

# Duas etapas só, contra as seis da rotina: a varredura não tem "peneirar" separado
# (o Tier 0-D roda dentro do sweep, antes de persistir) nem agrupamento/codificação
# (documento de varredura vira evento próprio; campanha e Camadas B/C continuam sendo
# a cadeia de rotina, sobre eventos já ratificados).
_ETAPAS_DESCOBERTA: tuple[tuple[str, str], ...] = (
    ("varrer", "Procurando fontes que ainda não conhecemos"),
    ("classificar", "Lendo o que foi encontrado"),
    ("finalizar", "Conferindo e fechando as métricas"),
)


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


def etapas_descoberta() -> list[EtapaState]:
    return [EtapaState(chave=c, rotulo=r) for c, r in _ETAPAS_DESCOBERTA]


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


def _finalizar_varredura(
    estado: JobState, settings: Settings, varredura_id: int
) -> bool:
    etapa = _etapa(estado, "finalizar")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        metricas = stages.rodar_finalizador_varredura(
            conn,
            varredura_id,
            progress=_progress_de(estado, "finalizar"),
        )
    except Exception as exc:  # noqa: BLE001 — falha operacional vira estado visível do job
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = f"Não foi possível finalizar a varredura: {exc}"
        estado.erro_codigo = "finalizador"
        return False
    finally:
        conn.close()
    etapa.detalhe = (
        f"{metricas.documentos} documento(s), {metricas.eventos} evento(s), "
        f"{metricas.chamadas_llm} chamada(s)"
    )
    etapa.status = "concluida"
    if metricas.estado == "parcial":
        estado.avisos.append(
            "A telemetria ficou parcial porque ainda há documentos para classificar; "
            "uma nova tentativa continuará apenas o que falta."
        )
    return True



def rodar_cadeia_descoberta(
    estado: JobState, cancelar: threading.Event, settings: Settings
) -> None:
    """A cadeia da varredura: `sweep` → Sorter → finalizador. É o botão "Descobrir
    fontes novas" da tela Início.

    **Não é a cadeia de rotina com outro nome, e misturar as duas seria um defeito
    silencioso:** o Tier 0 da rotina usa `gazetteer.yaml`, a peneira restrita à vertical
    Amazon, e documento de varredura reprovaria nela quase sempre — sem erro visível, só
    "0 eventos novos". Por isso as duas filas particionam por `varredura_id`
    (`repo.documentos_pendentes_tier0` vs `documentos_pendentes_sort`) e por isso o
    botão é separado.

    O orçamento de fetches vem da tela, não do código: varredura toca sites de
    terceiros, e quem clica precisa poder ver e mudar quanto vai bater na porta deles.
    """
    config_ui = uiconfig.carregar(settings.ui_config_path)
    teto = config_ui.orcamento_mensal_usd

    # 1. Varrer — busca + fetch + Tier 0-D. Não chama LLM, então não consome o teto
    #    mensal de gasto; o orçamento aqui é de REQUISIÇÃO, não de dinheiro.
    etapa = _etapa(estado, "varrer")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        r_sweep = stages.rodar_sweep(
            conn, settings,
            orcamento_fetches=config_ui.orcamento_fetches_varredura,
            k_alvos=config_ui.k_alvos_varredura,
            progress=_progress_de(estado, "varrer"), cancel=cancelar,
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        return
    finally:
        conn.close()

    provedores = ", ".join(f"{n}={v}" for n, v in sorted(r_sweep.sucessos_por_provedor.items()))
    etapa.detalhe = f"{r_sweep.novos} documento(s) novo(s) de {r_sweep.candidatos} candidato(s)"
    etapa.status = "concluida"
    if provedores:
        estado.avisos.append(f"Provedores de busca que responderam: {provedores}.")
    if r_sweep.provedores_suspensos:
        # Uma varredura inteira rodando no provedor de reserva parece normal na contagem
        # de documentos — dizer isso em voz alta é o requisito da §4d.
        estado.avisos.append(
            "Fora do ar por limite de requisições nesta execução: "
            f"{', '.join(r_sweep.provedores_suspensos)}."
        )
    if r_sweep.cancelada:
        estado.status = "cancelado"
        return

    # 2. Classificar — Sorter, taxonomia global do codebook. Aqui sim chama LLM.
    etapa = _etapa(estado, "classificar")
    etapa.status = "rodando"
    conn = connect(settings.resolved_db_path)
    try:
        r_sort = stages.rodar_sort(
            conn, settings, orcamento_mensal_usd=teto,
            varredura_id=r_sweep.varredura_id,
            progress=_progress_de(estado, "classificar"), cancel=cancelar,
        )
    except stages.EstagioError as exc:
        etapa.status = "erro"
        estado.status = "erro"
        estado.erro = str(exc)
        estado.erro_codigo = exc.codigo
        _finalizar_varredura(estado, settings, r_sweep.varredura_id)
        return
    finally:
        conn.close()

    estado.custo_usd += r_sort.custo_usd
    if r_sort.parada:
        _finalizar_varredura(estado, settings, r_sweep.varredura_id)
        _parar(estado, "classificar", r_sort.parada)
        return
    etapa.detalhe = (
        f"{r_sort.acao_sindical} ação(ões) sindical(is), {r_sort.descartados} descartada(s)"
    )
    etapa.status = "concluida"

    if not _finalizar_varredura(estado, settings, r_sweep.varredura_id):
        return

    # Canário da decisão travada nº 9 — sem ele o seletor apodrece em silêncio. Vai para
    # `avisos` porque é para o usuário ver ANTES de rodar de novo, não depois.
    taxa = r_sort.taxa_outro
    if r_sort.canario_disparou and taxa is not None:
        estado.avisos.append(
            f"Atenção: {taxa:.0%} do que foi encontrado não coube em nenhuma categoria "
            "conhecida (o normal é abaixo de "
            f"{stages.LIMIAR_CANARIO_OUTRO:.0%}). Vale olhar esses casos antes de "
            "buscar mais — pode ser vocabulário novo que o codebook ainda não tem."
        )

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
