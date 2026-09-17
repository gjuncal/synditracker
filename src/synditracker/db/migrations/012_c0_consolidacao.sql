-- C0.3: diagnóstico por tentativa e reivindicação concorrente do Sorter.
--
-- A linha de diagnostico_varredura continua resumindo um alvo. Esta tabela filha
-- preserva cada provedor tentado na consulta, inclusive 429 seguido de fallback OK.
CREATE TABLE diagnostico_tentativa_provedor (
  id                 INTEGER PRIMARY KEY,
  diagnostico_id     INTEGER NOT NULL REFERENCES diagnostico_varredura(id)
                       ON DELETE CASCADE,
  ordem              INTEGER NOT NULL CHECK (ordem >= 1),
  provedor           TEXT NOT NULL,
  status             TEXT NOT NULL CHECK (status IN ('ok','429','erro')),
  suspenso_apos      INTEGER NOT NULL DEFAULT 0 CHECK (suspenso_apos IN (0,1)),
  UNIQUE (diagnostico_id, ordem)
) STRICT;
CREATE INDEX idx_diag_tentativa_provedor
  ON diagnostico_tentativa_provedor(provedor, status);

-- A reivindicação é curta e commitada antes da chamada de rede. Se a execução cair,
-- outra pode retomá-la quando a run deixar de estar ativa ou o TTL expirar.
ALTER TABLE documento ADD COLUMN sort_reivindicado_por_run_id INTEGER REFERENCES run(id);
ALTER TABLE documento ADD COLUMN sort_reivindicado_em TEXT;
CREATE INDEX idx_documento_sort_reivindicacao
  ON documento(tier1_relevante, varredura_id, sort_reivindicado_em);

-- Origem explícita evita inferir "criado" de uma relação documento-evento. Um evento
-- existente pode receber documento de outra varredura sem ter nascido nela.
ALTER TABLE evento ADD COLUMN varredura_origem_id INTEGER REFERENCES varredura(id);
CREATE INDEX idx_evento_varredura_origem ON evento(varredura_origem_id);

-- Campanha relacionada e campanha criada são universos diferentes. A origem só é
-- preenchida quando todos os eventos usados na criação pertencem à mesma varredura.
ALTER TABLE campanha ADD COLUMN varredura_origem_id INTEGER REFERENCES varredura(id);
CREATE INDEX idx_campanha_varredura_origem ON campanha(varredura_origem_id);

-- Mapeamento regional explícito do universo de países pesquisado pela configuração
-- atual. Códigos fora desta versão aparecem honestamente como `desconhecida`.
CREATE TABLE catalogo_regiao_pais (
  pais    TEXT PRIMARY KEY CHECK (length(pais) = 2 AND pais = upper(pais)),
  regiao  TEXT NOT NULL,
  versao  TEXT NOT NULL
) STRICT;
INSERT INTO catalogo_regiao_pais (pais, regiao, versao) VALUES
  ('AR', 'america_latina_caribe', 'synditracker-regioes-v1'),
  ('BD', 'asia_meridional',       'synditracker-regioes-v1'),
  ('BR', 'america_latina_caribe', 'synditracker-regioes-v1'),
  ('CO', 'america_latina_caribe', 'synditracker-regioes-v1'),
  ('DE', 'europa',                'synditracker-regioes-v1'),
  ('ES', 'europa',                'synditracker-regioes-v1'),
  ('FR', 'europa',                'synditracker-regioes-v1'),
  ('GB', 'europa',                'synditracker-regioes-v1'),
  ('ID', 'asia_sudeste',          'synditracker-regioes-v1'),
  ('IN', 'asia_meridional',       'synditracker-regioes-v1'),
  ('IT', 'europa',                'synditracker-regioes-v1'),
  ('JP', 'asia_oriental',         'synditracker-regioes-v1'),
  ('KE', 'africa_oriental',       'synditracker-regioes-v1'),
  ('KR', 'asia_oriental',         'synditracker-regioes-v1'),
  ('MX', 'america_latina_caribe', 'synditracker-regioes-v1'),
  ('NG', 'africa_ocidental',      'synditracker-regioes-v1'),
  ('PH', 'asia_sudeste',          'synditracker-regioes-v1'),
  ('PL', 'europa',                'synditracker-regioes-v1'),
  ('TH', 'asia_sudeste',          'synditracker-regioes-v1'),
  ('US', 'america_norte',         'synditracker-regioes-v1'),
  ('ZA', 'africa_austral',        'synditracker-regioes-v1');
CREATE INDEX idx_catalogo_regiao ON catalogo_regiao_pais(regiao, pais);

-- Estoque atual não é produção histórica. `novos_para_revisao` permanece o número
-- fotografado no primeiro fechamento final; este campo pode mudar após decisões.
ALTER TABLE varredura ADD COLUMN aguardando_revisao INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN campanhas_relacionadas INTEGER NOT NULL DEFAULT 0;
ALTER TABLE varredura ADD COLUMN tokens_cache_lidos INTEGER NOT NULL DEFAULT 0;

DROP VIEW v_varreduras;
CREATE VIEW v_varreduras AS
SELECT
  id, iniciada_em, concluida_em, status, estado_execucao, estado_metricas,
  ultimo_estagio, heartbeat_em, orcamento_fetches, fetches, chamadas_llm,
  tokens_economizados, tokens_cache_lidos, novos_para_revisao, aguardando_revisao,
  documentos_extraidos, documentos_classificados, eventos_criados,
  campanhas_criadas, campanhas_relacionadas, rejeicoes, custo_usd, duracao_ms
FROM varredura
ORDER BY iniciada_em DESC;

-- Categoria vigente, proveniência e confiança passam a compartilhar a mesma saída
-- versionada. A última chamada feita sobre algum documento do evento não é, por si,
-- a origem da categoria vigente.
DROP VIEW v_evento_catalogo;
DROP VIEW v_proveniencia_reconciliada;

CREATE VIEW v_evento_categoria_vigente AS
SELECT
  e.id AS evento_id,
  c.id AS codificacao_id,
  c.valor,
  cd.tipo AS codificador_tipo,
  c.confianca AS confianca_declarada,
  c.llm_call_id,
  c.prompt_versao,
  c.schema_versao,
  c.codebook_versao,
  l.provider,
  l.model,
  CASE WHEN l.id IS NULL THEN NULL ELSE l.provider || '/' || l.model END AS modelo_versao,
  CASE WHEN cv.id IS NULL THEN 0 ELSE 1 END AS calibracao_validada
FROM evento e
LEFT JOIN codificacao c ON c.id = (
  SELECT c2.id
  FROM codificacao c2
  JOIN codificador cd2 ON cd2.id = c2.codificador_id
  WHERE c2.evento_id = e.id AND c2.camada = 'A'
  ORDER BY (cd2.tipo = 'humano') DESC, c2.criado_em DESC, c2.id DESC
  LIMIT 1
)
LEFT JOIN codificador cd ON cd.id = c.codificador_id
LEFT JOIN llm_call l ON l.id = c.llm_call_id
LEFT JOIN calibracao_ativa ca
  ON ca.alvo = 'categoria_repertorio'
 AND ca.modelo_versao = l.provider || '/' || l.model
 AND ca.prompt_versao = c.prompt_versao
 AND ca.schema_versao = c.schema_versao
 AND ca.codebook_versao = c.codebook_versao
LEFT JOIN calibracao_versao cv ON cv.id = ca.calibracao_id AND cv.estado = 'aprovada';

CREATE VIEW v_proveniencia_reconciliada AS
SELECT
  e.id AS evento_id,
  CASE vc.codificador_tipo
    WHEN 'humano' THEN 'humano'
    WHEN 'llm' THEN 'maquina'
    ELSE 'legado'
  END AS proveniencia
FROM evento e
LEFT JOIN v_evento_categoria_vigente vc ON vc.evento_id = e.id;

CREATE VIEW v_evento_catalogo AS
SELECT
  e.id,
  COALESCE((SELECT d.titulo FROM documento d WHERE d.evento_id = e.id
            ORDER BY d.data_pub DESC, d.id DESC LIMIT 1), e.tipo_repertorio) AS titulo,
  (SELECT substr(d.texto, 1, 280) FROM documento d WHERE d.evento_id = e.id
   ORDER BY d.data_pub DESC, d.id DESC LIMIT 1) AS resumo,
  e.data_inicio, e.data_fim,
  CASE
    WHEN length(e.data_inicio) >= 10
      AND date(substr(e.data_inicio, 1, 10)) IS NOT NULL
      THEN substr(e.data_inicio, 1, 10)
    WHEN length(e.data_inicio) = 7
      AND date(e.data_inicio || '-01') IS NOT NULL
      THEN e.data_inicio || '-01'
    WHEN length(e.data_inicio) = 4
      AND date(e.data_inicio || '-01-01') IS NOT NULL
      THEN e.data_inicio || '-01-01'
  END AS data_intervalo_inicio,
  COALESCE(
    CASE
      WHEN length(e.data_fim) >= 10
        AND date(substr(e.data_fim, 1, 10)) IS NOT NULL
        THEN substr(e.data_fim, 1, 10)
      WHEN length(e.data_fim) = 7
        AND date(e.data_fim || '-01') IS NOT NULL
        THEN date(e.data_fim || '-01', '+1 month', '-1 day')
      WHEN length(e.data_fim) = 4
        AND date(e.data_fim || '-01-01') IS NOT NULL
        THEN e.data_fim || '-12-31'
    END,
    CASE
      WHEN length(e.data_inicio) >= 10
        AND date(substr(e.data_inicio, 1, 10)) IS NOT NULL
        THEN substr(e.data_inicio, 1, 10)
      WHEN length(e.data_inicio) = 7
        AND date(e.data_inicio || '-01') IS NOT NULL
        THEN date(e.data_inicio || '-01', '+1 month', '-1 day')
      WHEN length(e.data_inicio) = 4
        AND date(e.data_inicio || '-01-01') IS NOT NULL
        THEN e.data_inicio || '-12-31'
    END
  ) AS data_intervalo_fim,
  CASE
    WHEN length(e.data_inicio) >= 10
      AND date(substr(e.data_inicio, 1, 10)) IS NOT NULL THEN 'dia'
    WHEN length(e.data_inicio) = 7
      AND date(e.data_inicio || '-01') IS NOT NULL THEN 'mes'
    WHEN length(e.data_inicio) = 4
      AND date(e.data_inicio || '-01-01') IS NOT NULL THEN 'ano'
    ELSE 'desconhecida'
  END AS data_precisao,
  CASE
    WHEN e.data_inicio IS NULL THEN 1
    WHEN length(e.data_inicio) >= 10
      AND date(substr(e.data_inicio, 1, 10)) IS NOT NULL THEN 0
    WHEN length(e.data_inicio) = 7
      AND date(e.data_inicio || '-01') IS NOT NULL THEN 0
    WHEN length(e.data_inicio) = 4
      AND date(e.data_inicio || '-01-01') IS NOT NULL THEN 0
    ELSE 1
  END AS data_desconhecida,
  e.status_verificacao, p.proveniencia, e.rota AS rota_revisao,
  COALESCE(vc.valor, e.tipo_repertorio) AS categoria_efetiva,
  p.proveniencia AS origem_categoria,
  CASE WHEN vc.codificador_tipo = 'llm' THEN vc.confianca_declarada END AS confianca_bruta,
  CASE WHEN vc.codificador_tipo = 'llm' AND vc.calibracao_validada = 1
       THEN e.confianca_calibrada END AS confianca_calibrada,
  CASE WHEN vc.codificador_tipo = 'llm' AND vc.calibracao_validada = 0
       THEN e.confianca_calibrada END AS escore_roteamento,
  CASE
    WHEN vc.codificador_tipo <> 'llm' OR vc.codificador_tipo IS NULL THEN NULL
    WHEN vc.calibracao_validada = 1 AND e.confianca_calibrada IS NOT NULL
      THEN 'probabilidade_calibrada'
    WHEN e.confianca_calibrada IS NOT NULL THEN 'escore_roteamento_nao_calibrado'
    WHEN vc.confianca_declarada IS NOT NULL THEN 'confianca_declarada_modelo'
    ELSE NULL
  END AS confianca_tipo,
  (SELECT group_concat(pais, ', ') FROM (SELECT DISTINCT pais FROM evento_local
    WHERE evento_id = e.id ORDER BY pais)) AS paises,
  COALESCE((SELECT group_concat(regiao, ', ') FROM (
    SELECT DISTINCT COALESCE(rp.regiao, 'desconhecida') AS regiao
    FROM evento_local el
    LEFT JOIN catalogo_regiao_pais rp ON rp.pais = upper(el.pais)
    WHERE el.evento_id = e.id ORDER BY regiao)), 'desconhecida') AS regiao,
  (SELECT group_concat(nome, ', ') FROM (SELECT DISTINCT o.nome FROM evento_ator ea
    JOIN organizacao o ON o.id = ea.organizacao_id
    WHERE ea.evento_id = e.id ORDER BY o.nome)) AS atores,
  (SELECT group_concat(nome, ', ') FROM (SELECT DISTINCT emp.nome FROM evento_alvo ea
    JOIN empresa emp ON emp.id = ea.empresa_id
    WHERE ea.evento_id = e.id ORDER BY emp.nome)) AS alvo,
  COALESCE(a.setor, (SELECT group_concat(setores, ', ') FROM (
    SELECT DISTINCT emp.setores AS setores FROM evento_alvo ea
    JOIN empresa emp ON emp.id = ea.empresa_id WHERE ea.evento_id = e.id))) AS setor,
  (SELECT group_concat(idioma, ', ') FROM (SELECT DISTINCT d.idioma FROM documento d
    WHERE d.evento_id = e.id AND d.idioma IS NOT NULL ORDER BY d.idioma)) AS idiomas,
  (SELECT group_concat(slug, ', ') FROM (SELECT DISTINCT f.slug FROM documento d
    JOIN fonte f ON f.id = d.fonte_id WHERE d.evento_id = e.id ORDER BY f.slug)) AS fontes,
  (SELECT group_concat(dominio, ', ') FROM (
    SELECT DISTINCT COALESCE(NULLIF(d.dominio, ''), f.slug) AS dominio
    FROM documento d JOIN fonte f ON f.id = d.fonte_id
    WHERE d.evento_id = e.id ORDER BY dominio)) AS dominios,
  (SELECT COUNT(*) FROM documento d WHERE d.evento_id = e.id) AS n_documentos,
  (SELECT COUNT(DISTINCT d.fonte_id) FROM documento d WHERE d.evento_id = e.id) AS n_fontes,
  (SELECT COUNT(DISTINCT COALESCE(NULLIF(d.dominio, ''), f.slug))
   FROM documento d JOIN fonte f ON f.id = d.fonte_id
   WHERE d.evento_id = e.id) AS n_fontes_independentes,
  (SELECT COUNT(*) FROM codificacao_span cs JOIN codificacao c ON c.id = cs.codificacao_id
   WHERE c.evento_id = e.id) AS n_evidencias,
  (SELECT COUNT(*) FROM campanha_evento ce WHERE ce.evento_id = e.id) AS n_campanhas,
  (SELECT MIN(d.coletado_em) FROM documento d WHERE d.evento_id = e.id) AS data_ingestao,
  e.criado_em,
  (SELECT MAX(c.criado_em) FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
   WHERE c.evento_id = e.id AND cd.tipo = 'humano') AS ultima_revisao,
  CASE WHEN vc.codificador_tipo = 'llm' THEN vc.model END AS modelo,
  CASE WHEN vc.codificador_tipo = 'llm' THEN vc.prompt_versao END AS prompt_versao,
  vc.codebook_versao,
  CASE
    WHEN EXISTS (SELECT 1 FROM documento d WHERE d.evento_id = e.id
                 AND d.varredura_id IS NOT NULL)
     AND EXISTS (SELECT 1 FROM documento d WHERE d.evento_id = e.id
                 AND d.varredura_id IS NULL) THEN 'mista'
    WHEN EXISTS (SELECT 1 FROM documento d WHERE d.evento_id = e.id
                 AND d.varredura_id IS NOT NULL) THEN 'descoberta'
    ELSE 'rotina'
  END AS origem_coleta
FROM evento e
LEFT JOIN alvo a ON a.id = e.alvo_id
LEFT JOIN v_evento_categoria_vigente vc ON vc.evento_id = e.id
JOIN v_proveniencia_reconciliada p ON p.evento_id = e.id;

-- Pulso, Qualidade e seus exports passam a ler os mesmos eixos independentes do
-- catálogo. Status não é usado para adivinhar quem produziu a categoria.
DROP VIEW v_proveniencia;
CREATE VIEW v_proveniencia AS
SELECT
  ec.proveniencia,
  e.vertical_foco,
  ec.status_verificacao,
  COUNT(*) AS n
FROM v_evento_catalogo ec
JOIN evento e ON e.id = ec.id
GROUP BY ec.proveniencia, e.vertical_foco, ec.status_verificacao;

DROP VIEW v_evento_analitico;
CREATE VIEW v_evento_analitico AS
SELECT
  e.id,
  e.tipo_repertorio,
  e.data_inicio,
  e.status_verificacao,
  e.rota,
  e.vertical_foco,
  ec.confianca_calibrada,
  ec.escore_roteamento,
  ec.confianca_tipo,
  e.cluster_novidade_id,
  a.tipo AS alvo_tipo,
  a.setor AS alvo_setor,
  a.pais AS alvo_pais,
  a.empresa_id AS alvo_empresa_id,
  ec.categoria_efetiva AS repertorio_efetivo,
  ec.proveniencia AS repertorio_origem,
  ec.paises,
  (SELECT COUNT(DISTINCT el.pais) FROM evento_local el
   WHERE el.evento_id = e.id) AS n_paises,
  ec.n_documentos
FROM evento e
JOIN v_evento_catalogo ec ON ec.id = e.id
LEFT JOIN alvo a ON a.id = e.alvo_id;
