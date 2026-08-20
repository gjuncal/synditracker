-- M2.5-M2.7: descoberta global, scraper com memória, sorter.
-- IMPLEMENTACAO_DESCOBERTA.md §3.1. Uma migração para o lote inteiro de schema que os
-- três milestones compartilham — eles evoluem juntos e não há estado intermediário
-- consistente entre "só M2.5" e "M2.5+M2.6" que valha a pena versionar separado.
--
-- Ordem segue a mesma disciplina do 001_init.sql: dependências de FK primeiro, para
-- evitar ambiguidade de resolução tardia do SQLite.

-- ─────────── Fronteira: onde procurar (M2.6) ───────────
CREATE TABLE alvo_fronteira (
  id            INTEGER PRIMARY KEY,
  tipo          TEXT NOT NULL CHECK (tipo IN
                  ('dominio','padrao_caminho','consulta','link_a_explorar')),
  chave         TEXT NOT NULL UNIQUE,
  dominio       TEXT,
  idioma        TEXT,
  modalidade    TEXT NOT NULL CHECK (modalidade IN ('vertical','lateral','consulta')),
  alfa          REAL NOT NULL DEFAULT 1.0,
  beta          REAL NOT NULL DEFAULT 1.0,
  n_observacoes INTEGER NOT NULL DEFAULT 0,
  etag          TEXT,
  last_modified TEXT,
  ultimo_visto  TEXT,
  proximo_em    TEXT,
  backoff_ate   TEXT,
  ativo         INTEGER NOT NULL DEFAULT 1,
  criado_em     TEXT NOT NULL
) STRICT;
CREATE INDEX idx_fronteira_fila ON alvo_fronteira(ativo, proximo_em);

-- ─────────── Execução de varredura semanal (M2.6) — criada antes de `documento`
-- referenciá-la logo abaixo ───────────
CREATE TABLE varredura (
  id                  INTEGER PRIMARY KEY,
  run_id              INTEGER REFERENCES run(id),
  iniciada_em         TEXT NOT NULL,
  concluida_em        TEXT,
  orcamento_fetches   INTEGER NOT NULL,
  orcamento_llm       INTEGER NOT NULL,
  orcamento_revisao   INTEGER NOT NULL,
  fetches             INTEGER NOT NULL DEFAULT 0,
  chamadas_llm        INTEGER NOT NULL DEFAULT 0,
  tokens_economizados INTEGER NOT NULL DEFAULT 0,
  novos_para_revisao  INTEGER NOT NULL DEFAULT 0,
  status              TEXT NOT NULL DEFAULT 'rodando'
                        CHECK (status IN ('rodando','concluida','orcamento_esgotado','erro'))
) STRICT;

-- ─────────── Normalização de URL e proveniência de coleta (M2.5) ───────────
ALTER TABLE documento ADD COLUMN url_normalizada TEXT;
ALTER TABLE documento ADD COLUMN dominio         TEXT;
ALTER TABLE documento ADD COLUMN varredura_id    INTEGER REFERENCES varredura(id);
ALTER TABLE documento ADD COLUMN via_extracao    TEXT
  CHECK (via_extracao IS NULL OR via_extracao IN ('jsonld','meta','seletor','trafilatura','llm'));

-- Índice parcial: só passa a exigir unicidade a partir de quando a coluna é preenchida —
-- permite backfill incremental dos documentos existentes sem migração bloqueante.
CREATE UNIQUE INDEX idx_doc_urlnorm ON documento(fonte_id, url_normalizada)
  WHERE url_normalizada IS NOT NULL;
CREATE INDEX idx_doc_dominio ON documento(dominio);

ALTER TABLE fonte ADD COLUMN plano TEXT NOT NULL DEFAULT '{}';

-- ─────────── Alvo polimórfico: campanha/evento sem empresa única (M2.7) ───────────
-- PRECOLETA.md §6.2: greve geral, campanha legislativa (alvo = Estado), queixa à OIT
-- não têm empresa-alvo. `alvo_empresa_id`/`campanha.alvo_empresa_id` continuam existindo
-- (dados anteriores, e código do M6 que ainda não foi migrado para ler `alvo_id`).
CREATE TABLE alvo (
  id         INTEGER PRIMARY KEY,
  tipo       TEXT NOT NULL CHECK (tipo IN ('empresa','setor','estado','nenhum')),
  empresa_id INTEGER REFERENCES empresa(id),
  setor      TEXT,
  pais       TEXT,
  chave      TEXT NOT NULL UNIQUE,
  CHECK ((tipo='empresa' AND empresa_id IS NOT NULL)
      OR (tipo='setor'   AND setor      IS NOT NULL)
      OR (tipo='estado'  AND pais       IS NOT NULL)
      OR (tipo='nenhum'))
) STRICT;

-- ─────────── Novidade taxonômica — `outro` como instrumento (PRECOLETA.md §5.5) ───────────
-- Criada antes de `evento` referenciá-la logo abaixo.
CREATE TABLE cluster_novidade (
  id           INTEGER PRIMARY KEY,
  rotulo       TEXT,
  n_membros    INTEGER NOT NULL DEFAULT 0,
  primeira_vez TEXT NOT NULL,
  ultima_vez   TEXT NOT NULL,
  estado       TEXT NOT NULL DEFAULT 'aberto'
                 CHECK (estado IN ('aberto','em_revisao','virou_categoria','descartado'))
) STRICT;

ALTER TABLE evento   ADD COLUMN alvo_id INTEGER REFERENCES alvo(id);
ALTER TABLE campanha ADD COLUMN alvo_id INTEGER REFERENCES alvo(id);

-- ─────────── Sorter: confiança calibrada e roteamento (M2.7) ───────────
ALTER TABLE evento ADD COLUMN confianca_crua      REAL;
ALTER TABLE evento ADD COLUMN confianca_calibrada REAL;
ALTER TABLE evento ADD COLUMN rota TEXT
  CHECK (rota IS NULL OR rota IN ('humano','proposto','novidade','incerto'));
ALTER TABLE evento ADD COLUMN vertical_foco INTEGER NOT NULL DEFAULT 0;
ALTER TABLE evento ADD COLUMN cluster_novidade_id INTEGER REFERENCES cluster_novidade(id);

-- ─────────── Amostragem estratificada de QA (PRECOLETA.md §8) ───────────
CREATE TABLE amostra_qa (
  id          INTEGER PRIMARY KEY,
  evento_id   INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  estrato     TEXT NOT NULL,
  peso        REAL NOT NULL,
  sorteado_em TEXT NOT NULL,
  revisado_em TEXT,
  veredito    TEXT CHECK (veredito IS NULL OR veredito IN ('correto','incorreto','parcial')),
  nota        TEXT,
  UNIQUE (evento_id)
) STRICT;
CREATE INDEX idx_qa_estrato ON amostra_qa(estrato, veredito);
