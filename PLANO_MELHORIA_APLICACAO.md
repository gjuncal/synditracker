# Plano detalhado de melhoria do SyndiTracker

**Status:** em execução — M0–M3 implementados; acumulação da amostra de QA, consolidação e M4–M6 pendentes
**Versão:** 1.2 — implementação operacional de M3
**Data da análise:** 2026-09-04
**Data da revisão:** 2026-09-05 (America/Sao_Paulo)
**Escopo:** experiência de uso, observabilidade, catálogo somente leitura, qualidade dos dados, descoberta de fontes e avaliação de LLMs

## 1. Resumo executivo

O SyndiTracker já tem uma base técnica funcional, com baseline, recuperação de execuções, telemetria e explorador somente leitura implementados nos Marcos 0–2. O diagnóstico original continua justificando a direção do projeto, mas parte das deficiências já foi tratada. A prioridade agora é consolidar a consistência dos indicadores e tornar a revisão humana uma medida confiável de qualidade.

O plano propõe a seguinte ordem:

1. concluir o núcleo prioritário de consolidação pós-M0–M2 (C0), com correções de contadores, diagnóstico e gates, e programar os demais aceites de filtros/navegação;
2. iniciar M3 pelo contrato de avaliação, correção do estimador de QA e coleta de rótulos humanos;
3. desenvolver fila de candidatos, orçamentos e auditoria de rejeições de M4 em paralelo à acumulação de QA;
4. ampliar cobertura por ondas e avaliar corroboração com exemplos humanos;
5. comparar modelos em benchmark e modo sombra, promovendo apenas ganhos demonstrados;
6. executar M6 transversalmente: recuperação, dependências e proteção de dados não devem esperar o fim do benchmark.

A ordem é importante. Trocar a LLM antes de instrumentar a busca não demonstraria se um eventual ganho veio de recuperação, classificação, variação do provedor ou acaso. Da mesma forma, publicar um dashboard antes de corrigir proveniência e métricas perpetuaria números que não reconciliam.

**Parecer:** manter a arquitetura incremental e os objetivos originais. O próximo investimento deve melhorar a confiança nos dados e o aproveitamento do tempo dos revisores. Não há evidência nesta revisão que justifique reescrita, troca imediata da LLM ou ativação de aprendizado adaptativo da fronteira. A calibração e a seleção de modelo são condicionadas à evidência; atingir um número mínimo de exemplos não basta para aprová-las.

Os identificadores M0–M6 deste arquivo pertencem ao plano de melhoria de setembro de 2026. Não equivalem aos marcos homônimos de `IMPLEMENTATION_PLAN.md`, `CLAUDE.md` ou dos planos anteriores de descoberta.

## 2. Resultado esperado

Ao final do plano, uma pessoa sem familiaridade com o pipeline deverá conseguir:

- saber quantas ações, campanhas, documentos e fontes existem no banco;
- distinguir o que foi produzido por máquina, revisado por humano ou herdado sem proveniência conhecida;
- filtrar os dados por categoria, status, período, local, idioma, fonte e outros atributos;
- abrir qualquer agregado e chegar aos registros que o compõem;
- entender o significado de confiança, prioridade, evidência e status;
- avaliar e corrigir a IA com uma rotina de QA clara;
- saber onde o sistema procura, onde não procura e por que uma busca falhou;
- comparar modelos por qualidade, custo, latência e estabilidade com dados representativos;
- reprocessar ou reverter uma mudança de modelo sem corromper o histórico.

## 3. Diagnóstico de referência

### 3.1 Fotografia da base analisada

No snapshot SQLite examinado na conversa de diagnóstico original foram observados:

| Medida | Valor observado | Interpretação |
|---|---:|---|
| Documentos | 156 | Base coletada disponível para inspeção |
| Eventos/ações | 12 | Unidade analítica principal |
| Campanhas | 1 | Pouca evidência para avaliar a Camada C |
| Fontes cadastradas | 14 | Somente 5 aparecem ativas no snapshot |
| Eventos propostos | 11 | Maioria ainda não ratificada |
| Eventos ratificados | 1 | Feedback humano insuficiente |
| Eventos sem data conhecida | 8 de 12 | Qualidade temporal baixa |
| Documentos por evento | 1 em todos os casos | Nenhuma corroboração entre fontes |
| Idioma inglês | 154 de 156 documentos | Forte concentração linguística |
| Dois maiores domínios | 134 de 156 documentos | Forte concentração de origem |
| Alvos de consulta na fronteira | 486 | Espaço de busca grande |
| Consultas já observadas | 12 | Cobertura efetiva muito pequena |
| Amostras de QA | 0 | Erro da máquina não mensurável |
| Registros de calibração | 0 | Percentuais não são probabilidade calibrada |
| Chamadas de LLM | 35 | Amostra pequena para escolha definitiva de modelo |

Esses números são históricos. Não foram coletados novamente nesta revisão e não devem ser apresentados como contagem atual. Usar um novo baseline sanitizado para comparar períodos; registrar também quais contadores o comando ainda não cobre (C0.4).

### 3.2 Problemas do diagnóstico original

Esta lista preserva o motivo das decisões da versão 1.0. O estado após as implementações está na seção 3.3; as frases abaixo não significam que todos os problemas permanecem abertos.

1. **A fila de revisão é confundida com o conteúdo armazenado.** As consultas da fila carregam somente itens em status `proposto`. Um estado vazio não significa banco vazio.
2. **O painel atual não é um catálogo.** Pulso e Qualidade estão parcialmente implementados; as visões analíticas e de cobertura continuam incompletas.
3. **A proveniência não reconcilia.** Registros com rota nula são omitidos ou implicitamente tratados como humanos, embora `NULL` signifique apenas que a origem não está registrada.
4. **Confiança e prioridade são apresentadas sem semântica suficiente.** O percentual é autorrelatado pela LLM e o número decimal é um escore de ordenação, não uma segunda medida de confiança.
5. **A telemetria da descoberta termina cedo demais.** Alguns campos da varredura são gravados como zero antes de as etapas posteriores criarem documentos ou eventos.
6. **Não existe medida confiável de recall.** Os rejeitados do Tier 0 não ficam disponíveis para auditoria e o gold atual contém apenas positivos estreitos.
7. **A fronteira ainda não aprende com resultado humano.** Há muitos braços pouco observados e o sinal de sucesso não alimenta uma política de seleção.
8. **Cobertura linguística e de domínio é muito concentrada.** A aplicação pode processar alguns idiomas que praticamente não têm porta de entrada na busca.
9. **O ciclo de refinamento da IA está aberto.** Ratificações existem, mas não há rotina operacional completa de amostragem, revisão de erro, calibração e reavaliação.
10. **Todos os tiers usam o mesmo modelo.** Isso simplifica a operação, mas impede otimizar custo e qualidade por tipo de tarefa.

### 3.3 Estado após M0–M3

Revisão baseada nas conversas **Planejar melhorias do Synditracker**, **Executar etapas M0 e M1**, **Implementar finalizador e retries** e **Implementar etapas M2**, confrontadas com os arquivos locais. A árvore contém alterações ainda não commitadas; implementação presente no workspace não comprova aplicação das migrações na base em uso.

| Marco | Entrega presente | Evidência principal | Situação residual |
|---|---|---|---|
| M0 | Comando baseline, hashes, contadores e backup pré-migração | `baseline.py`, `cli.py`, `db/migrate.py`, `MIGRACOES.md` | Complementar baseline, comprovar restauração e corrigir gate de schema |
| M1 | Legado explícito, métricas parciais/finais, finalizador, heartbeat e retries encadeados | Migrações 008/009, `db/repo.py`, `jobs/stages.py`, `jobs/pipeline.py` | Revisar atribuição por consulta e semântica dos agregados |
| M1.5 | Rótulos de confiança/prioridade e glossário ajustados | Templates de revisão, fontes e ajuda | Validar compreensão com usuários |
| M2 | Navegação, views, listagens/detalhes GET, filtros e CSV/JSON/SVG | Migração 010, `review/catalog.py`, `review/routes/explorar.py`, `tests/test_explorar.py` | Corrigir inconsistências C0 e demonstrar aceite de escala/acessibilidade |
| M3 | Rodadas probabilísticas/dirigidas, julgamentos versionados, feedback, painel e gate independente | Migração 011, `sample/qa.py`, `sample/service.py`, rotas/templates de revisão | Acumular julgamentos; calibração permanece formalmente adiada até 200 pares de treino + 50 de validação no mesmo escopo |
| M4–M6 | Há componentes de descoberta, linkage e operação reutilizáveis | Planos anteriores e módulos respectivos | Pendentes como marcos deste plano |

**Validação, sem misturar datas:** as conversas registram 96 testes direcionados para M0/M1, 763 testes sem download externo para finalizador/retries, 13 para migrações/explorador e 23 para os ajustes de interface. Esses resultados pertencem às entregas anteriores. Nesta revisão, um teste direcionado do baseline falhou porque `tests/test_m0_m1_operacao.py` espera schema 9 e a migração 010 produz schema 10. Os testes de embeddings anteriormente bloqueados por download e os aceites de 10 mil eventos/p95/acessibilidade não têm conclusão comprovada aqui. Não declarar a suíte integrada atual verde.

### 3.4 Correções e novas prioridades identificadas

| Prioridade | Achado | Encaminhamento |
|---|---|---|
| P0 | Fontes são somadas por evento; campanhas ignoram filtros; “uma fonte” conta documentos | C0.1: entidades distintas, universo explícito e drill-down coerente |
| P1 | Ordenação/retorno perdem filtros; documentos/fontes param em 250; região copia países | C0.2: navegação, paginação e semântica geográfica; exigir correção antes de usar esses recortes em análise |
| P0 | Diagnóstico escolhe provedor por sucesso acumulado da rodada, não da consulta corrente | C0.3 antes de comparar rendimento dos provedores |
| P0 | Estimador de QA pondera médias de estrato como se fossem unidades | M3.0 antes de publicar taxa geral de erro |
| P1 | Calibração e harness precisam distinguir tarefa, versão, teste independente e negativos | M3.5 e M5: evitar números otimistas ou com denominador errado |
| P1 | Revisão humana é limitada e resultados chegam depois da coleta | M3.6/M4.7: capacidade de revisão, idade das filas e feedback tardio |
| P1 | Export pode atravessar mudanças da base; instrução de cópia manual não trata WAL | C0.4/M6.5: snapshot de leitura e restauração verificável |

P0 significa corrigir antes de consumir/publicar a métrica ou depender da retomada afetada; não bloqueia desenho e tarefas independentes de M3/M4. Além da inspeção estática, foram reproduzidos a falha de baseline, o exemplo numérico de QA e, em fixture SQLite em memória com o contrato das consultas, os problemas de fontes duplicadas, campanha fora do filtro, faceta multivalor e perda/remoção de parâmetros da URL. Esses ensaios isolados não equivalem a integração completa. Testes de carga, jornadas com usuários e novas varreduras reais não foram executados nesta revisão documental.

## 4. Princípios de implementação

### 4.1 Verdade antes de visualização

- Nenhum indicador será publicado se total e subtotais não reconciliarem.
- Exigir soma igual ao total apenas em partições mutuamente exclusivas. Países, idiomas, fontes e outras facetas multivalor podem se sobrepor: conferir pertencimento e contagens por IDs distintos e informar que sua soma pode superar o total.
- Todo bucket desconhecido será explícito; não se inferirá `humano` a partir de valor nulo.
- Toda métrica terá definição, unidade, janela temporal e data de atualização.
- Data da ação e data de ingestão serão medidas distintas.
- Proveniência da classificação, rota de coleta e status de revisão são eixos diferentes. Ratificado não é uma origem; legado não é um status. Cada partição deve reconciliar separadamente, incluindo `incerto` se fizer parte do universo.
- Contagem de documentos, de fontes editoriais e de eventos terá denominadores próprios. Múltiplos documentos de uma fonte não demonstram corroboração independente.

### 4.2 Catálogo separado da fila

- A fila responde: “o que exige decisão agora?”.
- O explorador responde: “o que existe na base?”.
- O painel analítico responde: “o que os dados mostram?”.
- Uma tela não tentará cumprir simultaneamente os três papéis.

### 4.3 Somente leitura por construção

- O explorador aceitará somente rotas GET.
- GET é o contrato HTTP, não uma garantia suficiente de ausência de escrita: verificar efeitos indiretos e usar conexão de leitura para as consultas do catálogo.
- Não haverá botões de ratificar, rejeitar, editar ou reprocessar dentro dele.
- Ações mutáveis continuarão nas telas de revisão, com navegação explícita.
- Se houver publicação além de `localhost`, autenticação e autorização passam a ser requisito de entrada.

### 4.4 Métrica de descoberta em três camadas

O produto não usará uma única medida vaga de “inteligência”. Serão medidas separadamente:

```mermaid
flowchart LR
    A[Consultas e fontes] --> B[URLs candidatas]
    B --> C[Fetch e extração]
    C --> D[Filtro Tier 0]
    D --> E[Classificação por LLM]
    E --> F[Evento proposto]
    F --> G[Revisão humana]
    G --> H[QA, calibração e priorização]
    A -. telemetria .-> I[Painel de cobertura]
    C -. telemetria .-> I
    E -. telemetria .-> I
    G -. feedback .-> H
    H -. política .-> A
    H -. roteamento .-> E
```

### 4.5 Evolução incremental

- Reutilizar FastAPI, Jinja, SQLite, views SQL, SVG e HTMX existentes.
- Evitar SPA, data warehouse ou fila distribuída antes de haver volume que os justifique.
- Versionar migrações e manter compatibilidade com bancos existentes.
- Implementar cada marco em uma alteração revisável e reversível.

## 5. Sequência de execução

### Marco 0 — baseline e proteção de mudança

**Status:** implementado. Abaixo permanece o escopo de referência; pendências de consolidação estão em C0.4.

**Objetivo:** criar uma linha de base reproduzível antes da primeira alteração.

**Estimativa original:** 1–2 dias de engenharia; não representa esforço restante.

#### M0.1 Registrar o snapshot de referência

Tarefas:

- criar um comando ou teste que produza um relatório sanitizado com os contadores da seção 3.1;
- registrar versão do schema, data do banco e hash/configuração relevante;
- distinguir claramente base real, fixture e banco sintético;
- não versionar conteúdo sensível do banco.

Critérios de aceite:

- o relatório pode ser reproduzido com um único comando;
- os totais do relatório batem com consultas SQL independentes;
- o relatório não expõe tokens, segredos, textos sensíveis ou caminhos pessoais.

#### M0.2 Fixar os gates técnicos

Executar e manter verdes:

```text
pytest -q
ruff check .
mypy src
```

Adicionar testes direcionados antes de corrigir cada bug conhecido, principalmente:

- reconciliação de proveniência;
- finalização de métricas de varredura;
- recuperação de execução órfã;
- distinção entre data da ação e data de criação;
- fila vazia com dados existentes em outros estados.

#### M0.3 Definir política de migração e rollback

- criar backup antes de cada migração de dados;
- manter migrações aditivas sempre que possível;
- documentar como voltar à versão anterior da aplicação;
- nunca recalcular eventos históricos destrutivamente; gravar nova versão da saída.

### Marco 1 — corrigir a verdade operacional

**Status:** implementado, incluindo a entrega posterior de finalizador/retries e os ajustes M1.5. Pendências pontuais em C0.1/C0.3.

**Objetivo:** garantir que interface, banco e telemetria contem a mesma história.

**Estimativa original:** 3–5 dias; não representa esforço restante.

#### M1.1 Reconciliar proveniência

Tarefas:

- introduzir o bucket explícito `origem_desconhecida` ou `legado`;
- impedir que `rota IS NULL` seja convertido automaticamente em humano;
- definir precedência da codificação efetiva: correção humana válida ganha da proposta de máquina;
- mostrar uma partição exaustiva da proveniência, incluindo legado/desconhecido e qualquer rota `incerto` preservada; contar status ratificado separadamente;
- incluir o mesmo detalhamento nos exports.

Critérios de aceite:

- nenhum registro desaparece dos subtotais;
- a soma das proveniências é igual ao total para qualquer combinação de filtros;
- registros legados não recebem uma origem inventada.

#### M1.2 Finalizar telemetria após o pipeline

Tarefas:

- remover valores finais hard-coded de `chamadas_llm`, `tokens_economizados` e `novos_para_revisao`;
- criar um finalizador de varredura executado depois das etapas de classificação e persistência;
- gravar estado parcial e estado final separadamente;
- contabilizar chamadas, documentos, rejeições, eventos, campanhas, custo e duração;
- tornar a finalização idempotente para suportar retry.

Critérios de aceite:

- uma varredura que cria um evento registra pelo menos um novo item para revisão;
- reexecutar o finalizador não duplica contagens;
- números da varredura batem com documentos, eventos e `llm_call` vinculados.

#### M1.3 Persistir diagnóstico por provedor e consulta

Registrar, no mínimo:

- execução, provedor, modalidade, idioma, país e consulta normalizada;
- início, término, status e latência;
- resultados retornados, URLs únicas e duplicadas;
- tentativas e sucessos de fetch;
- documentos extraídos, aprovados no Tier 0 e classificados;
- eventos propostos e posteriormente ratificados;
- tipo de erro, retry e suspensão do provedor.

O dado deve permitir calcular rendimento em cada degrau sem depender de logs textuais.

#### M1.4 Recuperar execuções órfãs

- adicionar heartbeat ou atualização periódica de progresso;
- ao iniciar a aplicação, identificar execuções `rodando` sem heartbeat dentro do TTL;
- marcar como `interrompida`, preservando o último estágio conhecido;
- permitir retry seguro em nova execução, nunca ressuscitando silenciosamente a antiga.

#### M1.5 Corrigir linguagem da interface

Mudanças:

- `confiança` passa a `confiança declarada pelo modelo` enquanto não houver calibração;
- o escore decimal passa a `prioridade de revisão`, com fórmula em tooltip;
- `Tier 0`, `Tier 1` e similares ficam em detalhes técnicos, não como texto principal;
- estados vazios informam a diferença entre “nada aguardando revisão” e “nada armazenado”;
- termos como `rota`, `span` e `gold` recebem rótulos e ajuda contextual em português claro.

### Marco 2 — Explorador da base somente leitura

**Status:** implementado como base funcional. C0 consolida o contrato e os critérios de aceite que ainda não foram demonstrados; não recriar o explorador.

**Objetivo:** permitir que qualquer usuário veja e filtre tudo o que está armazenado, sem entrar no fluxo de decisão.

**Estimativa original:** 5–8 dias; não representa esforço restante.

#### M2.1 Contrato de navegação

Adicionar uma entrada principal `Explorar dados`, separada de `Revisar` e `Resultados`.

Subvisões:

1. **Ações/eventos** — unidade analítica e sua classificação.
2. **Campanhas** — agrupamentos, países, atores e coordenação.
3. **Documentos e fontes** — cobertura, origem e rendimento do funil.

Cada visão deve conservar filtros na URL e permitir voltar ao mesmo estado.

#### M2.2 Views SQL versionadas

Criar ou estender views com definições únicas de métrica.

Campos mínimos da visão de eventos:

- ID, título/resumo, data inicial/final e indicador de data desconhecida;
- status de verificação e proveniência;
- categoria efetiva e origem da categoria;
- confiança bruta e calibrada, quando disponível;
- países, região, atores, alvo e setor;
- idiomas e domínios;
- contagem de documentos, fontes, evidências e campanhas;
- data de ingestão, criação e última revisão;
- versão do modelo, prompt e codebook.

Views adicionais:

- `v_campanha_catalogo`;
- `v_documento_catalogo`;
- `v_fonte_rendimento`;
- `v_cobertura_idioma_regiao`;
- `v_proveniencia_reconciliada`.

#### M2.3 Filtros facetados

Filtros obrigatórios:

- tipo de entidade;
- categoria;
- status;
- período da ação;
- data desconhecida;
- país e região;
- ator, empresa/alvo e setor;
- idioma;
- fonte e domínio;
- rotina versus descoberta;
- humano, máquina, novidade ou legado;
- faixa de confiança;
- presença de evidência;
- número de fontes/documentos;
- vínculo com campanha.

Comportamento:

- cada opção mostra a contagem resultante, por exemplo `Greve total (2)`;
- contagens são recalculadas contra os outros filtros ativos;
- filtros permitem limpar um item ou todos;
- combinações inválidas retornam estado vazio informativo, não erro genérico;
- parâmetros são validados e têm limite de tamanho.

#### M2.4 Contadores e “known unknowns”

Contadores principais:

- ações, campanhas, documentos e fontes;
- propostos, ratificados, rejeitados e legados;
- ações sem data;
- ações com uma única fonte;
- ações sem evidência localizada;
- cobertura de QA;
- idiomas e regiões sem entrada.

Os contadores devem ser clicáveis e aplicar o filtro correspondente.

#### M2.5 Lista e detalhe

Lista de eventos:

```text
Data | Ação | Categoria | Países | Status | Proveniência | Confiança | Fontes
```

Requisitos:

- paginação e ordenação no servidor;
- indicação explícita de campos desconhecidos;
- expansão ou página de detalhe somente leitura;
- exibição de evidências citadas no documento;
- lista de documentos e campanhas relacionados;
- histórico de modelo, prompt, codebook e correções humanas;
- link separado para abrir a tela de revisão quando autorizado.

#### M2.6 Exportação coerente

- CSV com dados tabulares;
- JSON com dados e metadados metodológicos;
- SVG para gráficos aplicáveis;
- filtros, ordenação, definição das métricas e timestamp incluídos no export;
- total exportado deve ser igual ao total filtrado da interface.

#### M2.7 Desempenho, acessibilidade e segurança

- criar índices a partir de `EXPLAIN QUERY PLAN`, não por suposição;
- validar a página com uma base sintética de pelo menos 10 mil eventos;
- meta inicial: resposta local abaixo de 1 segundo no p95 para filtros comuns;
- navegação por teclado, foco visível, cabeçalhos de tabela e contraste verificável;
- nenhuma rota POST ou controle mutável dentro do explorador;
- evitar conteúdo externo necessário ao funcionamento; vendorizar HTMX e preparar CSP.

Critério de aceite do Marco 2:

> Um usuário consegue localizar todos os eventos de uma categoria, em um país e período, entender quantos foram revisados, abrir suas evidências e exportar exatamente o mesmo conjunto sem alterar o banco.

### C0 — consolidação após M0–M2

**Status:** nova entrega pendente, sem reabrir integralmente os marcos implementados.

**Objetivo:** corrigir contratos que o próximo ciclo de QA e descoberta passará a consumir. Fazer primeiro C0.1/C0.3/C0.4; os demais aceites podem avançar junto ao desenho de M3.

**Estimativa inicial:** 3–5 dias apenas para o núcleo prioritário de C0.1/C0.3 e o gate inicial de schema/backup de C0.4, a refinar após reproduções. Facetas/geografia, navegação, baseline ampliado, export, carga e acessibilidade serão estimados por entrega; não cabem automaticamente nessa janela. M3 pode avançar nas frentes independentes.

#### C0.1 Contadores, proveniência e confiança

- Em `review/catalog.py::contadores`, substituir soma de fontes por contagem distinta no conjunto filtrado; contar campanhas relacionadas a esse conjunto. Separar totais globais dos totais relacionados a eventos, deixando documentos sem evento acessíveis na visão documental.
- Diferenciar “um documento”, “uma fonte” e “fontes independentes”. O contador atual `uma_fonte` usa `n_documentos = 1`; corrigir consulta/rótulo e fazer cada cartão abrir exatamente o conjunto contado.
- Reconciliar catálogo, Pulso, Qualidade e exports usando contratos compartilhados; não basta o catálogo ter proveniência correta se o painel ainda soma status e origem como uma partição.
- Distinguir confiança bruta, escore conservador de roteamento e probabilidade calibrada. Hoje `aplicar_ou_descontar` aplica teto de 0,85 sem calibrador e o Sorter pode salvar o resultado em `confianca_calibrada`; isso não comprova calibração. Exigir artefato e alvo conhecidos para esse rótulo e marcar históricos sem comprovação como tal.
- Vincular categoria vigente, evidências, proposta e versões. A última chamada LLM do evento não deve ser apresentada automaticamente como a origem de uma categoria corrigida por humano.

**Aceite:** dois eventos da mesma fonte contam uma fonte; filtro sem eventos conta zero campanhas relacionadas; documentos não vinculados continuam localizáveis; nenhuma soma mistura eixos; nenhum escore sem calibrador é rotulado como probabilidade calibrada.

#### C0.2 Filtros, navegação e abrangência do catálogo

- Preservar todos os filtros, ordenação, página e tamanho de página ao ordenar, abrir detalhe, voltar e exportar; oferecer remoção individual. Corrigir `FiltrosCatalogo.url()` e os templates que hoje conservam só parte do estado.
- Paginar e filtrar campanhas, documentos e fontes. Remover o corte silencioso `LIMIT 250` e evitar carregar todas as campanhas sem limite.
- Calcular facetas por valor individual e entidade distinta: um evento com `en` e `pt` pertence às duas opções. Usar relações/`EXISTS` para códigos e IDs; não aplicar substring e curingas de `LIKE` como igualdade de país, idioma ou fonte.
- Substituir `regiao = paises` da view por mapeamento geográfico explícito e versionado, com desconhecido. Definir como apresentar múltiplas regiões.
- Definir o filtro temporal: início na janela ou interseção do intervalo da ação. Explicitar limites inclusivos, datas parciais, sem data e a separação entre data da ação, publicação e coleta.
- Associar labels aos controles; verificar teclado, foco, leitura das tabelas e contraste. Validar com usuários a jornada de localizar ação, entender origem/confiança e voltar ao recorte anterior.

**Aceite:** casos com múltiplos idiomas/países/fontes, mais de 250 documentos, filtros combinados e navegação de ida/volta preservam seleção e contagens. Toda opção de faceta abre o total anunciado.

#### C0.3 Diagnóstico factual e retomada

- Corrigir `discover/sweep.py::_registrar_diagnostico_alvo`: identificar o provedor que respondeu à consulta corrente; registrar tentativas, país quando conhecido, suspensão e 429 com estados próprios. `fetches_sucesso` não deve ser inferido de tentativas menos erros que também incluem o provedor.
- Reservar o vínculo completo consulta → candidato → documento → evento → julgamento para M4.2; até lá, sinalizar campos ainda indisponíveis em vez de preenchê-los com zeros conclusivos.
- Separar novos itens produzidos durante a execução de itens ainda aguardando revisão. `novos_para_revisao` hoje consulta status corrente; ratificação posterior não deve alterar a produção histórica. Distinguir campanhas criadas de campanhas existentes relacionadas e tokens de cache de economia estimada por filtro.
- Em `jobs/stages.py::rodar_sort`, verificar a janela entre marcar o documento como processado e persistir evento/vínculos/codificação. A conexão usa autocommit: planejar transação por unidade e teste de queda injetada, sem manter transação aberta durante chamada de rede. Não foi ensaiada uma queda real nesta revisão.
- Manter idempotência e encadeamento de retries já implementados; acrescentar proteção contra duas execuções reivindicarem a mesma unidade quando houver CLI e aplicação simultâneas.

**Aceite:** alternar provedor entre duas consultas produz atribuição correta; 429 não vira sucesso; repetir finalização após revisão preserva produção e atualiza apenas estoque; falha injetada não deixa documento marcado como concluído sem os fatos correspondentes.

#### C0.4 Baseline, migrações e verificação integrada

- Atualizar a expectativa de schema 9 do teste de baseline para o contrato após a migração 010; manter teste explícito de upgrade 9 → 10. Futuras correções nas views devem entrar em nova migração, sem editar a 010 já distribuída.
- Completar baseline com QA/calibração, idiomas/domínios, documentos por evento e fronteira observada. Registrar tipo de base explicitamente, revisão do código, hashes dos prompts/configs e instante do snapshot de leitura; `mtime` do `.db` não substitui atualização dos fatos em WAL.
- Corrigir o runbook para refletir o backup automático por `sqlite3.Connection.backup` já usado pelo `init`. A receita atual de copiar apenas `.db` em `MIGRACOES.md` não deve ser usada como backup de base aberta em WAL. Validar restauração em destino isolado, integridade, contagens e versão compatível. A API de backup permite produzir snapshot consistente da base aberta. [SQLite — backup](https://sqlite.org/backup.html).
- Testar falha entre script de migração e registro de versão; assegurar transação/recuperação coerente e executar em banco novo e cópia do schema anterior.
- Separar testes determinísticos sem rede de integrações que exigem embeddings pré-carregados. Fixar revisão/cache do modelo e documentar execução das integrações; excluir um teste indisponível não equivale a aprovação da suíte integral.
- Medir o catálogo com pelo menos 10 mil eventos, relações multivalor e distribuição representativa. Registrar máquina, repetição, estado do cache, `EXPLAIN QUERY PLAN` e p95 das páginas completas; meta de 1 segundo é alvo de aceite, não medição existente.
- Exportar total e páginas dentro de um snapshot de leitura consistente. Definir contrato CSV legível por consumidores, proteção contra fórmulas em campos textuais, limites/memória e metadados também no SVG. CSV, JSON e tela devem selecionar os mesmos IDs para o mesmo recorte/snapshot; uma URL de filtros sozinha não congela uma base que continua mudando.

Contrato inicial do export: equivalência dos filtros e consistência de todos os registros no instante da exportação, com timestamp/versão declarados. A tela pode ter sido consultada antes de novas inserções; atualizar o total e informar o instante consultado. Reproduzir posteriormente a fotografia exata de uma tela exigiria identificar e persistir aquele snapshot, uma extensão separada que não está comprovada pelo uso de transação de leitura no export.

**Saída verificável:** relatório curto com testes executados, resultados, limitações restantes e referência da versão. Não é necessário repetir M0–M2 nem redesenhar a arquitetura.

### Marco 3 — ciclo de QA, feedback e calibração

**Objetivo:** transformar revisão humana em sinal mensurável para avaliar e refinar a IA.

**Estimativa:** 5–8 dias para o fluxo; acumulação de amostra continua depois.

#### M3.0 Corrigir e especificar os estimadores existentes

- Corrigir `sample/qa.py::taxa_erro_ponderada` e o teste que cristaliza a fórmula atual. Para amostra probabilística com pesos válidos por unidade, usar `sum(peso_i * erro_i) / sum(peso_i)`, com população, rodada e tratamento de não resposta explícitos.
- Caso de regressão: um erro com peso 20 e cinquenta acertos com peso 1 devem resultar em `20 / 70 = 28,57%`; a implementação atual agrega taxas por estrato e produz `20 / 21 = 95,24%`.
- Definir erro por tarefa/campo e o significado de `parcial`, abstenção e caso não adjudicado. Não transformar ausência de julgamento em acerto ou erro.
- Apresentar intervalo de incerteza compatível com o desenho amostral. Intervalos por estrato não podem ser simplesmente somados ou apresentados como intervalo da taxa global ponderada.

#### M3.1 Separar ratificação de QA

- ratificação confirma ou rejeita um item operacional;
- QA mede tipos específicos de erro em amostra desenhada;
- o mesmo ato pode gerar ambos os registros, mas as finalidades não serão confundidas.
- respeitar o escopo já decidido: revisão intensiva nas verticais de foco e QA amostral na descoberta global. Não exigir ratificação de toda a base mundial para medir sua qualidade.

#### M3.2 Taxonomia de feedback

Permitir registrar:

- não é ação sindical;
- categoria errada;
- data inicial/final errada;
- país ou região ausente/incorreto;
- ator ou alvo incorreto;
- evidência ausente, fraca ou deslocada;
- documento duplicado;
- evento duplicado ou deveria ter sido agregado;
- vínculo de campanha correto/incorreto;
- caso ambíguo ou codebook insuficiente.

Toda correção deve preservar valor anterior, valor novo, autor, timestamp e versões de modelo/prompt/codebook.

Vincular o julgamento à proposta exata avaliada, com ID da saída e rodada. A restrição atual de uma amostra por evento deve evoluir para permitir reavaliações versionadas sem sobrescrever o passado. Quando houver múltiplos revisores, usar atribuição e verificação de versão para impedir que uma decisão sobrescreva silenciosamente outra; registrar adjudicação.

#### M3.3 Amostragem estratificada

Compor a fila de QA com estratos:

- amostra aleatória para estimativa não enviesada;
- baixa confiança;
- discordância entre modelos;
- categorias raras ou `outro`;
- idioma/região pouco cobertos;
- fonte nova;
- eventos com uma única evidência;
- itens de alto impacto ou alta prioridade.

Separar duas filas/finalidades: **amostra probabilística para estimar erro** e **seleção dirigida para encontrar problemas**. Baixa confiança, discordância e alto impacto não entram na taxa populacional sem probabilidades de inclusão conhecidas. Estratos sobrepostos precisam de regra explícita para evitar dupla contagem.

Persistir rodada, população elegível, `N_h`, `n_h`, semente, política de seleção, probabilidade de inclusão, peso, versão da saída e estado do julgamento. Mostrar sorteados, revisados, pendentes e não avaliáveis por estrato; avaliação só dos respondidos pode continuar enviesada. Planejar nova amostra quando mudar a distribuição, sem recalcular silenciosamente os pesos históricos.

#### M3.4 Tela de qualidade acionável

Mostrar:

- taxa de erro e intervalo de confiança por estrato;
- matriz de confusão por categoria;
- precisão, recall e macro-F1 quando o desenho permitir;
- erro por idioma, região, fonte, modelo e versão do prompt;
- validade de schema/JSON;
- Brier score e ECE da confiança;
- concordância entre revisores;
- fila de casos ambíguos que exigem revisão de codebook.

Cada agregado deve abrir os exemplos que o compõem.

#### M3.5 Gate de calibração

- não apresentar confiança calibrada antes do mínimo de pares humanos exigido pelo código;
- tratar 200 pares como piso do piloto de ajuste, com validação adicional independente; não como garantia de calibração ou de suficiência por idioma/categoria;
- definir o alvo: acerto da categoria, relevância sindical e correção de evidência são probabilidades diferentes. Os pares atuais de categoria entre eventos ratificados não medem relevância de todos os documentos;
- separar calibração e validação por evento/campanha/família documental e tarefa/modelo/prompt/schema/codebook; justificar qualquer agrupamento entre versões;
- comparar Brier/ECE e curvas de confiabilidade fora do conjunto de ajuste, contra confiança bruta; o ECE hoje calculado no treino não serve como gate;
- avaliar sobreajuste do método isotônico no regime pequeno, considerando método mais simples ou manter confiança não calibrada. A documentação descreve essa limitação do isotônico; o corte local de 200 não a elimina. [scikit-learn — calibração](https://scikit-learn.org/stable/modules/calibration.html);
- versionar o calibrador de forma imutável, com dataset, alvo, métricas de validação e referência nas decisões; não sobrescrever apenas por `alvo`;
- recalibrar quando modelo, prompt, schema ou distribuição mudarem materialmente;
- mostrar “amostra insuficiente” no lugar de um percentual artificial.

#### M3.6 Capacidade de revisão e utilidade para o pesquisador

- Medir tempo mediano/p95 por decisão, itens pendentes por idade, chegada versus conclusão e minutos de revisão por evento útil.
- Planejar cotas de QA compatíveis com revisores e idiomas disponíveis, mantendo amostra probabilística; casos raros/ambíguos podem receber uma fila dirigida adicional.
- Oferecer opções claras de “não há evidência suficiente”, “não consigo avaliar este idioma” e “precisa de adjudicação”, sem forçar rótulo.
- Mostrar saúde da fila e envelhecimento dos dados separadamente da qualidade da LLM. Quando faltar capacidade humana, manter “não avaliado” e replanejar cobertura; não supor que aumentar a coleta automaticamente melhora o produto.
- Realizar sessão curta com pesquisadores usando ações reais para validar se conseguem explicar a evidência, corrigir um campo e compreender o efeito da correção.

Critério de aceite do Marco 3:

> O sistema consegue responder quais erros a IA mais comete, em que contextos, com qual incerteza e quais exemplos justificam o número.

**Implementação de 2026-09-05:** o ciclo operacional está implementado pela migração 011. A
proposta exata e as versões de modelo/prompt/schema/codebook são fotografadas por item; rodadas
probabilísticas guardam `N_h`, `n_h`, probabilidade e peso, enquanto filas dirigidas ficam fora da
taxa populacional. Julgamentos e adjudicações são append-only com lock otimista, e correções usam a
taxonomia acima. `parcial` conta como erro da tarefa exata; abstenção, idioma não avaliável,
evidência insuficiente, pendência e conflito não adjudicado permanecem não resposta explícita. O
painel mostra denominadores, IC ponderado, matriz de confusão, macro-métricas, Brier/ECE, validade
de schema, cortes e exemplos, além da capacidade da fila. O calibrador só é ativado quando 200
pares de treino e pelo menos 50 grupos independentes de validação, no mesmo escopo versionado,
melhoram Brier e ECE fora do treino. Como a base histórica não possui esse corpus, o resultado
correto atual é **“amostra insuficiente”**; nenhum percentual calibrado é publicado. A aceitação
quantitativa final depende da acumulação de julgamentos humanos e não pode ser fabricada por teste
sintético.

### Marco 4 — ampliar e medir descoberta de fontes

**Objetivo:** elevar cobertura de eventos e domínios relevantes antes de otimizar apenas o classificador.

**Estimativa:** 8–13 dias, seguida de observação em varreduras reais.

#### M4.1 Separar orçamentos

Definir limites independentes para:

- número de braços/consultas;
- candidatos retornados por consulta;
- fetches de artigos;
- páginas por domínio;
- chamadas de LLM;
- custo e tempo total.

Uma consulta não poderá consumir todo o orçamento de fetch. Usar round-robin ou cotas por idioma, região, modalidade e prioridade.

Definir reserva de orçamento antes de despachar lotes concorrentes, tolerância máxima de ultrapassagem e comportamento de cancelamento. Medir também idade do candidato até virar evento e orçamento gasto em retries; preservar o que aguarda processamento.

#### M4.2 Fila persistente de candidatos

Criar estados e transições explícitos, incluindo espera por orçamento e erro recuperável:

```text
descoberto -> normalizado -> aguardando_fetch -> extraído -> aguardando_classificação
aguardando_classificação -> classificado | rejeitado_tier0 | rejeitado_llm
aguardando_fetch -> retry_agendado -> aguardando_fetch
aguardando_fetch -> rejeitado_fetch | expirado
normalizado -> duplicado_vinculado
```

O diagrama é conceitual: registrar tentativas separadas do estado do candidato. Fim de orçamento mantém o item pendente; não o transforma em rejeição. Expiração precisa de prazo e motivo. Definir unicidade, reivindicação com prazo de posse, backoff e transação de persistência para que reinício ou concorrência não percam nem dupliquem unidades.

Preservar a cadeia **execução/consulta/provedor → candidato → documento → evento → julgamento humano**. Uma URL pode ser encontrada por várias consultas: deduplicar conteúdo sem apagar os vínculos de descoberta. Definir atribuição primária para totais aditivos e contribuição assistida separada; não recompensar vários braços como se cada um tivesse produzido um evento distinto.

Benefícios:

- continuar uma rodada interrompida;
- separar busca de download;
- impedir perda de candidatos quando o orçamento acaba;
- permitir amostragem de rejeitados;
- medir tempo em cada estado.

#### M4.3 Auditoria de rejeições

- preservar por janela limitada URL normalizada, domínio, consulta, idioma estimado, snippet/hash e motivo de rejeição;
- não guardar texto integral quando não for necessário;
- sortear amostras de rejeitados para revisão humana;
- estimar relevantes entre rejeitados e, quando houver denominador apropriado, taxa de falsos negativos por idioma, provedor e regra do Tier 0;
- aplicar retenção e redação compatíveis com a sensibilidade do domínio.

Na amostra auditável, preservar o insumo efetivamente rejeitado ou uma referência estável que permita ao revisor avaliar a decisão, sob a política de retenção. URL e hash sem acesso ao conteúdo não bastam; uma nova coleta posterior é outra versão e não reconstrói automaticamente o que o filtro viu.

Distinguir **proporção de relevantes entre rejeitados** de **taxa de falsos negativos**, cujo denominador inclui todos os relevantes do universo avaliado. Amostrar rejeitados do Tier 0 e da LLM, falhas de extração/fetch e expirados com desenhos próprios. Não classificar falha técnica ou falta de orçamento como irrelevância. Sem referência independente dos documentos/eventos não encontrados, não anunciar recall da busca mundial; M5.1 mede recuperação apenas no universo de referência definido.

#### M4.4 Cobertura linguística e regional

Executar por ondas:

1. medir de/en/es/fr/it/pt com o novo funil;
2. abrir portas de entrada para ar/hi/bn/id/zh nos templates adequados;
3. adicionar fontes sindicais nacionais/locais de forma equilibrada;
4. validar semanticamente termos críticos com falantes competentes;
5. retirar ou contextualizar falsos amigos somente com evidência de precisão.

Métricas:

- URLs e domínios únicos por idioma;
- fetch bem-sucedido;
- aprovação no Tier 0;
- eventos propostos, ratificados nas verticais de foco e utilidade estimada por QA fora delas;
- custo por documento relevante/evento útil, com método de avaliação e pendências explícitos;
- regiões, categorias e idiomas sem resultado.

Mostrar a diferença entre “idioma suportado pelo filtro”, “idioma com consultas/fontes ativas” e “idioma observado com qualidade medida”. Separar zero observado, ausência de monitoramento e provedor indisponível. Comparar consultas equivalentes periodicamente, incluindo participação complementar de provedores; fallback por erro não mede o que um segundo provedor encontraria quando o primeiro retorna poucos resultados com sucesso.

#### M4.5 Ciclo de vida de novas fontes

Uma fonte candidata terá os estados:

```text
candidata -> em_teste -> aprovada -> ativa -> degradada -> suspensa
```

Registrar:

- como foi descoberta;
- política de acesso/robots;
- idioma, região e tipo;
- estabilidade, latência e taxa de extração;
- documentos relevantes, ratificações nas verticais de foco e utilidade estimada por QA na descoberta global;
- duplicação contra fontes existentes;
- motivo de suspensão.

LLMs podem ajudar a gerar expansões de consulta, resumir uma amostra ou classificar o tipo de site. Elas não devem substituir telemetria, regras de acesso ou validação empírica da fonte.

#### M4.6 Corroboração e deduplicação de eventos

- comparar eventos novos com os existentes antes de criar outra unidade;
- vincular múltiplos documentos ao mesmo evento quando representarem a mesma ação;
- preservar evidência conflitante e divergência de datas;
- mostrar nível de corroboração no explorador;
- avaliar linkage somente contra conjunto humano rotulado.

O caminho de descoberta hoje cria um evento por documento; reutilizar componentes de linkage existentes só após testar sua transferência do foco Amazon para empresa/setor/Estado e datas desconhecidas. Definir também o tratamento de documentos que descrevem várias ações.

Separar três operações: deduplicar documento, reconhecer a mesma ação e vincular ações distintas a uma campanha. Medir falso agrupamento e separação indevida com pares/grupos humanos, incluindo ações parecidas no mesmo local/período. Preservar IDs e histórico em fusão/desfusão auditáveis. Tradução, republicação e cópia da mesma notícia não contam automaticamente como confirmação editorial independente.

#### M4.7 Gate para bandit/aprendizado de fronteira

Não ativar um bandit real enquanto não houver observações suficientes e um sinal confiável de sucesso.

O sucesso recomendado é composto por:

- evento ratificado na vertical de foco ou utilidade estimada por QA probabilístico fora dela;
- novidade de domínio/região/idioma;
- baixa duplicação;
- custo de busca/fetch;
- penalidade por erro ou bloqueio.

Antes do gate, usar seleção estratificada determinística e auditável.

Tratar ratificação tardia como feedback pendente. Fora das verticais de foco, ausência de revisor não pode significar fracasso da consulta. Definir janela de maturação, estimativa de utilidade via QA probabilístico, exploração mínima por idioma/região, canário e rollback para a política determinística. Reportar impacto sobre novidade e diversidade, além de volume. O bandit é opcional e só avança se superar essa referência; não é condição obrigatória de conclusão.

Critério de aceite do Marco 4:

> Para cada varredura, é possível explicar onde o sistema procurou, quantos candidatos encontrou, onde perdeu cada item e quais consultas/fontes geraram eventos úteis, distinguindo ratificação, estimativa por QA e avaliação pendente.

### Marco 5 — benchmark e roteamento de LLMs

**Objetivo:** decidir modelos com evidência da tarefa real, não por benchmark de fornecedor.

**Estimativa:** 6–10 dias de implementação e rotulagem inicial, mais quatro varreduras de observação.

#### M5.1 Separar benchmark de recuperação e benchmark de classificação

**Recuperação:** mede se o documento/evento foi encontrado.
**Classificação:** mede se um documento encontrado foi entendido corretamente.

Congelar o universo de eventos conhecidos, janela temporal e fontes independentes que formam a referência de recuperação. Relatar cobertura/recall **nessa referência**, com limitações de seleção; comparar por orçamento e idade do evento, sem extrapolar para tudo o que ocorreu no mundo.

Uma LLM mais forte não corrige uma URL que nunca entrou no pipeline.

#### M5.2 Construir corpus representativo

Piloto mínimo:

- 200 documentos rotulados por humano;
- positivos e negativos difíceis;
- pelo menos seis idiomas no piloto;
- todas as categorias com casos possíveis;
- fontes grandes, pequenas, sindicais, jornalísticas e institucionais;
- texto bruto realmente processado pelo pipeline;
- casos com e sem evidência suficiente;
- duplicatas e eventos multilíngues.

Gate para implantação ampla:

- ampliar para 500 ou mais documentos em prevalência próxima da realidade;
- dupla codificação cega de subconjunto ambíguo;
- adjudicação registrada;
- conjunto de teste congelado e separado do ajuste de prompts.

Esses volumes são pisos de planejamento. Dimensionar os estratos prioritários pela incerteza aceitável; seis idiomas em 200 documentos podem não permitir conclusão individual. Incluir amostra probabilística na dupla codificação, além dos casos ambíguos. Repetir julgamentos do mesmo evento não aumenta o número de eventos independentes.

Separar conjuntos de ajuste, calibração e teste por evento/campanha/família documental, impedindo que cópias e traduções atravessem as divisões; acrescentar janela temporal posterior para avaliar mudança de distribuição. Essa escolha aplica a recomendação de manter grupos dependentes em uma única partição. [scikit-learn — validação por grupos](https://scikit-learn.org/stable/modules/cross_validation.html).

O gold atual deve ser preservado como referência de regressão, com sua origem por IA e limitações visíveis. Resolver rótulos controversos por adjudicação versionada, mantendo comparação com a régua anterior; não alterar o gold para acomodar o modelo testado.

#### M5.3 Versionar a execução

Para cada resposta de modelo, gravar:

- modelo e endpoint exatos;
- provedor upstream;
- versão/hash do prompt;
- versão do schema e codebook;
- parâmetros, inclusive reasoning e temperatura quando aplicáveis;
- retries, finish reason e validade de schema;
- tokens, latência e custo retornado pelo provedor, quando disponível; em caso contrário, custo estimado com tabela/preço/data/endpoint versionados, separado do custo faturado e do custo de retries;
- saída original ou hash/referência conforme a política de retenção.

#### M5.4 Matriz inicial de candidatos da aplicação

Hipóteses herdadas da conversa, sujeitas a disponibilidade, IDs completos, política de dados e preços do endpoint no dia do experimento:

- incumbent `deepseek-v4-flash-0731`;
- `glm-5.3-flash` como desafiante, sem presumir vantagem de preço ou latência;
- `deepseek-v4-pro` como modelo forte ou árbitro.

Começar por um lote de compatibilidade de schema/endpoint com orçamento fechado. Depois comparar no corpus congelado; três repetições podem medir variância, mas não contam como novos documentos independentes. Manter a restrição existente de não usar provedores Anthropic. Se um candidato não estiver disponível, registrar a exclusão e rever a matriz sem substituir silenciosamente o modelo.

Métricas:

- precisão, recall e F1 binários;
- macro-F1 de categoria;
- acerto de data, país, ator, alvo e demais campos;
- evidência suportada pelo texto;
- taxa de JSON/schema válido;
- p50 e p95 de latência;
- custo por documento e por evento correto;
- variância entre repetições;
- Brier/ECE quando houver confiança.

Separar métricas da Camada A, recursos/atributos da Camada B e vínculos/capacidades da Camada C. Uma melhora de classificação binária não comprova melhor inferência de campanha ou de recursos PRA. Incluir tempo humano de correção e custo por evento útil, pois a revisão é um recurso limitado.

#### M5.5 Benchmark reproduzível

- fixar prompt, schema, corpus e upstream para a comparação;
- impedir fallback silencioso entre provedores durante o benchmark;
- usar structured output estrito quando suportado;
- armazenar os resultados em tabelas de avaliação, sem criar eventos de produção;
- gerar relatório comparativo versionado.

Antes de adicionar negativos, corrigir `eval/harness.py`: `corretos/total`, atualmente rotulado como recall, não é recall em um corpus com negativos. Calcular TP/FP/TN/FN, precisão, recall e métricas por campo com denominadores explícitos. Contar abstenção, timeout, schema inválido e fallback; avaliar também valores inventados quando o campo correto é desconhecido e entidades extras incorretas.

#### M5.6 Shadow test

Durante pelo menos quatro varreduras:

- o modelo de produção continua sendo a única origem de eventos ativos;
- desafiantes recebem exatamente os mesmos candidatos;
- saídas alternativas vão para armazenamento de avaliação;
- humanos revisam divergências e uma amostra de concordâncias;
- falha de um desafiante nunca interrompe a varredura principal.

Fixar o ponto de entrada do experimento. Se a triagem da LLM estiver sendo comparada, o desafiante precisa ver também os itens que o modelo vigente rejeitou, e não apenas eventos aceitos. Usar amostra probabilística do fluxo quando o orçamento impedir cobertura total e manter orçamento de avaliação separado do produtivo.

#### M5.7 Política de roteamento por tier

Hipótese inicial, sujeita ao benchmark:

- classificador simples e de alto volume: modelo Flash barato;
- extração estruturada: modelo com melhor validade de schema por custo;
- Camada B ou caso ambíguo: modelo mais forte ou segunda opinião;
- ligação de campanha e deduplicação complexa: escalonamento condicionado;
- novidade taxonômica: revisão humana obrigatória;
- JSON inválido: retry controlado, depois fallback;
- baixa confiança/disagreement: árbitro, não processamento Pro universal.

#### M5.8 Gate de promoção

Um modelo só substitui o incumbent se:

- não reduzir recall materialmente;
- melhorar macro-F1, evidência ou estabilidade de modo reproduzível;
- mantiver schema válido em pelo menos 99% dos casos ou tiver fallback seguro;
- respeitar orçamento de custo e p95 de latência;
- repetir o ganho no shadow test;
- não introduzir regressão concentrada em idioma/região vulnerável.

Fixar antes da execução margens toleráveis de regressão, estratos críticos, orçamento, método de intervalo e regra para resultado inconclusivo. Avaliar diferenças pareadas, com incerteza agrupada por evento/família documental. Quatro varreduras ou 99% observado em poucos exemplos não comprovam estabilidade por si só. Se a evidência for insuficiente, manter o modelo vigente e ampliar o conjunto; se suficiente, promover gradualmente com versão anterior recuperável.

O V4 Pro deve começar como escalonamento. O GLM Flash deve ser testado como desafiante, não presumido como mais barato ou melhor.

### Marco 6 — hardening, privacidade e operação

**Objetivo:** tornar os novos recursos seguros, reproduzíveis e sustentáveis.

**Estimativa:** 3–5 dias para a base; revisões recorrentes depois.

**Execução transversal:** antecipar retenção de rejeitados antes de M4.3, política de provedores antes de M5 e dependências/recuperação junto à consolidação. Publicação remota permanece uma decisão separada.

#### M6.1 Privacidade de provedores

- definir allowlist de upstreams;
- aplicar Zero Data Retention quando compatível;
- registrar a política de retenção aceita por provedor;
- redigir ou remover conteúdo sensível desnecessário antes da chamada;
- não guardar prompt/resposta integral sem necessidade documentada;
- separar métricas técnicas de conteúdo de pesquisa.

#### M6.2 Dependências frontend

- vendorizar HTMX em vez de depender do CDN em runtime;
- adicionar CSP compatível com operação local e futura publicação;
- usar hashes de integridade quando um recurso externo for inevitável;
- manter funcionamento básico sem rede externa.

#### M6.3 Publicação e autorização

Enquanto o app estiver estritamente em `127.0.0.1`, manter a simplicidade atual. Antes de qualquer publicação remota:

- autenticação;
- papéis de visualizador e revisor;
- proteção CSRF nas rotas mutáveis;
- log de auditoria;
- política de exportação;
- revisão de dados sensíveis exibidos.

#### M6.4 Documentação e runbooks

Atualizar:

- mapa do pipeline real;
- glossário de termos da interface;
- definições de métricas;
- procedimento de backup/migração/rollback;
- procedimento de execução órfã;
- protocolo do benchmark;
- registro de decisão de modelo;
- limitações de cobertura conhecidas.

Incluir `README.md`, `CLAUDE.md` e os planos anteriores na reconciliação documental: alguns ainda descrevem navegação, export e números de marcos anteriores. Este plano registra o estado das entregas de melhoria; documentos históricos devem manter escopo e data explícitos.

#### M6.5 Recuperação, dados e operação local

- Ensaiar backup/restauração da base, referências ao HTML arquivado e configuração sem segredos; definir retenção, frequência, espaço em disco e tempo/perda de dados aceitáveis.
- Vendorizar o frontend e validar uso sem CDN; verificar origem/CSRF nas rotas mutáveis também no cenário local. Autenticação e papéis continuam sendo requisitos para exposição remota.
- Na entrada de novas fontes, validar destinos HTTP(S), redirecionamentos e limites de tamanho/tempo; impedir que URL descoberta permita acesso a serviços internos. Tratar texto de páginas como dado, nunca como instrução para alterar as regras de classificação ou executar ferramentas.
- Versionar o ambiente Python/dependências e o modelo de embeddings utilizado na validação; documentar reparo do ambiente virtual cuja referência ao Python deixou de existir.
- Registrar diagnóstico acionável de disco, base ocupada, cache/modelo ausente e fonte degradada. Alertas devem indicar problema persistente que exige ação, sem confundir oscilação de uma consulta com indisponibilidade total.

## 6. Backlog sugerido em entregas revisáveis

As entregas de M0–M2 constam como implementadas na seção 3.3. A tabela abaixo contém **somente trabalho restante**, em blocos revisáveis; C0 não substitui o histórico dessas entregas.

| Ordem | Entrega restante | Dependência | Saída verificável |
|---:|---|---|---|
| 1 | C0.1 — contadores, origens e confiança | M0–M2 implementados | Universos reconciliados e rótulos corretos |
| 2 | C0.3 — atribuição e atomicidade | M1 implementado | Provedor correto e retomada sem perda de unidade |
| 3 | C0.4 — gate de schema, backup e baseline | M0–M2 implementados | Upgrade e restauração comprovados; baseline completo |
| 4 | C0.2/C0.4 — navegação, facetas, export e aceite | 1; testes podem iniciar em paralelo | Mesmos IDs por recorte; escala e acessibilidade medidas |
| 5 | M3.0–M3.2 — estimador e feedback versionado | 1 para integração; desenho pode iniciar já | Fórmula correta, proposta/julgamento identificados |
| 6 | M3.3/M3.6 — amostragem e capacidade humana | 5 | Rodadas auditáveis, pendências e carga de revisão visíveis |
| 7 | M3.4 — dashboard de erro | 5–6 | Taxas com denominadores, incerteza e exemplos |
| 8 | M4.1–M4.2 — fila de candidatos e orçamentos | 2 e contrato de julgamento de 5 | Busca/fetch desacoplados e atribuição persistente |
| 9 | M4.3 — auditoria de rejeições | 6, 8 e retenção M6.1 | Perdas por etapa com universo declarado |
| 10 | M4.4–M4.5 — expansão por ondas | 8–9 | Cobertura e custo/qualidade por idioma/fonte |
| 11 | M4.6 — deduplicação/corroboração | 5, 8 e pares humanos | Falso agrupamento/separação medidos; fusão reversível |
| 12 | M5.1–M5.3 — corpus e protocolo | 5–6; iniciar rotulagem cedo | Conjuntos independentes e rótulos adjudicados |
| 13 | M3.5 — calibração validada | 6, 12 e amostra suficiente | Artefato versionado ou decisão de não calibrar |
| 14 | M5.4–M5.5 — harness e benchmark offline | 12; não exige calibrador aprovado | Comparação pareada com negativos e custos rastreáveis |
| 15 | M5.6–M5.8 — shadow e decisão de roteamento | 14 | Promoção gradual ou manutenção justificada do vigente |
| 16 | M4.7 — avaliar política adaptativa, se justificada | 8–10 e feedback maduro | Ganho contra política determinística e canário; opcional |
| 17 | M6 — privacidade, frontend, ambiente e runbooks | Transversal aos consumidores | Operação verificável antes de ampliar exposição/coleta |

## 7. Estratégia de testes

### 7.1 Pirâmide

- **Unitários:** fórmulas, parsing de filtros, buckets de proveniência, amostragem e métricas.
- **Integração SQLite:** migrações, views, paginação, filtros combinados e finalização idempotente.
- **Rotas/templates:** status HTTP, query params, estado vazio, ausência de controles POST e escapes de conteúdo.
- **End-to-end:** jornada `Explorar -> filtrar -> abrir evidência -> exportar`.
- **Regressão de pipeline:** fixtures congeladas para descoberta, Tier 0 e saídas estruturadas.
- **Avaliação estatística:** corpus congelado separado dos testes determinísticos de software.

### 7.2 Casos obrigatórios

- banco vazio;
- somente registros legados;
- registro humano e de máquina para o mesmo evento;
- data desconhecida;
- múltiplos países/fontes/campanhas;
- filtro sem resultados;
- caracteres não latinos;
- execução interrompida entre busca e classificação;
- retry do finalizador;
- provedor indisponível;
- LLM retorna schema inválido;
- modelo desafiante falha durante shadow;
- export grande e paginação consistente.
- dois eventos compartilhando fonte e campanha, facetas multivalor e documentos sem evento;
- mais de 250 documentos/fontes, alteração de tamanho de página e retorno do detalhe;
- export enquanto a ingestão altera registros e leitura sem escrita indireta;
- queda após classificar documento e antes de criar/vincular evento;
- alternância de provedor, 429 e orçamento esgotado com candidato pendente;
- QA com tamanhos/pesos de estrato diferentes, rodadas distintas e revisão incompleta;
- calibrador ausente, escore com teto e versões incompatíveis;
- gold com negativos, campos desconhecidos, abstenções e documentos dependentes.

### 7.3 Gates de merge

Cada entrega deve incluir:

- teste que reproduz o comportamento anterior quando houver bug;
- testes da alteração;
- `pytest -q`, `ruff check .` e `mypy src` verdes;
- migração testada em banco novo e cópia de banco anterior;
- nota de impacto em métricas e dados;
- nenhum segredo ou conteúdo sensível em fixture/log.

Para alterações exclusivamente documentais, verificar consistência, links e marcação; não criar testes que apenas reproduzam o texto. Para código, registrar comandos/resultados e dependências externas ausentes. A suíte determinística e as integrações com modelos reais devem ter resultados separados; apenas testes efetivamente concluídos podem ser descritos como aprovados.

## 8. Métricas de sucesso do produto

### Transparência

- 100% das partições mutuamente exclusivas somam o total; facetas sobrepostas têm contagens e união verificáveis por IDs distintos;
- 100% dos indicadores têm definição e janela visível;
- zero proveniência nula apresentada como humana;
- todo estado vazio diferencia fila vazia de base vazia.

### Usabilidade

- usuário de teste encontra uma ação por categoria/país/período sem ajuda;
- usuário explica corretamente confiança versus prioridade;
- filtros e export retornam o mesmo total;
- jornada principal funciona somente com teclado.
- tempo de decisão, idade do backlog e taxa de conclusão de QA conhecidos, sem metas numéricas inventadas antes da medição inicial.

### Descoberta

- cobertura de consultas por idioma/região visível;
- rendimento mensurável em cada degrau;
- perdas e relevantes entre rejeitados estimados com universo e desenho explícitos;
- concentração por idioma/domínio acompanhada ao longo do tempo;
- aumento de eventos úteis por orçamento, com ratificação nas verticais de foco e estimativa via QA probabilístico fora delas; tempo humano de revisão incluído na avaliação.

### Qualidade da IA

- schema válido >= 99% ou fallback comprovado;
- macro-F1 e recall reportados com denominadores, conjunto de referência e incerteza;
- custo por evento correto e p95 de latência conhecidos;
- confiança calibrada somente com alvo definido, artefato versionado e validação independente suficiente;
- ausência de regressão material em idiomas/regiões minoritários.

## 9. Riscos e mitigação

| Risco | Consequência | Mitigação |
|---|---|---|
| Dashboard vira query builder genérico | Escopo e manutenção explodem | Filtros fechados, derivados das perguntas de pesquisa |
| Métricas antigas não permitem backfill | Série histórica incompleta | Marcar `desconhecido`, nunca fabricar valor |
| Guardar rejeitados aumenta risco e volume | Privacidade/custo | Metadados mínimos, amostragem e retenção limitada |
| Expansão linguística gera muito ruído | Custo e falso positivo | Ondas, cotas e QA por idioma |
| Bandit aprende com sinal ruim | Amplifica viés | Gate por volume, ratificação no foco/QA probabilístico fora dele e feedback pendente explícito |
| LLM mais forte eleva custo sem recall | Otimização falsa | Separar recuperação de classificação e usar shadow |
| Modelo muda sem rastreabilidade | Resultados irreproduzíveis | Versionar modelo, prompt, upstream e codebook |
| Migração quebra banco existente | Perda operacional | Backup, teste em cópia e migração aditiva |
| Publicação expõe conteúdo sensível | Risco de privacidade | Auth, papéis, auditoria e política de export |
| Marcar documento antes de persistir evento | Perda silenciosa após crash | Transação por unidade e falha injetada |
| Amostra dirigida vira taxa populacional | Qualidade aparente incorreta | Rodadas probabilísticas separadas e pesos por unidade |
| Traduções/republicações atravessam conjuntos | Benchmark otimista | Partição por evento/família e janela temporal |
| Coleta cresce mais que a revisão | Backlog envelhece e feedback fica enviesado | Capacidade, cotas e não resposta visíveis |
| Vários planos usam os mesmos nomes de marcos | Trabalho refeito ou aceite presumido | Identificar documento, data e evidência de cada entrega |

## 10. Recomendações de modelo GPT para executar este plano no Codex

> Esta seção escolhe modelos para **implementar o plano no repositório usando Codex**. Ela não escolhe automaticamente a LLM que o SyndiTracker usará em produção; essa decisão pertence ao Marco 5.

As indicações por tarefa são julgamento de engenharia, não resultado de um benchmark deste repositório. Os perfis gerais de Terra, Sol e Luna foram conferidos nas páginas oficiais na revisão; disponibilidade e níveis válidos devem ser confirmados no host ao iniciar a tarefa. Não converter preços da API em estimativa de consumo do Codex.

### 10.1 Regra geral

- **GPT-5.6 Luna:** tarefas mecânicas, repetitivas e muito bem especificadas.
- **GPT-5.6 Terra:** ponto de partida para implementação bem delimitada; verificar custo-benefício pelo retrabalho, tempo e consumo observados.
- **GPT-5.6 Sol:** arquitetura, estatística, concorrência, migrações de dados de risco e decisões finais.

Níveis de raciocínio:

- **low:** edição localizada ou geração repetitiva com especificação fechada;
- **medium:** implementação normal com poucos arquivos e testes claros;
- **high:** mudança multiarquivo, migração, invariantes ou depuração difícil;
- **xhigh:** desenho transversal, algoritmo de descoberta, avaliação estatística e revisão final crítica;
- **max:** somente para um bloqueio concreto que permaneça após tentativa bem instrumentada; não usar como padrão.

### 10.2 Matriz por etapa

| Etapa | Modelo recomendado | Raciocínio | Motivo | Escalonamento |
|---|---|---|---|---|
| C0.1/C0.2 — consolidação do explorador | GPT-5.6 Terra | high | SQL, facetas, estado da navegação e invariantes | Sol/high se o contrato exigir revisão transversal |
| C0.3/C0.4 — atomicidade, telemetria e migrações | GPT-5.6 Sol | high | Retomada, transações e preservação dos dados | xhigh diante de falha concorrente reproduzida |
| M3.0 — estimador de QA | GPT-5.6 Sol | high | Conferir fórmula com exemplos e desenho amostral | xhigh se o desenho tiver seleção/não resposta complexa |
| M0 — baseline e proteção | GPT-5.6 Terra | medium | Trabalho bem delimitado de testes e documentação | Sol/high se o snapshot revelar inconsistência de schema |
| M1.1 — proveniência | GPT-5.6 Terra | high | Invariante de dados com impacto em todas as telas | Sol/high para revisar migração/backfill |
| M1.2 — finalizador de varredura | GPT-5.6 Sol | high | Idempotência e reconciliação entre estágios | Sol/xhigh se houver concorrência ou retries difíceis |
| M1.3 — telemetria | GPT-5.6 Terra | high | Alteração multiarquivo, mas com contrato claro | Sol/high para revisão de schema |
| M1.4 — runs órfãs | GPT-5.6 Sol | high | Estado, timeout, crash recovery e idempotência | Sol/xhigh em race condition real |
| M1.5 — textos/estados vazios | GPT-5.6 Luna | medium | Mudança mecânica depois da semântica estar definida | Terra/medium se exigir alterar consultas |
| M2.1–M2.3 — contrato, views e filtros | GPT-5.6 Terra | high | SQL, FastAPI e semântica de facetas | Sol/high para decisão de consulta/índices complexos |
| M2.4–M2.6 — contadores, lista, detalhe e export | GPT-5.6 Terra | medium | Implementação ampla, porém repetível e testável | Terra/high se houver divergência entre formatos |
| M2.7 — desempenho/acessibilidade | GPT-5.6 Terra | high | Exige medição e revisão de UX/consulta | Sol/high se a otimização mudar arquitetura |
| M3.1–M3.3 — modelo de QA e amostragem | GPT-5.6 Sol | high | Desenho amostral e viés exigem julgamento rigoroso | Sol/xhigh para revisar estimadores |
| M3.4–M3.5 — métricas e calibração | GPT-5.6 Sol | xhigh | Estatística incorreta produziria confiança falsa | Max somente diante de problema matemático específico |
| M3.6 — fluxo e capacidade de revisão | GPT-5.6 Terra | high | UX e integração com métricas já especificadas | Sol/high para rever viés de seleção |
| M4.1–M4.2 — orçamento e fila de candidatos | GPT-5.6 Sol | xhigh | Estado persistente, fairness, retry e throughput | Manter Sol; dividir em subtarefas para reduzir contexto |
| M4.3 — auditoria de rejeições | GPT-5.6 Terra | high | Persistência e privacidade com contrato definido | Sol/high para revisar política de dados |
| M4.4–M4.5 — idiomas e novas fontes | GPT-5.6 Terra | high | Pesquisa/configuração/testes em muitos casos | Luna/medium só para alterações repetitivas já revisadas |
| M4.6 — deduplicação/corroboração | GPT-5.6 Sol | xhigh | Linkage e preservação de evidência são centrais | Sol/max somente para bug algorítmico bloqueante |
| M4.7 — gate do bandit | GPT-5.6 Sol | xhigh | Recompensa e exploração podem amplificar viés | Não delegar decisão final a modelo barato |
| M5.1–M5.3 — protocolo/corpus/versionamento | GPT-5.6 Sol | high | Evitar vazamento de conjunto e comparação inválida | Sol/xhigh para revisão metodológica |
| M5.4–M5.6 — harness e shadow | GPT-5.6 Terra | high | Muito código/automação com protocolo já fixado | Sol/high para diagnosticar divergências |
| M5.7–M5.8 — roteamento e decisão | GPT-5.6 Sol | xhigh | Decisão multiobjetivo de qualidade, custo e viés | Revisão humana obrigatória |
| M6.1–M6.3 — privacidade e publicação | GPT-5.6 Sol | high | Impacto de segurança e dados | Revisão humana de política/ameaças |
| M6.4 — docs e runbooks | GPT-5.6 Luna | medium | Consolidação mecânica após decisões aprovadas | Terra/medium se a documentação expuser inconsistência |
| Testes repetitivos e fixtures | GPT-5.6 Luna | medium | Alto volume, baixo grau de liberdade | Terra/high para falhas não determinísticas |
| Revisão integrada de cada marco | GPT-5.6 Sol | high | Procura inconsistências entre componentes | xhigh nos Marcos 3–5 |

### 10.3 Configuração recomendada por custo-benefício

Para a maioria das tarefas:

```text
Modelo: GPT-5.6 Terra
Raciocínio: medium
```

Subir para `high` quando houver migração, estado persistente, SQL analítico ou mais de um subsistema. Usar Sol apenas nos pontos em que um erro de raciocínio custa mais do que a economia de tokens.

Não fixar percentuais de uso por modelo: o plano ainda não mediu custo por entrega aceita, retrabalho ou taxa de falha. Registrar esses resultados em algumas tarefas comparáveis e ajustar a escolha. Não é necessário refazer M0–M2 com outro modelo.

### 10.4 Como reduzir custo sem reduzir qualidade

- abrir uma tarefa por entrega da tabela da seção 6, não uma tarefa para o plano inteiro;
- passar apenas arquivos e critérios de aceite relevantes;
- começar com teste que demonstra o problema;
- pedir implementação e verificação na mesma tarefa;
- usar Luna somente quando decisões já estiverem congeladas;
- usar Terra como padrão e Sol como arquiteto/revisor nos marcos críticos;
- não aumentar reasoning para compensar prompt vago;
- interromper após duas tentativas equivalentes e subir modelo ou dividir a tarefa;
- manter prompts abaixo de contextos gigantes; contexto irrelevante aumenta custo e chance de distração;
- reservar uma revisão Sol/high ao final de cada marco, em vez de usar Sol em toda edição.

### 10.5 Modelos que não são padrão deste plano

- GPT-5.5 e GPT-5.4 Mini também aparecem disponíveis no host desta revisão. Não foram comparados neste projeto; não há base para descartá-los por inferioridade geral ou prometer economia com a troca.
- GPT-6 Astra aparece disponível no host desta revisão. Pode ser opção de revisão transversal ou investigação difícil, mas não há medição local que justifique tornar todas as entregas mais intensivas em modelo/raciocínio.
- A matriz preserva a estratégia de execução já acordada. Reavaliar disponibilidade e consumo observado ao abrir cada tarefa; nomes de modelos não substituem especificação, evidência e testes.

## 11. Cronograma indicativo

Cronograma **restante** para uma pessoa desenvolvedora, com revisão humana em paralelo. M0–M2 já foram implementados; suas estimativas originais não são contadas novamente.

| Período | Foco | Resultado |
|---|---|---|
| Próximo ciclo | C0 e desenho M3.0–M3.3 | Correções reproduzidas, contratos coerentes e amostragem preparada |
| Ciclo seguinte | M3 operacional + início da rotulagem M5 | Revisão versionada e erro mensurável quando houver julgamentos |
| Ciclos seguintes | M4.1–M4.3 e corpus humano em paralelo | Candidatos persistentes, orçamentos e perdas rastreáveis |
| Após medir cobertura e dispor de revisores | M4.4–M4.6 | Expansão por ondas e linkage avaliado |
| Após corpus suficiente e protocolo congelado | M5 offline e gate M3.5 | Comparação independente; calibração se aprovada |
| Após benchmark | M5 shadow por pelo menos quatro varreduras | Promoção justificada ou manutenção do modelo vigente |
| Desde C0 | M6 transversal | Backup, frontend, retenção e documentação acompanhando as entregas |

Reestimar ao fechar C0 usando evidência dos testes e disponibilidade de revisores. A duração de shadow depende da cadência real: quatro varreduras semanais exigem pelo menos quatro semanas de observação. Amostra humana, estabilidade e incerteza podem exigir prazo maior, sem bloquear o uso do explorador ou a fila de descoberta.

## 12. Critério de conclusão global

O plano estará concluído quando:

- o explorador somente leitura cobrir ações, campanhas, documentos e fontes;
- totais e proveniência reconciliarem em tela e export;
- usuários entenderem confiança, prioridade, status e origem;
- o funil de descoberta for observável por consulta, provedor, idioma e região;
- houver QA operacional com desenho, rótulos, incerteza e limitações explícitos;
- a calibração estiver validada ou formalmente adiada por insuficiência de evidência, sem rótulo de confiança calibrada no produto;
- eventos puderem reunir múltiplas fontes quando apropriado;
- a comparação de modelos for reproduzível, tiver passado por shadow e registrar promoção ou manutenção justificada do modelo vigente;
- qualquer alteração de roteamento por tier tiver rollback e histórico completos;
- testes, lint e tipagem estiverem verdes;
- privacidade, dependências frontend e runbooks estiverem revisados.

Registrar separadamente entrega de software, validação empírica e decisões adiadas. Bandit, adoção de modelo novo e publicação remota não são obrigatórios para encerrar o plano; ausência de dados para uma decisão nunca deve ser apresentada como experimento aprovado.

## 13. Referências internas

- [DASHBOARD.md](DASHBOARD.md)
- [MELHORIAS_DESCOBERTA.md](MELHORIAS_DESCOBERTA.md)
- [IMPLEMENTACAO_DESCOBERTA.md](IMPLEMENTACAO_DESCOBERTA.md)
- [DESIGN.md](DESIGN.md)
- [gold/README.md](gold/README.md)
- [Configuração dos tiers](config/sindical/tiers.yaml)
- [Rotas do painel](src/synditracker/review/routes/painel.py)
- [Métricas do painel](src/synditracker/review/painel/metrics.py)
- [Fronteira de descoberta](src/synditracker/discover/frontier.py)
- [Varredura](src/synditracker/discover/sweep.py)
- [Calibração](src/synditracker/sort/calibration.py)
- [Baseline](src/synditracker/baseline.py)
- [Migrações e rollback](MIGRACOES.md)
- [Migração 008](src/synditracker/db/migrations/008_m0_m1_operacao.sql)
- [Migração 009](src/synditracker/db/migrations/009_finalizador_retries_runs.sql)
- [Migração 010](src/synditracker/db/migrations/010_catalogo_explorador.sql)
- [Consultas do explorador](src/synditracker/review/catalog.py)
- [Rotas do explorador](src/synditracker/review/routes/explorar.py)
- [Estimador e amostragem de QA](src/synditracker/sample/qa.py)
- [Harness de avaliação](src/synditracker/eval/harness.py)
- [Testes de M0/M1](tests/test_m0_m1_operacao.py)
- [Testes do explorador](tests/test_explorar.py)

## 14. Referências externas e validade

Documentação OpenAI de Terra/Sol/Luna e referências SQLite/scikit-learn consultadas nesta revisão. Os links de provedores herdados da versão 1.0 são referências para verificação no momento do benchmark; preços, endpoints e disponibilidade de candidatos da aplicação não foram revalidados nesta revisão documental.

- [OpenAI — visão geral e escolha de modelos](https://developers.openai.com/api/docs/models)
- [OpenAI — GPT-5.6 Sol](https://developers.openai.com/api/docs/models/gpt-5.6-sol)
- [OpenAI — GPT-5.6 Terra](https://developers.openai.com/api/docs/models/gpt-5.6-terra)
- [OpenAI — GPT-5.6 Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna)
- [OpenRouter — seleção de provedores](https://openrouter.ai/docs/guides/routing/provider-selection)
- [OpenRouter — Zero Data Retention](https://openrouter.ai/docs/guides/features/zdr)
- [OpenRouter — comparação DeepSeek V4 Flash e GLM-5.3 Flash](https://openrouter.ai/compare/deepseek/deepseek-v4-flash-0731/z-ai/glm-5.3-flash)
- [DeepSeek — preços oficiais](https://api-docs.deepseek.com/quick_start/pricing/)
- [SQLite — backup consistente](https://sqlite.org/backup.html)
- [scikit-learn — calibração e limites do isotônico](https://scikit-learn.org/stable/modules/calibration.html)
- [scikit-learn — validação com grupos dependentes](https://scikit-learn.org/stable/modules/cross_validation.html)

### Nota sobre preços dos modelos GPT

As páginas oficiais descrevem os perfis de Sol, Terra e Luna; a adequação de cada um às entregas deste plano é uma recomendação, não medição local. Os preços públicos por token não devem ser tratados como tabela de créditos, limites ou cobrança do Codex desktop. Consultar disponibilidade no host e acompanhar consumo real antes de afirmar qual combinação tem melhor custo-benefício. [Sol](https://developers.openai.com/api/docs/models/gpt-5.6-sol), [Terra](https://developers.openai.com/api/docs/models/gpt-5.6-terra), [Luna](https://developers.openai.com/api/docs/models/gpt-5.6-luna).
