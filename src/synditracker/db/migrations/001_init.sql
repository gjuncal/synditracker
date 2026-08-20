-- SyndiTracker — schema inicial (M1)
-- Ordem das tabelas segue as dependências de FK para evitar qualquer ambiguidade
-- de resolução tardia do SQLite. Ver IMPLEMENTATION_PLAN.md §3.

-- ─────────── Proveniência ───────────
CREATE TABLE fonte (
  id              INTEGER PRIMARY KEY,
  slug            TEXT NOT NULL UNIQUE,
  url             TEXT NOT NULL,
  publisher       TEXT NOT NULL,
  idioma          TEXT NOT NULL,
  tier            INTEGER NOT NULL CHECK (tier BETWEEN 1 AND 5),
  nivel           TEXT CHECK (nivel IN ('internacional','regional','nacional','local')),
  pais            TEXT,
  cadencia_h      INTEGER NOT NULL DEFAULT 24,
  etag            TEXT,
  last_modified   TEXT,
  ultimo_fetch    TEXT,
  ativa           INTEGER NOT NULL DEFAULT 1
) STRICT;

-- ─────────── Atores e alvos ───────────
CREATE TABLE organizacao (
  id            INTEGER PRIMARY KEY,
  nome          TEXT NOT NULL,
  tipo          TEXT NOT NULL,
  nivel         TEXT NOT NULL CHECK (nivel IN ('internacional','regional','nacional','local')),
  pais          TEXT,
  filiacao_guf  TEXT,
  setores       TEXT NOT NULL DEFAULT '[]'
) STRICT;

CREATE TABLE organizacao_alias (
  organizacao_id INTEGER NOT NULL REFERENCES organizacao(id) ON DELETE CASCADE,
  alias          TEXT NOT NULL,
  idioma         TEXT,
  PRIMARY KEY (organizacao_id, alias)
) STRICT;

CREATE TABLE empresa (
  id                   INTEGER PRIMARY KEY,
  nome                 TEXT NOT NULL,
  grupo_corporativo_id INTEGER REFERENCES empresa(id),
  setores              TEXT NOT NULL DEFAULT '[]',
  paises_operacao      TEXT NOT NULL DEFAULT '[]'
) STRICT;

CREATE TABLE empresa_alias (
  empresa_id INTEGER NOT NULL REFERENCES empresa(id) ON DELETE CASCADE,
  alias      TEXT NOT NULL,
  PRIMARY KEY (empresa_id, alias)
) STRICT;

-- ─────────── Evento (≠ Documento) ───────────
CREATE TABLE evento (
  id                  INTEGER PRIMARY KEY,
  tipo_repertorio     TEXT NOT NULL,
  data_inicio         TEXT,
  data_fim            TEXT,
  escala              TEXT,
  status_verificacao  TEXT NOT NULL DEFAULT 'proposto'
                        CHECK (status_verificacao IN ('proposto','ratificado','rejeitado')),
  criado_em           TEXT NOT NULL,
  criado_por          TEXT NOT NULL
) STRICT;

CREATE TABLE evento_local (
  evento_id INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  pais      TEXT NOT NULL,
  cidade    TEXT NOT NULL DEFAULT '',
  local     TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (evento_id, pais, cidade, local)
) STRICT;

CREATE TABLE evento_ator (
  evento_id      INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  organizacao_id INTEGER NOT NULL REFERENCES organizacao(id),
  papel          TEXT,
  PRIMARY KEY (evento_id, organizacao_id)
) STRICT;

CREATE TABLE evento_alvo (
  evento_id  INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  empresa_id INTEGER NOT NULL REFERENCES empresa(id),
  PRIMARY KEY (evento_id, empresa_id)
) STRICT;

-- ─────────── Documento (proveniência; N documentos por Evento) ───────────
CREATE TABLE documento (
  id              INTEGER PRIMARY KEY,
  fonte_id        INTEGER NOT NULL REFERENCES fonte(id),
  url_canonica    TEXT NOT NULL,
  content_hash    TEXT NOT NULL,
  titulo          TEXT,
  texto           TEXT,
  html_bruto_path TEXT,
  data_pub        TEXT,
  idioma          TEXT,
  coletado_em     TEXT NOT NULL,
  tier0_passou    INTEGER,
  tier1_relevante INTEGER,
  tier1_confianca REAL,
  evento_id       INTEGER REFERENCES evento(id),
  UNIQUE (fonte_id, content_hash)
) STRICT;
CREATE INDEX idx_doc_hash    ON documento(content_hash);
CREATE INDEX idx_doc_evento  ON documento(evento_id);
CREATE INDEX idx_doc_estado  ON documento(tier0_passou, tier1_relevante);

-- Busca textual e fuzzy: tokenizer trigram cobre substring e nomes aproximados
CREATE VIRTUAL TABLE documento_fts USING fts5(
  titulo, texto, content='documento', content_rowid='id', tokenize='trigram'
);

CREATE TRIGGER documento_fts_ai AFTER INSERT ON documento BEGIN
  INSERT INTO documento_fts(rowid, titulo, texto) VALUES (new.id, new.titulo, new.texto);
END;

CREATE TRIGGER documento_fts_ad AFTER DELETE ON documento BEGIN
  INSERT INTO documento_fts(documento_fts, rowid, titulo, texto)
  VALUES ('delete', old.id, old.titulo, old.texto);
END;

CREATE TRIGGER documento_fts_au AFTER UPDATE ON documento BEGIN
  INSERT INTO documento_fts(documento_fts, rowid, titulo, texto)
  VALUES ('delete', old.id, old.titulo, old.texto);
  INSERT INTO documento_fts(rowid, titulo, texto) VALUES (new.id, new.titulo, new.texto);
END;

-- ─────────── Campanha (acima de Evento) ───────────
CREATE TABLE campanha (
  id                    INTEGER PRIMARY KEY,
  nome                  TEXT NOT NULL,
  alvo_empresa_id       INTEGER REFERENCES empresa(id),
  corpo_coordenador_id  INTEGER REFERENCES organizacao(id),
  e_transnacional       INTEGER,
  evidencia_coordenacao TEXT,
  status_verificacao    TEXT NOT NULL DEFAULT 'proposto'
                          CHECK (status_verificacao IN ('proposto','ratificado','rejeitado'))
) STRICT;

CREATE TABLE campanha_evento (
  campanha_id INTEGER NOT NULL REFERENCES campanha(id) ON DELETE CASCADE,
  evento_id   INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  ratificado  INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (campanha_id, evento_id)
) STRICT;

-- ─────────── Codificação (tabela de fatos, não coluna) ───────────
CREATE TABLE codificador (
  id     TEXT PRIMARY KEY,
  tipo   TEXT NOT NULL CHECK (tipo IN ('humano','llm')),
  rotulo TEXT NOT NULL
) STRICT;

CREATE TABLE codificacao (
  id              INTEGER PRIMARY KEY,
  evento_id       INTEGER REFERENCES evento(id) ON DELETE CASCADE,
  campanha_id     INTEGER REFERENCES campanha(id) ON DELETE CASCADE,
  camada          TEXT NOT NULL CHECK (camada IN ('A','B','C')),
  valor           TEXT NOT NULL,
  modo            TEXT CHECK (modo IN ('mobiliza','constroi','converte')),
  codificador_id  TEXT NOT NULL REFERENCES codificador(id),
  confianca       REAL,
  codebook_versao TEXT NOT NULL,
  criado_em       TEXT NOT NULL,
  CHECK ((camada IN ('A','B') AND evento_id   IS NOT NULL AND campanha_id IS NULL)
      OR (camada  = 'C'       AND campanha_id IS NOT NULL AND evento_id   IS NULL)),
  CHECK (camada <> 'B' OR modo IS NOT NULL)
) STRICT;
CREATE INDEX idx_cod_evento   ON codificacao(evento_id, camada);
CREATE INDEX idx_cod_campanha ON codificacao(campanha_id, camada);

CREATE TABLE codificacao_span (
  id             INTEGER PRIMARY KEY,
  codificacao_id INTEGER NOT NULL REFERENCES codificacao(id) ON DELETE CASCADE,
  documento_id   INTEGER NOT NULL REFERENCES documento(id),
  span_inicio    INTEGER NOT NULL,
  span_fim       INTEGER NOT NULL,
  citacao        TEXT
) STRICT;

-- ─────────── Operação e auditoria ───────────
CREATE TABLE run (
  id           INTEGER PRIMARY KEY,
  comando      TEXT NOT NULL,
  iniciado_em  TEXT NOT NULL,
  concluido_em TEXT,
  status       TEXT NOT NULL DEFAULT 'rodando',
  metricas     TEXT NOT NULL DEFAULT '{}'
) STRICT;

CREATE TABLE llm_call (
  id                INTEGER PRIMARY KEY,
  run_id            INTEGER REFERENCES run(id),
  tier              INTEGER NOT NULL,
  provider          TEXT NOT NULL,
  model             TEXT NOT NULL,
  prompt_versao     TEXT NOT NULL,
  documento_id      INTEGER REFERENCES documento(id),
  tokens_in         INTEGER,
  tokens_cache_read INTEGER,
  tokens_out        INTEGER,
  custo_usd         REAL,
  json_valido       INTEGER,
  latencia_ms       INTEGER,
  criado_em         TEXT NOT NULL
) STRICT;

CREATE TABLE embedding (
  documento_id INTEGER PRIMARY KEY REFERENCES documento(id) ON DELETE CASCADE,
  modelo       TEXT NOT NULL,
  dim          INTEGER NOT NULL,
  vetor        BLOB NOT NULL
) STRICT;

CREATE TABLE schema_version (
  versao      INTEGER PRIMARY KEY,
  aplicado_em TEXT NOT NULL
) STRICT;
