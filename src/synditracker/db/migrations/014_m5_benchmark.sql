-- M5: corpus e execuções de benchmark separados da produção.
--
-- O banco guarda hashes e metadados; não duplica texto bruto. Saídas de benchmark
-- nunca criam evento e só podem ser ligadas a itens do corpus congelado/versionado.

CREATE TABLE corpus_avaliacao (
  id                    INTEGER PRIMARY KEY,
  tipo                  TEXT NOT NULL CHECK (tipo IN ('classificacao','recuperacao')),
  nome                  TEXT NOT NULL,
  versao                TEXT NOT NULL,
  manifesto_hash        TEXT NOT NULL,
  congelado_em          TEXT,
  criado_em             TEXT NOT NULL,
  notas                 TEXT NOT NULL,
  UNIQUE (tipo, nome, versao, manifesto_hash)
) STRICT;

CREATE TABLE item_corpus_avaliacao (
  id                    INTEGER PRIMARY KEY,
  corpus_id             INTEGER NOT NULL REFERENCES corpus_avaliacao(id) ON DELETE CASCADE,
  chave                 TEXT NOT NULL,
  particao              TEXT NOT NULL CHECK
                          (particao IN ('ajuste','calibracao','teste','temporal','referencia')),
  familia_documental_id TEXT,
  evento_grupo_id       TEXT,
  campanha_grupo_id     TEXT,
  conteudo_hash         TEXT NOT NULL,
  rotulo_hash           TEXT NOT NULL,
  metadados             TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadados)),
  UNIQUE (corpus_id, chave)
) STRICT;
CREATE INDEX idx_item_corpus_particao ON item_corpus_avaliacao(corpus_id, particao);

CREATE TABLE execucao_avaliacao (
  id                    INTEGER PRIMARY KEY,
  corpus_id             INTEGER NOT NULL REFERENCES corpus_avaliacao(id),
  tarefa                TEXT NOT NULL,
  modelo_solicitado     TEXT NOT NULL,
  endpoint              TEXT NOT NULL,
  provider              TEXT NOT NULL,
  upstream_exigido      TEXT,
  prompt_versao         TEXT NOT NULL,
  prompt_hash           TEXT NOT NULL,
  schema_versao         TEXT NOT NULL,
  schema_hash           TEXT NOT NULL,
  codebook_versao       TEXT NOT NULL,
  codebook_hash         TEXT NOT NULL,
  parametros            TEXT NOT NULL CHECK (json_valid(parametros)),
  preco_versao          TEXT,
  orcamento             TEXT NOT NULL CHECK (json_valid(orcamento)),
  fallback_permitido    INTEGER NOT NULL DEFAULT 0 CHECK (fallback_permitido IN (0,1)),
  repeticao             INTEGER NOT NULL DEFAULT 1 CHECK (repeticao >= 1),
  status                TEXT NOT NULL DEFAULT 'rodando' CHECK
                          (status IN ('rodando','concluida','interrompida','cancelada')),
  iniciada_em           TEXT NOT NULL,
  concluida_em          TEXT,
  motivo_termino        TEXT,
  metricas              TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metricas)),
  UNIQUE (corpus_id, tarefa, modelo_solicitado, prompt_hash, schema_hash, repeticao)
) STRICT;

CREATE TABLE resposta_avaliacao (
  id                    INTEGER PRIMARY KEY,
  execucao_id           INTEGER NOT NULL REFERENCES execucao_avaliacao(id) ON DELETE CASCADE,
  item_id               INTEGER NOT NULL REFERENCES item_corpus_avaliacao(id),
  llm_call_id           INTEGER REFERENCES llm_call(id),
  status                TEXT NOT NULL CHECK
                          (status IN ('ok','abstencao','timeout','schema_invalido','erro')),
  provider_upstream     TEXT,
  modelo_resposta       TEXT,
  finish_reason         TEXT,
  tentativas            INTEGER NOT NULL DEFAULT 1 CHECK (tentativas >= 1),
  fallback_usado        INTEGER NOT NULL DEFAULT 0 CHECK (fallback_usado IN (0,1)),
  schema_valido         INTEGER CHECK (schema_valido IS NULL OR schema_valido IN (0,1)),
  saida_hash            TEXT,
  saida_referencia      TEXT,
  previsto              TEXT CHECK (previsto IS NULL OR json_valid(previsto)),
  esperado              TEXT CHECK (esperado IS NULL OR json_valid(esperado)),
  erro_tipo             TEXT,
  erro_mensagem         TEXT,
  tokens_in             INTEGER CHECK (tokens_in IS NULL OR tokens_in >= 0),
  tokens_cache_read     INTEGER CHECK (tokens_cache_read IS NULL OR tokens_cache_read >= 0),
  tokens_out            INTEGER CHECK (tokens_out IS NULL OR tokens_out >= 0),
  latencia_ms           INTEGER CHECK (latencia_ms IS NULL OR latencia_ms >= 0),
  custo_faturado_usd    REAL CHECK (custo_faturado_usd IS NULL OR custo_faturado_usd >= 0),
  custo_estimado_usd    REAL CHECK (custo_estimado_usd IS NULL OR custo_estimado_usd >= 0),
  custo_retries_usd     REAL CHECK (custo_retries_usd IS NULL OR custo_retries_usd >= 0),
  metricas              TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metricas)),
  criado_em             TEXT NOT NULL,
  UNIQUE (execucao_id, item_id),
  CHECK (saida_hash IS NOT NULL OR saida_referencia IS NOT NULL OR status <> 'ok')
) STRICT;
CREATE INDEX idx_resposta_avaliacao_status
  ON resposta_avaliacao(execucao_id, status, schema_valido, fallback_usado);

CREATE TRIGGER resposta_avaliacao_mesmo_corpus
BEFORE INSERT ON resposta_avaliacao
WHEN (SELECT corpus_id FROM execucao_avaliacao WHERE id = NEW.execucao_id)
     <> (SELECT corpus_id FROM item_corpus_avaliacao WHERE id = NEW.item_id)
BEGIN
  SELECT RAISE(ABORT, 'item e execução pertencem a corpus diferentes');
END;
