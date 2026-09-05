-- M2: contrato único do catálogo somente leitura. As views deliberadamente guardam
-- os valores agregados como texto: filtros e exports lêem a MESMA definição, e não
-- uma cópia parcial da lógica em cada rota.

CREATE INDEX idx_evento_catalogo_status_data ON evento(status_verificacao, data_inicio);
CREATE INDEX idx_evento_local_catalogo_pais ON evento_local(pais, evento_id);
CREATE INDEX idx_evento_ator_catalogo ON evento_ator(organizacao_id, evento_id);
CREATE INDEX idx_evento_alvo_catalogo ON evento_alvo(empresa_id, evento_id);
CREATE INDEX idx_documento_catalogo_fonte ON documento(fonte_id, evento_id);
CREATE INDEX idx_campanha_evento_catalogo ON campanha_evento(evento_id, campanha_id);

CREATE VIEW v_proveniencia_reconciliada AS
SELECT
  e.id AS evento_id,
  CASE
    WHEN EXISTS (
      SELECT 1 FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
      WHERE c.evento_id = e.id AND c.camada = 'A' AND cd.tipo = 'humano'
    ) THEN 'humano'
    WHEN e.rota = 'proposto' THEN 'maquina'
    WHEN e.rota = 'novidade' THEN 'novidade'
    ELSE 'legado'
  END AS proveniencia
FROM evento e;

CREATE VIEW v_evento_catalogo AS
SELECT
  e.id,
  COALESCE((SELECT d.titulo FROM documento d WHERE d.evento_id = e.id
            ORDER BY d.data_pub DESC, d.id DESC LIMIT 1), e.tipo_repertorio) AS titulo,
  (SELECT substr(d.texto, 1, 280) FROM documento d WHERE d.evento_id = e.id
   ORDER BY d.data_pub DESC, d.id DESC LIMIT 1) AS resumo,
  e.data_inicio, e.data_fim,
  CASE WHEN e.data_inicio IS NULL THEN 1 ELSE 0 END AS data_desconhecida,
  e.status_verificacao, p.proveniencia,
  COALESCE((SELECT c.valor FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
            WHERE c.evento_id = e.id AND c.camada = 'A'
            ORDER BY (cd.tipo = 'humano') DESC, c.criado_em DESC, c.id DESC LIMIT 1),
           e.tipo_repertorio) AS categoria_efetiva,
  COALESCE((SELECT cd.tipo FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
            WHERE c.evento_id = e.id AND c.camada = 'A'
            ORDER BY (cd.tipo = 'humano') DESC, c.criado_em DESC, c.id DESC LIMIT 1),
           CASE WHEN e.rota IS NULL THEN 'legado' ELSE 'evento' END) AS origem_categoria,
  (SELECT c.confianca FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
   WHERE c.evento_id = e.id AND c.camada = 'A' AND cd.tipo = 'llm'
   ORDER BY c.criado_em DESC, c.id DESC LIMIT 1) AS confianca_bruta,
  e.confianca_calibrada,
  (SELECT group_concat(pais, ', ') FROM (SELECT DISTINCT pais FROM evento_local
    WHERE evento_id = e.id ORDER BY pais)) AS paises,
  (SELECT group_concat(pais, ', ') FROM (SELECT DISTINCT pais FROM evento_local
    WHERE evento_id = e.id ORDER BY pais)) AS regiao,
  (SELECT group_concat(nome, ', ') FROM (SELECT DISTINCT o.nome FROM evento_ator ea
    JOIN organizacao o ON o.id = ea.organizacao_id WHERE ea.evento_id = e.id ORDER BY o.nome)) AS atores,
  (SELECT group_concat(nome, ', ') FROM (SELECT DISTINCT emp.nome FROM evento_alvo ea
    JOIN empresa emp ON emp.id = ea.empresa_id WHERE ea.evento_id = e.id ORDER BY emp.nome)) AS alvo,
  COALESCE(a.setor, (SELECT group_concat(setores, ', ') FROM (SELECT DISTINCT emp.setores AS setores
    FROM evento_alvo ea JOIN empresa emp ON emp.id = ea.empresa_id WHERE ea.evento_id = e.id))) AS setor,
  (SELECT group_concat(idioma, ', ') FROM (SELECT DISTINCT d.idioma FROM documento d
    WHERE d.evento_id = e.id AND d.idioma IS NOT NULL ORDER BY d.idioma)) AS idiomas,
  (SELECT group_concat(slug, ', ') FROM (SELECT DISTINCT f.slug FROM documento d
    JOIN fonte f ON f.id = d.fonte_id WHERE d.evento_id = e.id ORDER BY f.slug)) AS fontes,
  (SELECT group_concat(dominio, ', ') FROM (SELECT DISTINCT COALESCE(d.dominio, f.slug) AS dominio
    FROM documento d JOIN fonte f ON f.id = d.fonte_id WHERE d.evento_id = e.id ORDER BY dominio)) AS dominios,
  (SELECT COUNT(*) FROM documento d WHERE d.evento_id = e.id) AS n_documentos,
  (SELECT COUNT(DISTINCT d.fonte_id) FROM documento d WHERE d.evento_id = e.id) AS n_fontes,
  (SELECT COUNT(*) FROM codificacao_span cs JOIN codificacao c ON c.id = cs.codificacao_id
   WHERE c.evento_id = e.id) AS n_evidencias,
  (SELECT COUNT(*) FROM campanha_evento ce WHERE ce.evento_id = e.id) AS n_campanhas,
  (SELECT MIN(d.coletado_em) FROM documento d WHERE d.evento_id = e.id) AS data_ingestao,
  e.criado_em,
  (SELECT MAX(c.criado_em) FROM codificacao c JOIN codificador cd ON cd.id = c.codificador_id
   WHERE c.evento_id = e.id AND cd.tipo = 'humano') AS ultima_revisao,
  (SELECT c.model FROM llm_call c JOIN documento d ON d.id = c.documento_id
   WHERE d.evento_id = e.id ORDER BY c.criado_em DESC LIMIT 1) AS modelo,
  (SELECT c.prompt_versao FROM llm_call c JOIN documento d ON d.id = c.documento_id
   WHERE d.evento_id = e.id ORDER BY c.criado_em DESC LIMIT 1) AS prompt_versao,
  (SELECT c.codebook_versao FROM codificacao c WHERE c.evento_id = e.id
   ORDER BY c.criado_em DESC, c.id DESC LIMIT 1) AS codebook_versao,
  CASE WHEN EXISTS (SELECT 1 FROM documento d WHERE d.evento_id = e.id AND d.varredura_id IS NOT NULL)
       THEN 'descoberta' ELSE 'rotina' END AS origem_coleta
FROM evento e
LEFT JOIN alvo a ON a.id = e.alvo_id
JOIN v_proveniencia_reconciliada p ON p.evento_id = e.id;

CREATE VIEW v_campanha_catalogo AS
SELECT c.id, c.nome, c.status_verificacao, c.e_transnacional, c.evidencia_coordenacao,
  emp.nome AS alvo, org.nome AS coordenador,
  (SELECT COUNT(*) FROM campanha_evento ce WHERE ce.campanha_id = c.id) AS n_eventos,
  (SELECT group_concat(pais, ', ') FROM (SELECT DISTINCT el.pais FROM campanha_evento ce
   JOIN evento_local el ON el.evento_id = ce.evento_id WHERE ce.campanha_id = c.id ORDER BY el.pais)) AS paises,
  (SELECT MAX(e.criado_em) FROM campanha_evento ce JOIN evento e ON e.id = ce.evento_id
   WHERE ce.campanha_id = c.id) AS ultima_atividade
FROM campanha c LEFT JOIN empresa emp ON emp.id = c.alvo_empresa_id
LEFT JOIN organizacao org ON org.id = c.corpo_coordenador_id;

CREATE VIEW v_documento_catalogo AS
SELECT d.id, d.titulo, d.url_canonica, d.data_pub, d.coletado_em, d.idioma,
  COALESCE(d.dominio, f.slug) AS dominio, f.slug AS fonte, f.publisher,
  d.evento_id, d.tier0_passou, d.tier1_relevante, d.tier1_confianca,
  CASE WHEN d.varredura_id IS NULL THEN 'rotina' ELSE 'descoberta' END AS origem_coleta
FROM documento d JOIN fonte f ON f.id = d.fonte_id;

CREATE VIEW v_fonte_rendimento AS
SELECT f.id, f.slug, f.publisher, f.idioma, f.pais, f.nivel, f.ativa,
  COUNT(d.id) AS documentos,
  SUM(CASE WHEN d.tier0_passou = 1 THEN 1 ELSE 0 END) AS tier0_aprovados,
  SUM(CASE WHEN d.tier1_relevante = 1 THEN 1 ELSE 0 END) AS tier1_relevantes,
  COUNT(DISTINCT d.evento_id) AS eventos
FROM fonte f LEFT JOIN documento d ON d.fonte_id = f.id GROUP BY f.id;

CREATE VIEW v_cobertura_idioma_regiao AS
SELECT COALESCE(d.idioma, f.idioma) AS idioma, el.pais,
  COUNT(DISTINCT d.id) AS documentos, COUNT(DISTINCT e.id) AS eventos
FROM documento d JOIN fonte f ON f.id = d.fonte_id
LEFT JOIN evento e ON e.id = d.evento_id LEFT JOIN evento_local el ON el.evento_id = e.id
GROUP BY COALESCE(d.idioma, f.idioma), el.pais;
