# Gold standard — Fase 0 (M0)

30 eventos reais, codificados à mão contra `config/sindical/codebook.yaml` v0.1.0.
IMPLEMENTATION_PLAN.md §7 M0. Todos os 30 são da âncora Amazon (CLAUDE.md, decisão
travada #7 — "Fase 1 é vertical e estreita: só Amazon"); pelo menos 10 pertencem
especificamente ao arco Make Amazon Pay (2022–2025).

## Como este lote foi montado

Esta primeira leva foi levantada e codificada por um assistente de IA (Claude), via
busca e leitura de fontes primárias reais (não fabricadas) — não por um pesquisador
humano lendo os documentos originais na íntegra. Isso muda o que "verificado" significa
aqui, e por isso este README é mais explícito que o normal sobre proveniência.
**Antes de tratar este lote como o gold standard definitivo do projeto, um pesquisador
humano deveria: (a) abrir pelo menos uma amostra dos `fonte_url` e conferir que o
`documento_texto`/`tier2_esperado` bate com a fonte; (b) decidir se concorda com as
classificações de Camada A, sobretudo nos casos marcados em `notas_verificacao`.**

## Protocolo de verificação

Modelo: [Cornell/Illinois Labor Action Tracker](https://striketracker.ilr.cornell.edu/methodology.html)
— cuja metodologia usa fontes em camadas (Tier I: press release do próprio
sindicato/organização, Bloomberg Law Work Stoppage Database, grandes veículos de
imprensa, imprensa local) e só inclui um evento quando há informação verificável
adequada.

Adaptado para este lote:

1. **Fonte obrigatória e checável.** Todo evento tem `fonte_url` — sem exceção
   (`GoldEvento.fonte_url` é campo obrigatório desde este M0). Preferência por fonte
   primária: 26 dos 30 eventos vêm diretamente de comunicados da UNI Global Union
   (organizadora/coordenadora da campanha), que se qualifica como Tier I no critério
   Cornell (comunicado da própria organização convocante).
2. **`documento_texto` é resumo do pesquisador, não raspagem bruta.** Diferente do que
   o pipeline de produção faz (M2, `extract/text.py` com trafilatura sobre o HTML
   real), o texto de cada evento aqui é uma síntese fiel escrita a partir da fonte
   citada — com 1–2 citações diretas verbatim quando disponíveis (atribuídas). Isso é
   uma limitação deliberada desta rodada, não do formato: o objetivo era produzir 30
   casos reais e checáveis rapidamente; a raspagem bruta desses 30 URLs específicos
   fica como trabalho futuro (traria offsets de span sobre o HTML real em vez do
   resumo).
3. **Confiança.** Todos os 30 são codificados com `confianca: 1.0` na Camada A — não
   representa certeza de que o evento ocorreu exatamente como relatado (isso é função
   da fonte), representa que, dado o texto, a categoria escolhida é a leitura mais
   direta do codebook.
4. **Quando a fonte não nomeia o organizador local**, `organizacoes_atores` foi
   preenchido com a coalizão guarda-chuva (Amazon Global Union Alliance) em vez de
   inventar um sindicato específico — sinalizado em `notas_verificacao`.
5. **Critério de aceite do M0** (IMPLEMENTATION_PLAN.md §7): `outro` em <20% dos
   eventos. Resultado deste lote: **0/30 (0%)** — nenhum evento precisou da categoria
   residual. Ver `synditracker.eval.harness.carregar_gold` para recomputar.

## Os 30 eventos

| Data | País(es) | Camada A | Fonte |
|---|---|---|---|
| 2013-05-14 | DE | `greve_total` | [Jacobin](https://jacobin.com/2017/06/amazon-germany-union-strikes-works-councils) |
| 2018-07 | DE, PL, ES, GB | `solidariedade_transfronteirica` | [In These Times](https://inthesetimes.com/article/amazon-strike-jeff-bezos-germany-spain-poland-workers-labor) |
| 2022-11-03 | — | `criacao_de_rede` | [UNI Global Union](https://uniglobalunion.org/news/amazonalliance/) |
| 2022-11-25 | DE | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | FR | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | US | `paralisacao` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | IE | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | ZA | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | BD | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2023-10-27 | GB | `reuniao_de_rede` | [UNI Global Union](https://uniglobalunion.org/news/map-summit/) |
| 2023-11-24 | GB | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | IT | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | US | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | ES | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | JP | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | CA | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | BD | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2024-11-25 | DE | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/map24/) |
| 2024-11-25 | FR | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/map24/) |
| 2024-11-25 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/map24/) |
| 2025-11-28 | DE | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | ZA | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | CO | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | ID | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | AU | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | BD | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-12-01 | US | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |

Distribuição de Camada A: `campanha_denuncia` 13, `greve_total` 9, `coalizao_com_ong` 4,
`solidariedade_transfronteirica` 1, `criacao_de_rede` 1, `reuniao_de_rede` 1,
`paralisacao` 1, `outro` 0.

## Achados metodológicos deste lote (não são bugs — são sinal)

- **Nenhum `greve_parcial` apareceu.** As greves documentadas na campanha Make Amazon
  Pay são consistentemente descritas como paralisação completa de um ou mais armazéns
  nomeados (`greve_total` pela definição do codebook), não paralisação parcial dentro
  de uma unidade. Se isso persistir quando o backlog de documentos reais (M2+) for
  codificado, vale reconsiderar se `greve_parcial` é uma categoria rara de verdade ou
  se a definição precisa de ajuste.
- **Assimetria Norte/Sul na forma da ação.** Nos países com convenção coletiva
  reconhecida para trabalhadores da Amazon (Alemanha, Reino Unido a partir de 2023,
  Itália, Espanha, EUA a partir de 2023), a ação predominante é greve formal. Em quase
  todos os outros países do lote (Índia, Bangladesh, Indonésia, Colômbia, África do
  Sul, Austrália), a ação é ato público/denúncia — sem trabalhadores da Amazon
  formalmente organizados para parar a operação. Isso é diretamente relevante para o
  argumento Norte/Sul da Camada C (`intermediacao`) do projeto.
- **Categorias da Camada A sem exemplo real neste lote:** `queixa_ocde_pcn`,
  `queixa_oit`, `acao_lei_diligencia_devida`, `acordo_marco_global`, `boicote`,
  `greve_parcial`. Busquei especificamente por uma queixa da UNI ao PCN da OCDE contra
  a Amazon e não encontrei uma confirmada (diferente de IKEA, Prosegur, Falabella, onde
  a UNI tem queixas documentadas) — pode ser que não exista, não que a busca falhou.
  `acordo_marco_global` provavelmente vai ficar vazio por muito tempo: a Amazon é
  conhecida por resistir a Acordos Marco Globais, ao contrário de empresas como H&M ou
  Inditex. Isso é útil de saber antes de escrever few-shots de prompt (M4) — não force
  exemplos sintéticos para essas categorias só para ter cobertura.

## Formato

Ver docstring de `src/synditracker/eval/harness.py` (`GoldEvento`) para o schema
completo e validado (Pydantic, `extra="forbid"`). Recarregar e checar a qualquer
momento:

```bash
synditracker eval --gold gold/ --stage tier1
```
