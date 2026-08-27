-- Corrige v_cobertura_idioma (005_painel.sql): agrupava por `fonte.idioma` — o idioma
-- DECLARADO da fonte no cadastro — em vez de `documento.idioma`, o idioma DETECTADO por
-- documento. Fontes multilíngues (ex.: itf, cadastrada como idioma=en mas com itens
-- reais em de/pt) desapareciam da leitura: os documentos em outro idioma ficavam
-- contados sob o idioma nominal da fonte. É o oposto do que CLAUDE.md exige ("idioma da
-- fonte é campo obrigatório" / viés de cobertura deve ser documentado, não escondido) —
-- e LabourStart (27 idiomas) é multilíngue de propósito, então o problema só cresce em
-- escala.
DROP VIEW v_cobertura_idioma;

CREATE VIEW v_cobertura_idioma AS
SELECT
  d.idioma,
  COUNT(DISTINCT d.id) AS docs,
  COUNT(DISTINCT d.evento_id) AS eventos
FROM documento d
GROUP BY d.idioma;
