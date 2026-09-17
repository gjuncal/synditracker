# Consolidated release report for version 0.1.1

**Date:** 2026-09-17

**Scope:** C0 consolidation, measurable discovery (M4), evaluation infrastructure
(M5), hardening (M6), and a conservative revision of the categorization instrument.

## Documents that guided this release

- [`APPLICATION_IMPROVEMENT_PLAN.md`](APPLICATION_IMPROVEMENT_PLAN.md): diagnosis of
  consistency, observability, catalog behavior, QA, discovery, benchmarking, and
  operations.
- [`CATEGORIZATION_LITERATURE_ANALYSIS.md`](CATEGORIZATION_LITERATURE_ANALYSIS.md):
  cautious operationalization of Juncal (2024) and Framil Filho (2016), focusing on
  evidence, scale, actors, networks, resources, and trajectories.
- [`gold/README.md`](gold/README.md): limits of the current gold set, unit-of-analysis
  rules, and the need for human review of the first batch.
- [`C0_REPORT.md`](C0_REPORT.md), [`M4_REPORT.md`](M4_REPORT.md),
  [`M5_REPORT.md`](M5_REPORT.md), and [`M6_OPERATIONS.md`](M6_OPERATIONS.md): acceptance
  evidence and limitations for each delivered block.

The academic works support research questions and reading rules. They are not used to
fill information missing from a news item. Software delivery, empirical validation,
and methodological decisions remain separate.

## Delivered improvements

### C0 — operational truth and catalog

| Improvement | Implementation and effect |
|---|---|
| Coherent counts and universes | Events, documents, editorial sources, and campaigns no longer share implicit denominators; every card opens the set it actually counts. |
| Provenance and confidence | The current category identifies its source; raw, conservative, and calibrated confidence are separate quantities. |
| Read-only exploration | Filters, return navigation, ordering, pagination, and facets were reconciled; campaigns, documents without events, and sources enter the catalog without mutation routes. |
| Geography and dates | Regions use a versioned mapping; date filters use interval intersection and expose partial or unknown precision. |
| Telemetry and recovery | Provider attempts, retries, HTTP 429, backlog, and historical production are distinguishable; Sorter units are claimed and persisted atomically. |
| Baseline, export, and migrations | The baseline gained hashes and aggregate distributions; migrations and exports use consistent SQLite snapshots; textual CSV fields are protected against formula injection. |
| Scale and automated accessibility | The catalog passed the 10,000-event acceptance below 1 s warm p95; table and control semantics are tested. Empirical assistive-technology validation is still pending. |

Details: [`C0_REPORT.md`](C0_REPORT.md) and
[`012_c0_consolidacao.sql`](src/synditracker/db/migrations/012_c0_consolidacao.sql).

### M4 — measurable discovery

| Improvement | Implementation and effect |
|---|---|
| Separate budgets | Reservations, consumption, and release are atomic per sweep; fetch and LLM calls have explicit limits without turning budget exhaustion into irrelevance. |
| Persistent queue | Normalized URLs, multiple origins, leases, attempts, backoff, expiration, and resumption prevent silent loss or duplication. |
| Rejection audit | Limited excerpts, hashes, retention, and stratified sampling make losses estimable without calling the observed proportion global recall. |
| Coverage | Queries, dashboard views, and strata distinguish modality, language, region, and provider; new languages still require review by competent speakers. |
| Source lifecycle | Sources move through auditable states from candidate to active, degraded, or suspended, with access policy, origin, and reason. |
| Reversible linkage | Proposal and human decision are separate; merge and unmerge preserve IDs and document links. |
| Adaptive gate | Maturity is measured from real observations and QA; no bandit was enabled without sufficient evidence. |

Details: [`M4_REPORT.md`](M4_REPORT.md) and
[`013_m4_descoberta_mensuravel.sql`](src/synditracker/db/migrations/013_m4_descoberta_mensuravel.sql).

### M5 — LLM benchmark and routing

| Improvement | Implementation and effect |
|---|---|
| Separate protocols | Retrieval and classification have their own universes and metrics; errors and abstentions do not become true negatives. |
| Reproducible corpus | The manifest validates IDs, languages, labels, partitions, and dependent groups, preventing leakage between tuning, calibration, and test. |
| Versioned execution | Model, endpoint and upstream, prompts, schemas, codebook, parameters, retries, tokens, latency, validity, and cost are persisted. |
| Explicit matrix | Incumbent, challenger, and arbiter use a frozen endpoint and upstream; fallback is disabled to preserve comparability. |
| Runner and report | Benchmarking is a dry-run by default and requires `--executar` to spend; paired results cover quality, calibration, schema, evidence, latency, and cost. |
| Isolated shadow mode | The challenger receives a reproducible sample at the Sorter entry point; its failures and responses cannot change production. |
| Promotion gate | Three repetitions, four sweeps, human review, critical strata, cost, latency, and group bootstrap precede any canary; the old route is retained for rollback. |

The infrastructure does not claim that a model has won. A human corpus, paid benchmark,
shadow observation, and empirical decision remain pending. Details:
[`M5_REPORT.md`](M5_REPORT.md), [`gold/m5/`](gold/m5/),
[`014_m5_benchmark.sql`](src/synditracker/db/migrations/014_m5_benchmark.sql), and
[`015_m5_shadow_promocao.sql`](src/synditracker/db/migrations/015_m5_shadow_promocao.sql).

### M6 — privacy and local operation

| Improvement | Implementation and effect |
|---|---|
| Provider privacy and minimization | Provider allowlist, OpenRouter ZDR request, and removal of email, phone, and CPF before calls; telemetry excludes complete prompts and responses. |
| Safe collection | HTTP(S)-only fetching, private/loopback/link-local blocking, redirect revalidation, and a 10 MiB cap reduce SSRF and accidental consumption. |
| Local frontend | HTMX is vendored; CSP uses local resources and the UI rejects non-loopback binding. |
| Backup and recovery | `init` creates and validates a SQLite backup before migration; the runbook covers retention, restore, environment repair, and orphaned runs. |
| Windows launcher | The `.bat` detects an incomplete environment and recreates only `.venv`, preserving the database and local configuration. |

The app remains local. Remote publication requires authentication, roles, session-based
CSRF protection, auditing, and an export policy. Details:
[`M6_OPERATIONS.md`](M6_OPERATIONS.md).

### Categorization instrument 0.1.1

| Recommendation from the analysis | Implementation in this release |
|---|---|
| One instrument for both classifiers | Sorter and Tier 2 derive categories and schema from the same `codebook.yaml`; prompt, codebook, and schema identities are retained in provenance. |
| Use examples and explicit boundaries | Positive and negative examples enter the prompts. Rules distinguish intent from execution, coalition, cross-border solidarity, GFA, training, and campaign-level attributes. |
| Do not hide `outro` | `outro` requires a description of the act, stored as the model rationale. |
| Preserve institutional type | Extraction, gazetteers, and resolution distinguish unions, federations/confederations, centers, networks, NGOs/movements, and support organizations. |
| Give Layer C primary evidence | Layer C receives identified passages from campaign documents; the coordination heuristic is auxiliary context only. |
| Represent insufficiency and conflict | B/C support `presente`, `ausente_com_evidencia`, `nao_avaliavel`, and `evidencia_contraditoria`; an overall evaluation exists even without a positive category. |
| Preserve rationale and source | State, rationale, `documento_id`, quotation, and offsets are persisted and shown in review. |
| Preserve comparability | The 14 Layer A labels remain unchanged; older records retain version and provenance and are not recalculated automatically. |

The corresponding migration is
[`016_instrumento_categorizacao.sql`](src/synditracker/db/migrations/016_instrumento_categorizacao.sql).

## Deliberately deferred decisions

The first human evaluation batch is still under way. This release therefore does not
add `organizacao_de_base`, `formacao_sindical`, `pesquisa_intercambio`, `negociacao`, or
`protesto` as new labels. It also does not structure qualifiers, GFA stages,
representation, obstacles and outcomes, or resource-by-organization and scale. Those
changes would alter the instrument mid-evaluation and must be driven by observed pilot
errors, not theoretical plausibility alone.

If a batch began with 0.1.0 outputs, it must close as the 0.1.0 baseline. Version 0.1.1
outputs are compared separately by `prompt_versao`, `schema_versao`, and
`codebook_versao`.

## Release verification

- migrations 001–016 covered on new databases and upgrades;
- **854 tests passed** in the integrated suite, with three dependency warnings;
- **Ruff passed** across `src` and `tests`;
- **mypy passed** across 116 source files;
- an additional **37 actor and gazetteer tests passed** after the final type curation;
- `git diff --check` reported no whitespace error;
- no credential, database, backup, `.env`, or local data is included in the repository.

These results validate deterministic implementation. They do not replace human gold
review, language validation, a real benchmark, or longitudinal observation.
