-- M1.2/M1.4: finalizador idempotente, tentativas rastreáveis e runs órfãs.
--
-- `run` já era o registro de cada estágio, mas uma queda deixava `status='rodando'`
-- para sempre. O heartbeat permite distinguir trabalho vivo de órfão; a relação de
-- retry preserva cada tentativa em vez de ressuscitar ou sobrescrever a anterior.

ALTER TABLE run ADD COLUMN heartbeat_em TEXT;
ALTER TABLE run ADD COLUMN ultimo_estagio TEXT;
ALTER TABLE run ADD COLUMN retry_de_run_id INTEGER REFERENCES run(id);
ALTER TABLE run ADD COLUMN tentativa INTEGER NOT NULL DEFAULT 1 CHECK (tentativa >= 1);

UPDATE run
SET heartbeat_em = COALESCE(concluido_em, iniciado_em),
    ultimo_estagio = CASE WHEN status = 'rodando' THEN 'iniciada' ELSE 'finalizada' END;

CREATE INDEX idx_run_heartbeat ON run(status, heartbeat_em);
CREATE INDEX idx_run_retry ON run(retry_de_run_id);

-- Instante próprio do fechamento das métricas. `concluida_em` é o fim da coleta;
-- este campo é o fim do pipeline e mantém duração estável quando o finalizador repete.
ALTER TABLE varredura ADD COLUMN metricas_finalizadas_em TEXT;

-- A 008 adicionou `estado_execucao` com default `rodando`; sem este backfill, uma
-- varredura histórica já concluída pareceria viva e nunca seria elegível ao fechamento.
UPDATE varredura
SET estado_execucao = CASE WHEN status = 'concluida' THEN 'concluida' ELSE 'erro' END,
    heartbeat_em = COALESCE(heartbeat_em, concluida_em, iniciada_em)
WHERE status <> 'rodando' AND estado_execucao = 'rodando';
