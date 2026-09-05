-- Marco 3: QA versionado, feedback taxonômico e calibração validada.
--
-- A tabela amostra_qa de 003 misturava sorteio, julgamento e estado atual, além de
-- impor UNIQUE(evento_id). Isso impedia reavaliar uma proposta em nova rodada e não
-- preservava a saída exata avaliada. O legado é importado sem inventar N_h/n_h.

-- Liga a codificação à chamada exata que a produziu. Linhas históricas permanecem
-- NULL: escolher retrospectivamente "a chamada mais próxima" inventaria proveniência.
ALTER TABLE codificacao ADD COLUMN llm_call_id INTEGER REFERENCES llm_call(id);
ALTER TABLE codificacao ADD COLUMN prompt_versao TEXT;
ALTER TABLE codificacao ADD COLUMN schema_versao TEXT;

ALTER TABLE amostra_qa RENAME TO amostra_qa_legado;

CREATE TABLE qa_rodada (
  id                       INTEGER PRIMARY KEY,
  tipo                     TEXT NOT NULL CHECK (tipo IN ('probabilistica','dirigida')),
  tarefa                   TEXT NOT NULL,
  populacao_definicao      TEXT NOT NULL,
  populacao_n              INTEGER NOT NULL CHECK (populacao_n >= 0),
  semente                  INTEGER,
  politica_versao          TEXT NOT NULL,
  tratamento_nao_resposta  TEXT NOT NULL,
  criada_em                TEXT NOT NULL,
  criada_por               TEXT NOT NULL,
  encerrada_em             TEXT,
  CHECK ((tipo = 'probabilistica' AND semente IS NOT NULL)
      OR (tipo = 'dirigida'))
) STRICT;

CREATE TABLE amostra_qa (
  id                        INTEGER PRIMARY KEY,
  rodada_id                 INTEGER NOT NULL REFERENCES qa_rodada(id) ON DELETE CASCADE,
  evento_id                 INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  proposta_codificacao_id   INTEGER REFERENCES codificacao(id),
  llm_call_id               INTEGER REFERENCES llm_call(id),
  estrato                   TEXT NOT NULL,
  populacao_estrato         INTEGER,
  tamanho_amostra_estrato   INTEGER,
  probabilidade_inclusao    REAL,
  peso                      REAL,
  criterios_dirigidos       TEXT NOT NULL DEFAULT '[]',
  proposta_valor            TEXT,
  proposta_confianca        REAL,
  idioma                    TEXT,
  regiao                    TEXT,
  fonte                     TEXT,
  modelo                    TEXT,
  prompt_versao             TEXT,
  schema_versao             TEXT,
  codebook_versao           TEXT,
  json_valido               INTEGER,
  sorteado_em               TEXT NOT NULL,
  atribuido_a               TEXT REFERENCES codificador(id),
  iniciado_em               TEXT,
  revisado_em               TEXT,
  estado                    TEXT NOT NULL DEFAULT 'pendente' CHECK (estado IN
                              ('pendente','em_revisao','julgado','nao_avaliavel',
                               'precisa_adjudicacao','adjudicado')),
  versao                    INTEGER NOT NULL DEFAULT 1 CHECK (versao >= 1),
  UNIQUE (rodada_id, evento_id),
  CHECK ((probabilidade_inclusao IS NULL AND peso IS NULL)
      OR (probabilidade_inclusao > 0 AND probabilidade_inclusao <= 1 AND peso > 0))
) STRICT;
CREATE INDEX idx_qa_rodada_estrato ON amostra_qa(rodada_id, estrato, estado);
CREATE INDEX idx_qa_fila ON amostra_qa(estado, atribuido_a, sorteado_em);

CREATE TABLE qa_julgamento (
  id                    INTEGER PRIMARY KEY,
  amostra_id            INTEGER NOT NULL REFERENCES amostra_qa(id) ON DELETE CASCADE,
  revisor_id            TEXT NOT NULL REFERENCES codificador(id),
  resultado             TEXT NOT NULL CHECK (resultado IN
                          ('correto','incorreto','parcial','abstencao','nao_avaliavel')),
  motivo_nao_resposta   TEXT CHECK (motivo_nao_resposta IS NULL OR motivo_nao_resposta IN
                          ('evidencia_insuficiente','idioma_nao_avaliavel',
                           'precisa_adjudicacao','outro')),
  valor_anterior        TEXT,
  valor_novo            TEXT,
  nota                  TEXT,
  codebook_versao       TEXT NOT NULL,
  criado_em             TEXT NOT NULL,
  duracao_segundos      INTEGER CHECK (duracao_segundos IS NULL OR duracao_segundos >= 0),
  versao_item           INTEGER NOT NULL,
  UNIQUE (amostra_id, revisor_id, versao_item)
) STRICT;
CREATE INDEX idx_qa_julgamento_item ON qa_julgamento(amostra_id, criado_em, id);

CREATE TABLE qa_adjudicacao (
  id                    INTEGER PRIMARY KEY,
  amostra_id            INTEGER NOT NULL UNIQUE REFERENCES amostra_qa(id) ON DELETE CASCADE,
  adjudicador_id         TEXT NOT NULL REFERENCES codificador(id),
  resultado             TEXT NOT NULL CHECK (resultado IN ('correto','incorreto','parcial')),
  valor_novo            TEXT,
  julgamentos_origem    TEXT NOT NULL,
  nota                  TEXT,
  codebook_versao       TEXT NOT NULL,
  criada_em             TEXT NOT NULL
) STRICT;

CREATE TABLE feedback_correcao (
  id                       INTEGER PRIMARY KEY,
  evento_id                INTEGER NOT NULL REFERENCES evento(id) ON DELETE CASCADE,
  amostra_id               INTEGER REFERENCES amostra_qa(id) ON DELETE SET NULL,
  julgamento_id            INTEGER REFERENCES qa_julgamento(id) ON DELETE SET NULL,
  proposta_codificacao_id  INTEGER REFERENCES codificacao(id),
  tarefa                    TEXT NOT NULL,
  tipo_erro                 TEXT NOT NULL CHECK (tipo_erro IN
                              ('nao_acao_sindical','categoria_errada','data_inicio_errada',
                               'data_fim_errada','pais_regiao_ausente_incorreto',
                               'ator_alvo_incorreto','evidencia_ausente','evidencia_fraca',
                               'evidencia_deslocada','documento_duplicado','evento_duplicado',
                               'evento_deveria_agregado','vinculo_campanha_correto',
                               'vinculo_campanha_incorreto','caso_ambiguo',
                               'codebook_insuficiente')),
  valor_anterior           TEXT,
  valor_novo               TEXT,
  autor_id                 TEXT NOT NULL REFERENCES codificador(id),
  criado_em                TEXT NOT NULL,
  modelo_versao            TEXT,
  prompt_versao            TEXT,
  schema_versao            TEXT,
  codebook_versao          TEXT NOT NULL
) STRICT;
CREATE INDEX idx_feedback_tipo ON feedback_correcao(tipo_erro, tarefa, criado_em);

-- Uma rodada única sinaliza claramente que os registros antigos não conheciam a
-- população nem a probabilidade de inclusão completa.
INSERT INTO qa_rodada
  (tipo, tarefa, populacao_definicao, populacao_n, semente, politica_versao,
   tratamento_nao_resposta, criada_em, criada_por, encerrada_em)
SELECT 'probabilistica', 'categoria_repertorio',
       '{"origem":"amostra_qa_legado","limitacao":"N_h e n_h indisponiveis"}',
       COUNT(*), 0, 'legado-003',
       'Somente respondidos; desenho histórico incompleto, não publicar IC global.',
       COALESCE(MIN(sorteado_em), CURRENT_TIMESTAMP), 'sistema:migracao-011', NULL
FROM amostra_qa_legado;

INSERT OR IGNORE INTO codificador (id, tipo, rotulo)
VALUES ('sistema:migracao-011', 'humano', 'Migração de QA legado');

INSERT INTO amostra_qa
  (id, rodada_id, evento_id, proposta_codificacao_id, estrato,
   probabilidade_inclusao, peso, proposta_valor, proposta_confianca,
   codebook_versao, sorteado_em, revisado_em, estado)
SELECT a.id, 1, a.evento_id,
       (SELECT c.id FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
        WHERE c.evento_id = a.evento_id AND c.camada = 'A' AND cd.tipo = 'llm'
        ORDER BY c.criado_em DESC, c.id DESC LIMIT 1),
       a.estrato,
       CASE WHEN a.peso > 0 THEN 1.0 / a.peso ELSE NULL END,
       CASE WHEN a.peso > 0 THEN a.peso ELSE NULL END,
       (SELECT c.valor FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
        WHERE c.evento_id = a.evento_id AND c.camada = 'A' AND cd.tipo = 'llm'
        ORDER BY c.criado_em DESC, c.id DESC LIMIT 1),
       (SELECT c.confianca FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
        WHERE c.evento_id = a.evento_id AND c.camada = 'A' AND cd.tipo = 'llm'
        ORDER BY c.criado_em DESC, c.id DESC LIMIT 1),
       (SELECT c.codebook_versao FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
        WHERE c.evento_id = a.evento_id AND c.camada = 'A' AND cd.tipo = 'llm'
        ORDER BY c.criado_em DESC, c.id DESC LIMIT 1),
       a.sorteado_em, a.revisado_em,
       CASE WHEN a.veredito IS NULL THEN 'pendente' ELSE 'julgado' END
FROM amostra_qa_legado a;

INSERT INTO qa_julgamento
  (amostra_id, revisor_id, resultado, valor_anterior, valor_novo, nota,
   codebook_versao, criado_em, versao_item)
SELECT n.id, 'sistema:migracao-011', a.veredito, n.proposta_valor,
       e.tipo_repertorio, a.nota, COALESCE(n.codebook_versao, 'desconhecida'),
       COALESCE(a.revisado_em, a.sorteado_em), 1
FROM amostra_qa_legado a
JOIN amostra_qa n ON n.id = a.id
JOIN evento e ON e.id = a.evento_id
WHERE a.veredito IS NOT NULL;

DROP TABLE amostra_qa_legado;

-- Artefatos de calibração passam a ser imutáveis. A ativação é um ponteiro separado
-- e só aceita uma versão aprovada em validação independente.
CREATE TABLE calibracao_versao (
  id                    INTEGER PRIMARY KEY,
  alvo                  TEXT NOT NULL,
  dataset_versao        TEXT NOT NULL,
  modelo_versao         TEXT NOT NULL,
  prompt_versao         TEXT NOT NULL,
  schema_versao         TEXT NOT NULL,
  codebook_versao       TEXT NOT NULL,
  xs                    TEXT NOT NULL,
  ys                    TEXT NOT NULL,
  n_treino              INTEGER NOT NULL,
  n_validacao           INTEGER NOT NULL,
  brier_bruto           REAL,
  brier_calibrado       REAL,
  ece_bruto             REAL,
  ece_calibrado         REAL,
  estado                TEXT NOT NULL CHECK (estado IN
                          ('aprovada','reprovada','legado_nao_validado')),
  criada_em             TEXT NOT NULL,
  UNIQUE (alvo, dataset_versao, modelo_versao, prompt_versao,
          schema_versao, codebook_versao)
) STRICT;

CREATE TABLE calibracao_ativa (
  alvo                  TEXT NOT NULL,
  modelo_versao         TEXT NOT NULL,
  prompt_versao         TEXT NOT NULL,
  schema_versao         TEXT NOT NULL,
  codebook_versao       TEXT NOT NULL,
  calibracao_id         INTEGER NOT NULL REFERENCES calibracao_versao(id),
  ativada_em            TEXT NOT NULL,
  PRIMARY KEY (alvo, modelo_versao, prompt_versao, schema_versao, codebook_versao)
) STRICT;

INSERT INTO calibracao_versao
  (alvo, dataset_versao, modelo_versao, prompt_versao, schema_versao,
   codebook_versao, xs, ys, n_treino, n_validacao, ece_calibrado, estado, criada_em)
SELECT alvo, 'legado-007-' || treinada_em, 'desconhecida', 'desconhecida',
       'desconhecida', 'desconhecida', xs, ys, n_treino, 0, ece,
       'legado_nao_validado', treinada_em
FROM calibracao;
