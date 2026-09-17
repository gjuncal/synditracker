-- M4: descoberta mensurável, fila persistente, auditoria e gates seguros.
--
-- A migração é aditiva. Candidatos anteriores não podem ser reconstruídos: documentos
-- existentes continuam válidos e entram nos relatórios pela telemetria legada.

ALTER TABLE alvo_fronteira ADD COLUMN prioridade TEXT NOT NULL DEFAULT 'media'
  CHECK (prioridade IN ('alta','media','baixa'));
ALTER TABLE alvo_fronteira ADD COLUMN regiao TEXT;

-- Limites independentes e reserva antes do trabalho. Valores são REAL para acomodar
-- tempo/custo; dimensões contáveis continuam recebendo inteiros representados sem perda.
CREATE TABLE orcamento_descoberta (
  varredura_id INTEGER NOT NULL REFERENCES varredura(id) ON DELETE CASCADE,
  dimensao     TEXT NOT NULL CHECK (dimensao IN
    ('alvos','candidatos_por_consulta','fetches','paginas_por_dominio',
     'chamadas_llm','custo_usd','tempo_segundos')),
  limite       REAL NOT NULL CHECK (limite >= 0),
  reservado    REAL NOT NULL DEFAULT 0 CHECK (reservado >= 0),
  consumido    REAL NOT NULL DEFAULT 0 CHECK (consumido >= 0),
  tolerancia   REAL NOT NULL DEFAULT 0 CHECK (tolerancia >= 0),
  PRIMARY KEY (varredura_id, dimensao),
  CHECK (consumido <= reservado + tolerancia),
  CHECK (reservado <= limite + tolerancia)
) STRICT;

CREATE TABLE orcamento_estrato_descoberta (
  varredura_id INTEGER NOT NULL REFERENCES varredura(id) ON DELETE CASCADE,
  estrato      TEXT NOT NULL,
  dimensao     TEXT NOT NULL CHECK (dimensao IN ('alvos','fetches','chamadas_llm')),
  cota         INTEGER NOT NULL CHECK (cota >= 0),
  consumido    INTEGER NOT NULL DEFAULT 0 CHECK (consumido >= 0),
  PRIMARY KEY (varredura_id, estrato, dimensao),
  CHECK (consumido <= cota)
) STRICT;

CREATE TABLE candidato_descoberta (
  id                    INTEGER PRIMARY KEY,
  url_original          TEXT NOT NULL,
  url_normalizada       TEXT NOT NULL UNIQUE,
  dominio               TEXT NOT NULL,
  idioma_estimado       TEXT,
  titulo_busca          TEXT,
  snippet               TEXT,
  snippet_hash          TEXT,
  estado                TEXT NOT NULL CHECK (estado IN
    ('descoberto','normalizado','aguardando_fetch','extraido',
     'aguardando_classificacao','classificado','rejeitado_tier0','rejeitado_llm',
     'retry_agendado','rejeitado_fetch','expirado','duplicado_vinculado')),
  motivo                TEXT,
  documento_id          INTEGER REFERENCES documento(id),
  trecho_auditoria      TEXT,
  insumo_hash           TEXT,
  descoberto_em         TEXT NOT NULL,
  atualizado_em         TEXT NOT NULL,
  expira_em             TEXT,
  reter_ate             TEXT,
  proxima_tentativa_em  TEXT,
  reivindicado_por      TEXT,
  reivindicado_ate      TEXT,
  n_tentativas_fetch    INTEGER NOT NULL DEFAULT 0 CHECK (n_tentativas_fetch >= 0),
  CHECK ((estado IN ('extraido','aguardando_classificacao','classificado')
          AND documento_id IS NOT NULL)
      OR estado NOT IN ('extraido','aguardando_classificacao','classificado'))
) STRICT;
CREATE INDEX idx_candidato_fila
  ON candidato_descoberta(estado, proxima_tentativa_em, reivindicado_ate, descoberto_em);
CREATE INDEX idx_candidato_dominio ON candidato_descoberta(dominio, estado);
CREATE INDEX idx_candidato_documento ON candidato_descoberta(documento_id);

-- Uma URL pode vir de várias consultas. Só uma origem é primária para totais aditivos;
-- as demais permanecem como contribuição assistida, sem inflar produção.
CREATE TABLE candidato_origem (
  id                    INTEGER PRIMARY KEY,
  candidato_id          INTEGER NOT NULL REFERENCES candidato_descoberta(id) ON DELETE CASCADE,
  varredura_id          INTEGER NOT NULL REFERENCES varredura(id) ON DELETE CASCADE,
  alvo_id               INTEGER REFERENCES alvo_fronteira(id),
  provedor              TEXT,
  consulta_normalizada  TEXT,
  idioma                TEXT,
  regiao                TEXT,
  modalidade            TEXT NOT NULL,
  prioridade            TEXT NOT NULL DEFAULT 'media'
                          CHECK (prioridade IN ('alta','media','baixa')),
  posicao                INTEGER,
  atribuicao_primaria   INTEGER NOT NULL DEFAULT 0 CHECK (atribuicao_primaria IN (0,1)),
  descoberto_em         TEXT NOT NULL,
  UNIQUE (candidato_id, varredura_id, alvo_id, provedor)
) STRICT;
CREATE UNIQUE INDEX idx_candidato_uma_origem_primaria
  ON candidato_origem(candidato_id) WHERE atribuicao_primaria = 1;
CREATE INDEX idx_candidato_origem_varredura
  ON candidato_origem(varredura_id, idioma, regiao, modalidade, prioridade);

CREATE TABLE candidato_tentativa (
  id             INTEGER PRIMARY KEY,
  candidato_id   INTEGER NOT NULL REFERENCES candidato_descoberta(id) ON DELETE CASCADE,
  varredura_id   INTEGER REFERENCES varredura(id) ON DELETE SET NULL,
  etapa          TEXT NOT NULL CHECK (etapa IN ('normalizacao','fetch','extracao','tier0','llm')),
  numero         INTEGER NOT NULL CHECK (numero >= 1),
  iniciada_em    TEXT NOT NULL,
  concluida_em   TEXT,
  status         TEXT NOT NULL CHECK (status IN
                   ('reservada','ok','erro_recuperavel','erro_final','rejeitado','cancelada')),
  motivo         TEXT,
  custo_usd      REAL NOT NULL DEFAULT 0 CHECK (custo_usd >= 0),
  duracao_ms     INTEGER,
  UNIQUE (candidato_id, etapa, numero)
) STRICT;
CREATE INDEX idx_candidato_tentativa_varredura
  ON candidato_tentativa(varredura_id, etapa, status);

-- Julgamento separado do QA de eventos: os universos e denominadores são diferentes.
CREATE TABLE auditoria_rejeicao (
  id                    INTEGER PRIMARY KEY,
  candidato_id          INTEGER NOT NULL REFERENCES candidato_descoberta(id) ON DELETE CASCADE,
  estrato               TEXT NOT NULL,
  probabilidade_inclusao REAL NOT NULL CHECK
                          (probabilidade_inclusao > 0 AND probabilidade_inclusao <= 1),
  sorteado_em           TEXT NOT NULL,
  estado                TEXT NOT NULL DEFAULT 'pendente'
                          CHECK (estado IN ('pendente','revisado','nao_avaliavel')),
  resultado             TEXT CHECK (resultado IS NULL OR resultado IN
                          ('relevante','irrelevante','falha_tecnica','conteudo_indisponivel')),
  revisado_em           TEXT,
  revisor_id            TEXT,
  nota                  TEXT,
  UNIQUE (candidato_id)
) STRICT;
CREATE INDEX idx_auditoria_rejeicao_fila ON auditoria_rejeicao(estado, estrato, sorteado_em);

-- Ciclo de vida das fontes candidatas. `ativa` continua sendo a chave consumida pelo
-- ingest legado; as transições mantêm os dois campos sincronizados no serviço M4.
ALTER TABLE fonte ADD COLUMN estado_descoberta TEXT NOT NULL DEFAULT 'candidata'
  CHECK (estado_descoberta IN ('candidata','em_teste','aprovada','ativa','degradada','suspensa'));
ALTER TABLE fonte ADD COLUMN descoberta_via TEXT;
ALTER TABLE fonte ADD COLUMN politica_acesso TEXT;
ALTER TABLE fonte ADD COLUMN regiao TEXT;
ALTER TABLE fonte ADD COLUMN tipo_fonte TEXT;
ALTER TABLE fonte ADD COLUMN motivo_suspensao TEXT;
ALTER TABLE fonte ADD COLUMN estado_atualizado_em TEXT;
UPDATE fonte SET estado_descoberta = CASE WHEN ativa = 1 THEN 'ativa' ELSE 'candidata' END;

-- Linkage permanece proposta até existir validação humana. Fusões guardam cada vínculo
-- de documento movido, permitindo desfusão sem apagar IDs ou evidências.
ALTER TABLE evento ADD COLUMN estado_linkage TEXT NOT NULL DEFAULT 'ativo'
  CHECK (estado_linkage IN ('ativo','fundido'));
ALTER TABLE evento ADD COLUMN fundido_em_evento_id INTEGER REFERENCES evento(id);

CREATE TABLE proposta_linkage_evento (
  id                    INTEGER PRIMARY KEY,
  evento_a_id           INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  evento_b_id           INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  similaridade          REAL CHECK (similaridade IS NULL OR
                          (similaridade >= 0 AND similaridade <= 1)),
  metodo                TEXT NOT NULL,
  estado                TEXT NOT NULL DEFAULT 'pendente'
                          CHECK (estado IN ('pendente','mesma_acao','acoes_distintas','incerto')),
  criado_em             TEXT NOT NULL,
  decidido_em           TEXT,
  decidido_por          TEXT,
  nota                  TEXT,
  CHECK (evento_a_id < evento_b_id),
  UNIQUE (evento_a_id, evento_b_id, metodo)
) STRICT;

CREATE TABLE fusao_evento (
  id                    INTEGER PRIMARY KEY,
  evento_origem_id      INTEGER NOT NULL REFERENCES evento(id),
  evento_destino_id     INTEGER NOT NULL REFERENCES evento(id),
  proposta_id           INTEGER REFERENCES proposta_linkage_evento(id),
  estado                TEXT NOT NULL DEFAULT 'aplicada'
                          CHECK (estado IN ('aplicada','desfeita')),
  aplicada_em           TEXT NOT NULL,
  aplicada_por          TEXT NOT NULL,
  desfeita_em           TEXT,
  desfeita_por          TEXT,
  motivo                TEXT NOT NULL,
  CHECK (evento_origem_id <> evento_destino_id)
) STRICT;

CREATE TABLE fusao_evento_documento (
  fusao_id              INTEGER NOT NULL REFERENCES fusao_evento(id) ON DELETE CASCADE,
  documento_id          INTEGER NOT NULL REFERENCES documento(id),
  evento_anterior_id    INTEGER NOT NULL REFERENCES evento(id),
  PRIMARY KEY (fusao_id, documento_id)
) STRICT;

-- Funil por estado atual com atribuição primária. Falha técnica e fila pendente nunca
-- entram no mesmo bucket de irrelevância.
CREATE VIEW v_funil_candidatos_varredura AS
SELECT
  o.varredura_id,
  COUNT(*) AS candidatos_unicos,
  SUM(c.estado IN ('aguardando_fetch','retry_agendado')) AS aguardando_fetch,
  SUM(c.estado = 'aguardando_classificacao') AS aguardando_classificacao,
  SUM(c.estado = 'classificado') AS classificados,
  SUM(c.estado = 'rejeitado_tier0') AS rejeitados_tier0,
  SUM(c.estado = 'rejeitado_llm') AS rejeitados_llm,
  SUM(c.estado = 'rejeitado_fetch') AS rejeitados_fetch,
  SUM(c.estado = 'expirado') AS expirados,
  SUM(c.estado = 'duplicado_vinculado') AS duplicados
FROM candidato_origem o
JOIN candidato_descoberta c ON c.id = o.candidato_id
WHERE o.atribuicao_primaria = 1
GROUP BY o.varredura_id;

CREATE VIEW v_cobertura_descoberta AS
SELECT
  o.varredura_id,
  COALESCE(o.idioma, c.idioma_estimado, 'desconhecido') AS idioma,
  COALESCE(o.regiao, 'desconhecida') AS regiao,
  COALESCE(o.provedor, 'sem_provedor') AS provedor,
  o.modalidade,
  COUNT(DISTINCT c.id) AS candidatos,
  COUNT(DISTINCT CASE WHEN c.documento_id IS NOT NULL THEN c.documento_id END) AS documentos,
  COUNT(DISTINCT CASE WHEN c.estado = 'classificado' THEN c.documento_id END) AS classificados,
  COUNT(DISTINCT CASE WHEN d.evento_id IS NOT NULL THEN d.evento_id END) AS eventos
FROM candidato_origem o
JOIN candidato_descoberta c ON c.id = o.candidato_id
LEFT JOIN documento d ON d.id = c.documento_id
GROUP BY
  o.varredura_id,
  COALESCE(o.idioma, c.idioma_estimado, 'desconhecido'),
  COALESCE(o.regiao, 'desconhecida'),
  COALESCE(o.provedor, 'sem_provedor'),
  o.modalidade;
