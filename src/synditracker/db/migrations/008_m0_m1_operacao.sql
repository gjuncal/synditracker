-- M0/M1: baseline operacional, proveniência reconciliada e telemetria final.
--
-- Esta migração é aditiva: nenhum evento histórico é recalculado e `rota` NULL
-- continua NULL no dado bruto. A view abaixo o expõe como `legado`, nunca como
-- uma decisão humana inventada.

ALTER TABLE varredura ADD COLUMN heartbeat_em TEXT;
ALTER TABLE varredura ADD COLUMN ultimo_estagio TEXT;
ALTER TABLE varredura ADD COLUMN estado_metricas TEXT NOT NULL DEFAULT 'parcial'
  CHECK (estado_metricas IN ('parcial','final'));
ALTER TABLE varredura ADD COLUMN estado_execucao TEXT NOT NULL DEFAULT 'rodando'
  CHECK (estado_execucao IN ('rodando','concluida','erro','interrompida'));
ALTER TABLE varredura ADD COLUMN documentos_extraidos INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN documentos_classificados INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN eventos_criados INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN campanhas_criadas INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN rejeicoes INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN custo_usd REAL NOT NULL DEFAULT 0.0;
ALTER TABLE varredura ADD COLUMN duracao_ms INTEGER;

CREATE INDEX idx_varredura_heartbeat ON varredura(status, heartbeat_em);

-- Uma linha por alvo processado torna o funil auditável sem reparsear logs. O texto
-- da consulta é dado operacional, não conteúdo de documento; erros são limitados pela
-- camada que grava e não carregam resposta de provedor.
CREATE TABLE diagnostico_varredura (
  id                    INTEGER PRIMARY KEY,
  varredura_id          INTEGER NOT NULL REFERENCES varredura(id) ON DELETE CASCADE,
  alvo_id               INTEGER REFERENCES alvo_fronteira(id),
  provedor              TEXT,
  modalidade            TEXT NOT NULL,
  idioma                TEXT,
  pais                  TEXT,
  consulta_normalizada  TEXT,
  iniciado_em           TEXT NOT NULL,
  concluido_em          TEXT NOT NULL,
  status                TEXT NOT NULL,
  latencia_ms           INTEGER NOT NULL,
  resultados_retornados INTEGER NOT NULL DEFAULT 0,
  urls_unicas           INTEGER NOT NULL DEFAULT 0,
  urls_duplicadas       INTEGER NOT NULL DEFAULT 0,
  tentativas_fetch      INTEGER NOT NULL DEFAULT 0,
  fetches_sucesso       INTEGER NOT NULL DEFAULT 0,
  documentos_extraidos  INTEGER NOT NULL DEFAULT 0,
  aprovados_tier0       INTEGER NOT NULL DEFAULT 0,
  erro_tipo             TEXT,
  retry                 INTEGER NOT NULL DEFAULT 0,
  provedor_suspenso     INTEGER NOT NULL DEFAULT 0
) STRICT;
CREATE INDEX idx_diag_varredura_alvo ON diagnostico_varredura(varredura_id, alvo_id);

DROP VIEW v_proveniencia;
CREATE VIEW v_proveniencia AS
SELECT
  CASE
    WHEN rota IS NULL THEN 'legado'
    WHEN rota = 'humano' THEN 'humano'
    WHEN rota = 'proposto' THEN 'maquina'
    ELSE rota
  END AS rota,
  vertical_foco,
  status_verificacao,
  COUNT(*) AS n
FROM evento
GROUP BY 1, 2, 3;

DROP VIEW v_varreduras;
CREATE VIEW v_varreduras AS
SELECT
  id, iniciada_em, concluida_em, status, estado_execucao, estado_metricas,
  ultimo_estagio, heartbeat_em, orcamento_fetches, fetches, chamadas_llm,
  tokens_economizados, novos_para_revisao, documentos_extraidos,
  documentos_classificados, eventos_criados, campanhas_criadas, rejeicoes,
  custo_usd, duracao_ms
FROM varredura
ORDER BY iniciada_em DESC;
