# C0 completion report

**Date:** 2026-09-06 (America/Sao_Paulo)

**Reference:** plan 1.3; schema 12 (`012_c0_consolidacao.sql`)

## Outcome

C0 was implemented without redesigning earlier milestones:

- **C0.1:** distinct counts and explicit universes; campaigns related to the current
  slice; documents without events remain accessible; current-category provenance; raw,
  conservative, and calibrated confidence shown separately.
- **C0.2:** filters and return links preserve state; campaigns, documents, and sources
  are paginated; multivalue facets use equality; regions come from the versioned
  `synditracker-regioes-v1` mapping; dates use inclusive interval intersection and
  expose partial or unknown precision; tables and controls gained accessible semantics.
- **C0.3:** every provider attempt records the current query result, including suspension
  and HTTP 429; metrics distinguish historical production from current backlog, created
  from related campaigns, and cache tokens from estimated savings; the Sorter claims
  and persists each unit atomically.
- **C0.4:** the baseline is broader and identified; migrations are atomic and tested on
  new and upgraded databases; backup uses the SQLite API and validates restoration;
  CSV, JSON, and SVG use a read snapshot, metadata, and explicit limit; textual CSV
  fields are protected against formula injection.

## Verification

- `python -m pytest -q --basetemp ...`: **815 tests passed**. Three dependency warnings
  remained: Starlette and AnyIO deprecations plus a numeric warning already covered by
  the Krippendorff test.
- `ruff check src tests`: **no errors**.
- `mypy src`: **no errors across 103 files**.
- Regressions cover provider attribution, HTTP 429, injected failure, concurrent claims,
  migration and restoration, multivalue filters, pagination beyond 250 items, export
  equivalence, and formula-injection protection.

## Catalog load acceptance

- **Machine:** Windows 10.0.26200.9168; Intel Core i7-11800H; 15.8 GiB RAM; Python 3.12.9.
- **Dataset:** 10,000 events and 10,000 documents, 20 sources, four languages, four
  primary countries, and a second location in 10% of events.
- **Full page:** `/explorar?pais=BR&idioma=pt&por_pagina=25&ordenar=data&direcao=desc`.
- **Method:** one cold read and five warm reads; warm p95 is the maximum of those five
  samples. One isolated run observed 0.852, 0.777, 0.836, 0.809, 0.762, and 0.777 s.
  **Warm p95: 0.836 s**, below the 1 s target.
- **Plan:** `EXPLAIN QUERY PLAN` confirms country-index use
  (`idx_evento_local_catalogo_pais` or the equivalent unique index). The test fails if
  the plan loses the index or p95 reaches 1 s.

## Remaining limitations

- Automated inspection confirms labels, headers, lack of Explorer mutations, and
  navigation preservation. Manual tests with keyboard, screen reader, contrast, and
  real users are still required for empirical validation.
- The regional mapping explicitly covers the current search universe. Unmapped codes
  appear as `desconhecida` rather than receiving a silent inference.
- A snapshot guarantees internal consistency within each export. Reopening an exact
  historical screen later would require persisted snapshots, a separate extension.
- External integrations remain outside the deterministic suite. Acceptance does not
  claim availability of real providers or models absent from the local cache.
