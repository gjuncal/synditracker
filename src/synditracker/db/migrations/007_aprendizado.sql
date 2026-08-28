-- Passos 0-2 do laço de aprendizado com o revisor (sessão de 2026-08-27).
--
-- Não há passo de few-shot aqui, de propósito: injetar exemplo ratificado no prompt
-- exige partição gold/treino e canário, e nada disso existe ainda. O que esta migração
-- habilita é o que vem ANTES disso — saber qual instrumento produziu cada medida
-- (`prompt_versao`, que não muda schema), guardar o PORQUÊ de cada correção humana
-- (`codificacao.nota`), e transformar ratificação em calibração (`calibracao`).

-- ─────────── Passo 1: o porquê da correção ───────────
-- Sem isto, uma ratificação grava só `(texto → rótulo)`. O que ensina — e o que um
-- segundo codificador precisa para julgar a decisão — é a regra do codebook aplicada:
-- "corrigi para campanha_denuncia porque nenhum sindicato é nomeado, só ONGs".
-- Nullable e sem default: ratificação sem nota continua válida (é o backlog inteiro),
-- e NULL distingue "não escreveu" de "escreveu vazio". Mesmo papel de `amostra_qa.nota`.
ALTER TABLE codificacao ADD COLUMN nota TEXT;

-- ─────────── Passo 2: calibração treinada ───────────
-- `sort/calibration.py` existe desde o M2.7 e nunca teve onde persistir o resultado —
-- por isso `jobs/stages.py` chamava `aplicar_sem_calibracao()` (teto fixo de 0,85) em
-- toda execução, para sempre. Uma linha por alvo; treinar de novo SUBSTITUI (a
-- calibração é derivada, sempre reconstruível a partir de `codificacao`).
--
-- `xs`/`ys` como JSON e não pickle do sklearn: pickle quebra entre versões da
-- biblioteca e é execução arbitrária ao carregar (ver docstring de sort/calibration.py).
-- `n_treino` e `ece` são gravados junto porque uma calibração sem o tamanho e o erro
-- que a produziram não é auditável — e este número entra no roteamento automático.
CREATE TABLE calibracao (
  alvo        TEXT PRIMARY KEY,
  xs          TEXT NOT NULL,
  ys          TEXT NOT NULL,
  n_treino    INTEGER NOT NULL,
  ece         REAL NOT NULL,
  treinada_em TEXT NOT NULL
) STRICT;
