-- M5.6-M5.8: shadow isolado, revisão humana e decisão auditável de promoção.

CREATE TABLE execucao_shadow (
  id                    INTEGER PRIMARY KEY,
  varredura_id          INTEGER NOT NULL REFERENCES varredura(id),
  tarefa                TEXT NOT NULL CHECK (tarefa IN ('sort')),
  candidato_id          TEXT NOT NULL,
  modelo_producao       TEXT NOT NULL,
  modelo_desafiante     TEXT NOT NULL,
  matriz_versao         TEXT NOT NULL,
  prompt_hash           TEXT NOT NULL,
  schema_hash           TEXT NOT NULL,
  codebook_hash         TEXT NOT NULL,
  parametros            TEXT NOT NULL CHECK (json_valid(parametros)),
  orcamento             TEXT NOT NULL CHECK (json_valid(orcamento)),
  populacao             INTEGER NOT NULL CHECK (populacao >= 0),
  selecionados          INTEGER NOT NULL CHECK (selecionados >= 0),
  probabilidade_inclusao REAL NOT NULL CHECK
                           (probabilidade_inclusao > 0 AND probabilidade_inclusao <= 1),
  semente               INTEGER NOT NULL,
  status                TEXT NOT NULL DEFAULT 'rodando' CHECK
                          (status IN ('rodando','concluida','interrompida','cancelada')),
  iniciada_em           TEXT NOT NULL,
  concluida_em          TEXT,
  motivo_termino        TEXT,
  metricas              TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metricas)),
  UNIQUE (varredura_id, tarefa, candidato_id, matriz_versao)
) STRICT;

CREATE TABLE resposta_shadow (
  id                    INTEGER PRIMARY KEY,
  execucao_id           INTEGER NOT NULL REFERENCES execucao_shadow(id) ON DELETE CASCADE,
  documento_id          INTEGER NOT NULL REFERENCES documento(id),
  status                TEXT NOT NULL CHECK
                          (status IN ('ok','timeout','schema_invalido','erro')),
  producao              TEXT CHECK (producao IS NULL OR json_valid(producao)),
  desafiante            TEXT CHECK (desafiante IS NULL OR json_valid(desafiante)),
  divergente            INTEGER NOT NULL CHECK (divergente IN (0,1)),
  provider_upstream     TEXT,
  modelo_resposta       TEXT,
  finish_reason         TEXT,
  tentativas            INTEGER NOT NULL DEFAULT 1 CHECK (tentativas >= 1),
  fallback_usado        INTEGER NOT NULL DEFAULT 0 CHECK (fallback_usado IN (0,1)),
  schema_valido         INTEGER CHECK (schema_valido IS NULL OR schema_valido IN (0,1)),
  saida_hash            TEXT,
  erro_tipo             TEXT,
  erro_mensagem         TEXT,
  tokens_in             INTEGER CHECK (tokens_in IS NULL OR tokens_in >= 0),
  tokens_cache_read     INTEGER CHECK (tokens_cache_read IS NULL OR tokens_cache_read >= 0),
  tokens_out            INTEGER CHECK (tokens_out IS NULL OR tokens_out >= 0),
  latencia_ms           INTEGER CHECK (latencia_ms IS NULL OR latencia_ms >= 0),
  custo_faturado_usd    REAL CHECK (custo_faturado_usd IS NULL OR custo_faturado_usd >= 0),
  custo_estimado_usd    REAL CHECK (custo_estimado_usd IS NULL OR custo_estimado_usd >= 0),
  custo_retries_usd     REAL CHECK (custo_retries_usd IS NULL OR custo_retries_usd >= 0),
  criado_em             TEXT NOT NULL,
  UNIQUE (execucao_id, documento_id)
) STRICT;
CREATE INDEX idx_resposta_shadow_revisao
  ON resposta_shadow(execucao_id, divergente, status);

CREATE TABLE revisao_shadow (
  id                    INTEGER PRIMARY KEY,
  resposta_id           INTEGER NOT NULL REFERENCES resposta_shadow(id) ON DELETE CASCADE,
  revisor               TEXT NOT NULL,
  veredito              TEXT NOT NULL CHECK
                          (veredito IN ('producao','desafiante','ambos_corretos',
                                       'ambos_incorretos','inconclusivo')),
  nota                  TEXT,
  criado_em             TEXT NOT NULL,
  UNIQUE (resposta_id, revisor)
) STRICT;

CREATE TABLE decisao_promocao_llm (
  id                    INTEGER PRIMARY KEY,
  politica_versao       TEXT NOT NULL,
  candidato_id          TEXT NOT NULL,
  tarefa                TEXT NOT NULL,
  resultado             TEXT NOT NULL CHECK
                          (resultado IN ('inconclusiva','manter_incumbent','aprovar_canario')),
  execucoes_incumbent   TEXT NOT NULL CHECK (json_valid(execucoes_incumbent)),
  execucoes_desafiante  TEXT NOT NULL CHECK (json_valid(execucoes_desafiante)),
  evidencia             TEXT NOT NULL CHECK (json_valid(evidencia)),
  roteamento_anterior   TEXT NOT NULL CHECK (json_valid(roteamento_anterior)),
  roteamento_proposto   TEXT NOT NULL CHECK (json_valid(roteamento_proposto)),
  criado_em             TEXT NOT NULL
) STRICT;
