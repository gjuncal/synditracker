# SyndiTracker

Rastreador de ação sindical transnacional, coletado por scraping e codificado pelo
**Power Resources Approach** (PRA / toolkit da FES).

## Como funciona

### Pipeline geral

Documento entra por qualquer via de coleta, atravessa a cascata de custo crescente
(filtro grátis → LLM barato → LLM caro só nos candidatos), vira evento e campanha
propostos, e só o humano ratifica — nunca o pipeline.

```mermaid
flowchart TD
    COLETA["Coleta<br/>(ver diagrama abaixo)"] --> DOC[("documento")]
    DOC --> T0["Filtro Tier 0<br/>gazetteer + regex, custo zero<br/>~85% descartado"]
    T0 -->|passou| L1["Triagem — LLM Tier 1<br/>é ação sindical?"]
    T0 -->|reprovado| DESC(("descartado"))
    L1 -->|relevante| L2["Extração — LLM Tier 2<br/>evento estruturado + spans de evidência"]
    L1 -->|não relevante| DESC
    L2 --> RES["Resolução de entidades<br/>+ clusterização de evento (embeddings)"]
    RES --> EVT[("evento")]
    EVT --> CAMP["Vínculo de campanha<br/>≥2 países, mesmo alvo, dentro da janela"]
    CAMP --> CAMPT[("campanha")]
    EVT --> PB["Camada B — LLM propõe<br/>recurso de poder (estrutural/associativo/<br/>institucional/societal × mobiliza/constrói/converte)"]
    CAMPT --> PC["Camada C — LLM propõe<br/>capacidades (articulação, intermediação...)"]
    PB & PC --> REV["Fila de revisão humana<br/>ratifica, rejeita ou corrige — nunca o pipeline"]
    REV --> PAINEL["Painel de análise<br/>proveniência humano/máquina + erro medido em todo agregado"]
```

Todas as chamadas de LLM (Tiers 1, 2, B, C) rodam em `deepseek-v4-flash` — nenhum
provider Anthropic é usado neste projeto (custo em execução considerado alto demais
para o volume do pipeline).

### Coleta e descoberta

Duas vias bem diferentes populam `documento`: coleta de **rotina** (fontes que você já
cadastrou em `sources.yaml`) e a **varredura de descoberta** (`synditracker sweep`, que
procura em fontes que o sistema ainda não conhecia).

```mermaid
flowchart TD
    subgraph ROTINA["Coleta de rotina — sources.yaml"]
        R1["Tier 1: feedparser lê RSS"]
        R2["Tier 2: extrai links da listagem<br/>(profundidade 1, filtro_url obrigatório)"]
        R3["Tier 3: adaptador por site<br/>ex.: IndustriALL via /wp-json/wp/v2/article"]
    end
    FETCH["Fetcher<br/>robots.txt + rate limit + retry"]
    R1 & R2 & R3 --> FETCH

    subgraph VARREDURA["Varredura de descoberta — synditracker sweep"]
        FRONT[("Fronteira<br/>alvo_fronteira, menos observado primeiro")]
        MODA["Vertical<br/>domínio que já rende"]
        MODB["Lateral<br/>1 salto em link de saída"]
        MODC["Consulta<br/>GDELT DOC 2.0, sem chave"]
        FRONT --> MODA & MODB & MODC
    end
    MODA & MODB & MODC -.reusa.-> FETCH

    FETCH --> ESCADA["Escada de extração<br/>JSON-LD → OpenGraph/meta → trafilatura"]
    ESCADA --> ORIGEM{"de onde veio?"}
    ORIGEM -->|rotina| DOC1[("documento")]
    ORIGEM -->|varredura| T0D["Tier 0-D<br/>gazetteer largo: ator sindical OU<br/>termo genérico ('union'/'trabalhadores') E verbo"]
    T0D -->|reprova| DROP(("descartado — NÃO gravado,<br/>custo zero é o ponto do filtro"))
    T0D -->|passa| DOC2[("documento<br/>com varredura_id + fonte virtual 'descoberta:*'")]

    DOC2 -.-> FUTURO["ainda sem process --stage dedicado —<br/>ver 'Limitações conhecidas'"]
```

Duas defesas medidas ao vivo, não hipotéticas: GDELT rate-limita sem documentar (HTTP
429 recebido em produção nesta sessão) — o sistema aplica backoff de 15 min e nunca
insiste; consultas de empresa usam `repeat2:`/`near20:` com termo sindical, nunca o
nome nu (uma consulta ingênua por "Amazon" devolveu matéria sobre o estado do Amazonas).

## Estado atual

**M1–M7, M2.5–M2.7 e M9.1 implementados** (fundação, ingestão Tier 1/2/3, filtro Tier 0
+ Tier 0-D, cascata de LLM (triagem, extração, Camadas B/C), resolução de entidades +
clusterização, vínculo de campanha com alvo polimórfico (empresa/setor/estado),
varredura de descoberta global, UI de revisão + confiabilidade, painel de análise).
**344 testes, `ruff`/`mypy --strict` limpos.** Deliberadamente ainda fora do escopo:
M2.8 (memória de recorrência — bandit, reputação de fonte — gateada até existirem ~4
execuções reais de `sweep`), M8 (export/empacotamento) e M9.2/M9.3 (telas PRA e
cobertura setorial do painel).

Validado ao vivo nesta sessão, não só em teste mockado: adaptador IndustriALL contra o
endpoint JSON real (`/wp-json/wp/v2/article`, achado por enumeração de rotas — o
endpoint óbvio `/wp-json/wp/v2/posts` existe mas devolve lista vazia); `sweep` contra o
GDELT real, incluindo o 429 e o backoff correspondente; e a tela de Qualidade do painel
reproduzindo exatamente o mesmo α de Krippendorff que `/concordancia` já mostrava.

**Limitações conhecidas (não são bugs, são o estado real do projeto):**
- O **Sorter** (`sort/`) — classificação de documentos da varredura pela taxonomia
  global do codebook — está implementado e testado (schema dinâmico, calibração,
  detecção de novidade), mas **nenhum `process --stage` o chama ainda** contra
  documentos reais. `sweep` popula `documento` já filtrado pelo Tier 0-D; ligar isso à
  classificação de verdade é o próximo passo, não um bug do que existe hoje.
- `process --stage tier0` (o filtro Amazon-only de sempre) não distingue a origem do
  documento — teoricamente reprocessaria também documentos vindos do `sweep`, já que
  `documentos_pendentes_tier0()` não filtra por `varredura_id`. Não é um problema até o
  Sorter existir como estágio, mas é uma interação não desenhada, registrada aqui para
  não ser descoberta por acidente depois.
- Falta um **gold standard global** (fora do escopo Amazon) para recalibrar o limiar de
  `resolve/entities.py` e validar o Sorter de verdade — maior prioridade antes de rodar
  `sweep` em produção de forma extensiva.
- `sources.yaml` tem 5 fontes cadastradas — abaixo da meta de ~15 do M2; a varredura de
  descoberta existe justamente para não depender só desse registro curado.

Achados anteriores (M2/M3/M5/M6), ainda válidos e não superados por este trabalho:
- LabourStart agrega links para sites de terceiros, e uma fração deles bloqueia coleta via
  `robots.txt` — o `documento` fica sem `texto` nesses casos, mas com `titulo` (o headline
  sobrevive). Ver notas em `config/sindical/sources.yaml`.
- Resolução de entidade por similaridade trigram tem limite estrutural: sigla como "AWS"
  não compartilha trigrama com "Amazon Web Services". Mitigação: `seed_from_gazetteer()`
  carrega aliases curados antes do fuzzy match entrar em jogo. Com escopo global, o
  limiar (calibrado só contra o gazetteer Amazon) ganhou blocagem por nível de ator —
  ver `resolve/entities.py`.
- Agrupamento de campanha por (alvo, janela) é mais grosso que "pertence à mesma
  campanha" de fato — um evento tematicamente não relacionado mas dentro da janela pode
  suprimir a detecção de corpo coordenador. Ver `campaign/link.py`.

A **Fase 0** (codebook PRA definitivo + 30 eventos codificados à mão) está quase
fechada — `codebook.yaml` v0.1.0 e `gold/eventos/*.json` (30 eventos) existem, mas
foram levantados por IA via busca web, ainda sem revisão humana linha a linha. Ver
`gold/README.md`.

## Instalação (desenvolvimento)

Requer Python ≥ 3.12.

```bash
python -m venv .venv
.venv/Scripts/activate   # Windows; em POSIX: source .venv/bin/activate
pip install -e ".[dev]"
```

## Uso

```bash
cp .env.example .env      # preencha SYNDITRACKER_DEEPSEEK_API_KEY (única chave usada no projeto)
synditracker init         # cria o banco, aplica migrações, carrega fontes + gazetteer
synditracker doctor       # diagnóstico: banco, config, chaves de API

# coleta de rotina
synditracker ingest --tier 1        # RSS
synditracker ingest --tier 2        # sitemap/listagem HTML
synditracker ingest --tier 3        # adaptador por site (ex.: --fonte industriall)
synditracker reextract              # reprocessa HTML bruto arquivado, sem rede

# varredura de descoberta global
synditracker sweep --dry-run        # só mostra o que seria buscado
synditracker sweep                  # varredura real (GDELT + domínios conhecidos)

# cascata de processamento
synditracker process --stage tier0     # filtro gazetteer
synditracker process --stage tier1     # triagem por LLM
synditracker process --stage tier2     # extração + resolução de entidade + evento proposto
synditracker process --stage campaign  # agrupa eventos em campanha proposta (≥2 países)
synditracker process --stage pra_b     # Camada B (recurso de poder) proposta por LLM
synditracker process --stage pra_c     # Camada C (capacidades) proposta por LLM

synditracker review       # UI de revisão local — humano ratifica tudo que o LLM propôs
```

`export` ainda existe na CLI como stub — empacotamento/exportação de dados (M8) não
está implementado ainda.

## Desenvolvimento

```bash
ruff check .
mypy src
pytest
```

## Estrutura de configuração

Um tema de pesquisa = um diretório em `config/`. Trocar de tema não exige alterar código:

```
config/sindical/
├─ sources.yaml              # registro de fontes — só entra fonte verificada manualmente
├─ codebook.yaml              # taxonomia PRA em 3 camadas (A/B/C)
├─ tiers.yaml                 # roteamento de LLM por tier
├─ gazetteer.yaml              # filtro Tier 0 — vertical de foco (Amazon)
├─ gazetteer_descoberta.yaml   # filtro Tier 0-D — descoberta global, sem exigir empresa
├─ consultas.yaml              # templates de consulta da varredura (modalidade Consulta)
└─ prompts/                    # templates Jinja, um por tier/tarefa
```
