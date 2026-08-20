-- M9.1: views do dashboard de análise. DASHBOARD.md §4.
--
-- Toda tela lê estas views, nunca consulta espalhada em rota — senão a mesma métrica
-- passa a ter três definições ligeiramente diferentes. Regra de precedência gravada
-- aqui: codificação HUMANA ganha da de MÁQUINA quando ambas existem para o mesmo
-- evento/camada — deixar isso implícito na rota é como aparecem dois números
-- diferentes para a mesma coisa em duas telas.

CREATE VIEW v_evento_analitico AS
SELECT
  e.id,
  e.tipo_repertorio,
  e.data_inicio,
  e.status_verificacao,
  e.rota,
  e.vertical_foco,
  e.confianca_calibrada,
  e.cluster_novidade_id,
  a.tipo   AS alvo_tipo,
  a.setor  AS alvo_setor,
  a.pais   AS alvo_pais,
  a.empresa_id AS alvo_empresa_id,
  (
    SELECT c.valor FROM codificacao c
    JOIN codificador cd ON cd.id = c.codificador_id
    WHERE c.evento_id = e.id AND c.camada = 'A'
    ORDER BY (cd.tipo = 'humano') DESC, c.criado_em DESC
    LIMIT 1
  ) AS repertorio_efetivo,
  (
    SELECT cd.tipo FROM codificacao c
    JOIN codificador cd ON cd.id = c.codificador_id
    WHERE c.evento_id = e.id AND c.camada = 'A'
    ORDER BY (cd.tipo = 'humano') DESC, c.criado_em DESC
    LIMIT 1
  ) AS repertorio_origem,
  (
    SELECT group_concat(DISTINCT el.pais) FROM evento_local el WHERE el.evento_id = e.id
  ) AS paises,
  (
    SELECT COUNT(DISTINCT el.pais) FROM evento_local el WHERE el.evento_id = e.id
  ) AS n_paises,
  (
    SELECT COUNT(*) FROM documento d WHERE d.evento_id = e.id
  ) AS n_documentos
FROM evento e
LEFT JOIN alvo a ON a.id = e.alvo_id;

-- Proveniência agregada — a base do componente de rodapé obrigatório (DASHBOARD.md §2).
CREATE VIEW v_proveniencia AS
SELECT
  COALESCE(rota, 'humano') AS rota,
  vertical_foco,
  status_verificacao,
  COUNT(*) AS n
FROM evento
GROUP BY 1, 2, 3;

CREATE VIEW v_cobertura_idioma AS
SELECT
  f.idioma,
  COUNT(DISTINCT d.id) AS docs,
  COUNT(DISTINCT d.evento_id) AS eventos
FROM fonte f
LEFT JOIN documento d ON d.fonte_id = f.id
GROUP BY f.idioma;

CREATE VIEW v_cobertura_regiao AS
SELECT
  el.pais,
  COUNT(DISTINCT e.id) AS eventos
FROM evento e
JOIN evento_local el ON el.evento_id = e.id
GROUP BY el.pais;

-- Funil semanal por varredura (M2.6) — separado do funil de ingestão de rotina
-- (repo.funil_geral, que cobre Tier 1/2/3) porque a unidade de análise é a EXECUÇÃO,
-- não o documento acumulado.
CREATE VIEW v_varreduras AS
SELECT
  id,
  iniciada_em,
  concluida_em,
  status,
  orcamento_fetches,
  fetches,
  chamadas_llm,
  tokens_economizados,
  novos_para_revisao
FROM varredura
ORDER BY iniciada_em DESC;
