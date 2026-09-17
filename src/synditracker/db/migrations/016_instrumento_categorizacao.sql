-- Instrumento 0.1.1: estados explícitos e justificativas auditáveis nas Camadas B/C.

ALTER TABLE codificacao ADD COLUMN estado TEXT NOT NULL DEFAULT 'presente'
  CHECK (estado IN (
    'presente', 'ausente_com_evidencia', 'nao_avaliavel', 'evidencia_contraditoria'
  ));
ALTER TABLE codificacao ADD COLUMN justificativa_modelo TEXT;

-- Uma avaliação existe mesmo quando ela não produz nenhuma categoria positiva. Sem
-- esta linha, "não avaliável" voltaria eternamente à fila e seria indistinguível de
-- "ainda não processado".
CREATE TABLE avaliacao_pra (
  id                   INTEGER PRIMARY KEY,
  evento_id            INTEGER REFERENCES evento(id) ON DELETE CASCADE,
  campanha_id          INTEGER REFERENCES campanha(id) ON DELETE CASCADE,
  camada               TEXT NOT NULL CHECK (camada IN ('B','C')),
  estado               TEXT NOT NULL CHECK (
                         estado IN ('avaliado','nao_avaliavel','evidencia_contraditoria')
                       ),
  justificativa        TEXT NOT NULL,
  codificador_id       TEXT NOT NULL REFERENCES codificador(id),
  confianca            REAL,
  codebook_versao      TEXT NOT NULL,
  criado_em            TEXT NOT NULL,
  llm_call_id          INTEGER REFERENCES llm_call(id),
  prompt_versao        TEXT NOT NULL,
  schema_versao        TEXT NOT NULL,
  CHECK ((camada = 'B' AND evento_id IS NOT NULL AND campanha_id IS NULL)
      OR (camada = 'C' AND campanha_id IS NOT NULL AND evento_id IS NULL))
) STRICT;

CREATE UNIQUE INDEX uq_avaliacao_pra_evento
  ON avaliacao_pra(evento_id, camada, codificador_id, prompt_versao)
  WHERE evento_id IS NOT NULL;
CREATE UNIQUE INDEX uq_avaliacao_pra_campanha
  ON avaliacao_pra(campanha_id, camada, codificador_id, prompt_versao)
  WHERE campanha_id IS NOT NULL;
CREATE INDEX idx_avaliacao_pra_evento ON avaliacao_pra(evento_id, camada);
CREATE INDEX idx_avaliacao_pra_campanha ON avaliacao_pra(campanha_id, camada);
