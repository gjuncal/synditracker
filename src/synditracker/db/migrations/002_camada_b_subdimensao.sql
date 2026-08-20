-- M0: granularidade híbrida da Camada B (codebook.yaml v0.1.0, confiabilidade.granularidade).
-- Recurso-base (codificacao.valor) continua sempre obrigatório; subdimensao é o
-- refinamento opcional. Sem CHECK contra o vocabulário do codebook aqui — a mesma
-- regra que já vale para `valor` (validado em coding/codebook.py na escrita, não no
-- schema do banco, porque o vocabulário muda por versão de codebook).
ALTER TABLE codificacao ADD COLUMN subdimensao TEXT;
