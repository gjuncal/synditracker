# Detailed SyndiTracker application improvement plan

**Status:** in progress — M0–M4 and C0 implemented; M5.1–M5.8 infrastructure,
the M6 hardening foundation, and categorization instrument 0.1.1 implemented; human
validation, a real benchmark, and shadow observation remain pending

**Version:** 1.8 — English documentation consolidation

**Initial analysis date:** 2026-09-04

**Last revision:** 2026-09-18 (America/Sao_Paulo)

**Scope:** user experience, observability, read-only catalog, data quality, source
discovery, LLM evaluation, operational safety, and categorization quality

The milestone identifiers M0–M6 in this document belong to the September 2026
application-improvement program. They are not interchangeable with similarly named
milestones in older planning files.

## 1. Executive summary

SyndiTracker now has a functional technical foundation: reproducible baselines,
recoverable execution, observable collection, a read-only Explorer, QA sampling,
measurable discovery, an isolated LLM benchmark, and local-operation safeguards. The
0.1.1 instrument also corrected evidence handling and made both classification paths
use the same versioned codebook.

The remaining priority is empirical rather than architectural:

1. finish the first human-reviewed document batch without changing its labels midway;
2. use those reviews to measure category confusion, abstention, and evidence quality;
3. observe discovery queues, budgets, and rejection auditing during real sweeps;
4. build and freeze a representative multilingual positive/negative corpus;
5. compare candidate models in reproducible benchmark and shadow runs;
6. promote a model or expand the taxonomy only when the frozen gates pass.

Changing a model before retrieval, evidence, and review are measurable would not show
whether an apparent gain came from search coverage, classification, provider
variation, or chance. Likewise, publishing aggregates before provenance and
denominators reconcile would institutionalize misleading numbers. The plan therefore
keeps the architecture incremental and makes uncertainty visible.

## 2. Expected outcome

At completion, a user who does not know the pipeline should be able to:

- see how many events, campaigns, documents, and sources exist;
- distinguish machine-produced, human-reviewed, and legacy/unknown provenance;
- filter by category, status, period, place, language, and source;
- open an aggregate and trace it to the records and evidence that compose it;
- understand confidence, priority, evidence state, and review status;
- correct the system through a defined QA workflow;
- see where discovery searches, where it does not search, and why an attempt failed;
- compare models by quality, cost, latency, stability, and routing validity;
- reprocess or roll back a model change without rewriting historical outputs;
- operate locally without exposing the service or sending unnecessary sensitive text.

## 3. Reference diagnosis

### 3.1 Historical database snapshot

The original diagnostic conversation inspected one SQLite snapshot and observed:

| Measure | Historical value | Interpretation |
|---|---:|---|
| Documents | 156 | Collected records available for inspection |
| Events/actions | 12 | Primary analytical unit |
| Campaigns | 1 | Too little evidence to assess layer C broadly |
| Registered sources | 14 | Only five appeared active in that snapshot |
| Proposed events | 11 | Most had not been ratified |
| Ratified events | 1 | Insufficient human feedback |
| Events without a known date | 8 of 12 | Weak temporal quality |
| Documents per event | 1 in every case | No cross-source corroboration |
| English-language documents | 154 of 156 | Strong language concentration |
| Documents from the two largest domains | 134 of 156 | Strong source concentration |
| Frontier query targets | 486 | Large potential search space |
| Queries observed | 12 | Very limited effective coverage |
| QA samples | 0 | Machine error could not be measured |
| Calibration records | 0 | Confidence percentages were not calibrated probabilities |
| LLM calls | 35 | Too small a sample for model selection |

These are historical values, not current product counts. The expanded baseline added
in C0.4 must be run against a sanitized database before comparing periods.

### 3.2 Problems identified

1. The review queue was being mistaken for the stored catalog. An empty proposed-item
   queue does not mean an empty database.
2. The dashboard did not yet provide a complete, traceable catalog.
3. Null collection routes disappeared from provenance or were implicitly presented as
   human, even though null meant only “not recorded.”
4. Confidence and priority lacked sufficient semantics. Self-reported LLM confidence
   and ranking score are different measures.
5. Discovery telemetry ended before downstream document and event creation.
6. Recall could not be estimated because Tier 0 rejections were unavailable for audit
   and the original gold set contained only narrow positive examples.
7. The frontier did not yet learn from human outcomes, and too few arms had evidence
   to justify adaptation.
8. Languages and domains were heavily concentrated.
9. Human ratification existed without a complete sampling, error review, calibration,
   and reevaluation loop.
10. Every LLM task used the same route, which was simple but not demonstrably optimal
    for cost and quality.
11. Layer B and C silence could be forced into a label instead of represented as
    insufficient or contradictory evidence.
12. Two layer A classification paths had duplicated category definitions that could
    drift.

### 3.3 Implementation state

| Milestone | Delivered capability | Main evidence | Remaining empirical work |
|---|---|---|---|
| M0 | Baseline command, hashes, counters, and pre-migration backup | `baseline.py`, `cli.py`, `db/migrate.py`, [migration guide](MIGRATIONS.md) | Run the baseline on each relevant sanitized database |
| M1 | Explicit legacy provenance, partial/final metrics, finalizer, heartbeat, and linked retries | migrations 008/009, `db/repo.py`, `jobs/stages.py`, `jobs/pipeline.py` | Observe recovery and aggregates in routine operation |
| M1.5 | Clearer confidence/priority labels and glossary | review templates, source screens, Help | Validate comprehension with users |
| M2 | Read-only navigation, views, list/detail pages, filters, and CSV/JSON/SVG | migrations 010/012, `review/catalog.py`, `review/routes/explorar.py` | Keyboard, screen-reader, contrast, and user testing |
| C0 | Reconciled metrics, reliable navigation, factual diagnostics, atomic migration/restore | schema 12 and [C0 report](C0_REPORT.md) | Re-run acceptance on representative user data |
| M3 | Versioned QA rounds/judgments, sampling, feedback, dashboard, and calibration gate | migration 011, `sample/qa.py`, `sample/service.py` | Accumulate independent judgments; calibration remains gated |
| M4 | Budgets, queue, rejection audit, source lifecycle, reversible linkage, adaptive gate | schema 13 and [M4 report](M4_REPORT.md) | Real sweeps, language validation, and human pair labels |
| M5 | Corpus protocol, benchmark, shadow review, routing, and promotion gate | schemas 14/15 and [M5 report](M5_REPORT.md) | Human corpus, real runs, and empirical decision |
| M6 | Provider privacy controls, safe fetching, local frontend/CSP, loopback binding, and runbook | `llm/privacy.py`, `ingest/fetch.py`, `review/app.py`, [M6 operations](M6_OPERATIONS.md) | Authentication and roles before any remote publication |
| Instrument 0.1.1 | One codebook, boundary rules, actor types, and explicit/evidenced B/C states | schema 16 and [release report](RELEASE_0.1.1.md) | Finish the first batch before considering taxonomy expansion |

The integrated release verification reached schema 16 with **854 passing tests**,
Ruff clean, and strict mypy clean across 116 source files. The C0 load acceptance used
10,000 events and measured a warm p95 of 0.836 seconds. Those technical results do not
replace human validation.

## 4. Implementation principles

### 4.1 Truth before visualization

- Publish an indicator only when its universe and denominator are explicit.
- Require subtotals to equal a total only for mutually exclusive partitions.
  Multivalue facets such as countries and languages may legitimately overlap.
- Represent unknown values explicitly; never infer “human” from null provenance.
- Give every metric a definition, unit, time window, and update time.
- Keep action date and ingestion date separate.
- Keep classification provenance, collection route, and review status as separate axes.
- Keep document, editorial source, independent source, event, and campaign counts
  separate.

### 4.2 Catalog, queue, and analytics are different products

- The queue answers: “What needs a decision now?”
- The Explorer answers: “What exists in the database?”
- The dashboard answers: “What patterns do the data show?”
- No screen should quietly change records merely because the user is browsing.

### 4.3 Read-only by construction

- Explorer routes accept GET only and use read-oriented queries.
- Ratify, reject, edit, and reprocess actions remain in explicit review workflows.
- Exports use one consistent database snapshot.
- Any publication beyond loopback requires authentication, authorization, session
  CSRF protection, auditing, and an approved export policy.

### 4.4 Separate retrieval, processing, and review metrics

```mermaid
flowchart LR
    A[Queries and sources] --> B[Candidate URLs]
    B --> C[Fetch and extraction]
    C --> D[Tier 0 filter]
    D --> E[LLM classification]
    E --> F[Proposed event]
    F --> G[Human review]
    G --> H[QA, calibration, and prioritization]
    A -. telemetry .-> I[Coverage dashboard]
    C -. telemetry .-> I
    E -. telemetry .-> I
    G -. feedback .-> H
    H -. policy .-> A
    H -. routing .-> E
```

### 4.5 Incremental, reversible evolution

- Reuse FastAPI, Jinja, SQLite, SQL views, SVG, and HTMX.
- Avoid a SPA, warehouse, or distributed queue until measured volume requires one.
- Keep migrations additive where possible and compatible with existing databases.
- Preserve historical classifications with their instrument version.
- Introduce adaptive behavior only after its maturity gate passes.

## 5. Delivery sequence and implemented improvements

### M0 — baseline and change protection

**Goal:** establish a reproducible reference before changing data or schema.

- **M0.1 — reference snapshot:** the baseline command records database type, schema
  versions/hash, code revision, individual configuration and prompt hashes, counts,
  and aggregate QA/coverage distributions. It excludes research text, URLs, secrets,
  tokens, and personal paths.
- **M0.2 — technical gates:** the project uses `pytest`, Ruff, and strict mypy, with
  targeted regressions for provenance, sweep finalization, orphan recovery, action
  dates, and queue-versus-catalog behavior.
- **M0.3 — migration and rollback policy:** `init` creates a validated SQLite API
  snapshot before pending migrations. Migrations are forward-only; rollback restores
  the matching full backup with the earlier application version. Historical outputs
  are never destructively recalculated.

**Status:** implemented and consolidated in C0.4. See [MIGRATIONS.md](MIGRATIONS.md).

### M1 — operational truth

**Goal:** make the interface, database, and telemetry tell the same story.

- **M1.1 — provenance reconciliation:** legacy/unknown is explicit, null is not
  converted to human, current valid human correction takes precedence over a machine
  proposal, and provenance partitions reconcile independently from review status.
- **M1.2 — post-pipeline telemetry:** a finalizer computes LLM calls, documents,
  rejections, events, campaigns, cost, duration, and newly reviewable items after the
  pipeline finishes. Partial and final state are separate, and finalization is
  idempotent.
- **M1.3 — factual provider diagnostics:** each provider attempt stores the result for
  the current query, including suspension and HTTP 429. The UI no longer chooses a
  provider from unrelated accumulated successes.
- **M1.4 — orphan recovery:** heartbeats identify stale `rodando` executions; the old
  attempt becomes `interrompida`, and a retry creates a new linked run instead of
  reopening history.
- **M1.5 — interface language:** labels distinguish raw confidence, conservative
  confidence, calibrated probability, and priority score. Help text explains that
  “ratified” is a status, not a collection origin.

**Status:** implemented, with remaining user-comprehension validation.

### M2 — read-only database Explorer

**Goal:** let researchers inspect everything without mutating it.

- **M2.1 — navigation contract:** events, campaigns, documents, and sources have
  list/detail routes; filters, sorting, page, and return location survive navigation.
- **M2.2 — versioned SQL views:** catalog views expose current effective coding,
  explicit provenance, relevant dates, and separate entity counts.
- **M2.3 — faceted filters:** category, status, provenance, period, country, region,
  language, and source filters use exact multivalue membership and inclusive interval
  intersection.
- **M2.4 — counters and known unknowns:** partial dates, unknown dates, unmapped regions,
  absent text, and missing provenance remain visible instead of disappearing.
- **M2.5 — list and detail:** pages expose source passages and relationships, with
  pagination beyond the earlier 250-record ceiling.
- **M2.6 — coherent export:** CSV, JSON, and SVG use the same filter definitions and a
  single read snapshot; metadata and limits are explicit; spreadsheet formula
  injection is neutralized.
- **M2.7 — performance, accessibility, and security:** the 10,000-event load test
  enforces an indexed plan and a warm p95 below one second. Tables and controls have
  machine-checkable semantics. Empirical assistive-technology tests remain pending.

**Status:** implemented and consolidated under C0.

### C0 — consolidation after M0–M2

- **C0.1 — counters, provenance, confidence:** entity universes are distinct;
  campaigns honor the current slice; documents without events remain reachable; the
  current category has provenance; raw, conservative, and calibrated confidence are
  separate.
- **C0.2 — filters and breadth:** state-preserving return links, paginated campaigns,
  documents and sources, equality for multivalue facets, versioned geographic mapping,
  interval-aware dates, and accessible table/control semantics.
- **C0.3 — factual diagnostics and resumption:** current-attempt provider telemetry,
  separate historical production and current backlog, correct cache-token semantics,
  and atomic Sorter claim/persistence.
- **C0.4 — baseline, migrations, and integrated verification:** atomic migrations on
  new and upgraded databases, SQLite API backup and restore validation, snapshot-based
  exports, metadata/limits, and formula-injection protection.

**Status:** implemented. Detailed evidence is in [C0_REPORT.md](C0_REPORT.md).

### M3 — QA, feedback, and calibration

**Goal:** turn human review into measurable quality evidence without contaminating the
operational queue.

- **M3.0 — estimator correction:** weighted estimates operate on units and inclusion
  probabilities rather than treating stratum means as observations. Numeric
  regressions protect the formulas.
- **M3.1 — ratification versus QA:** operational approval and blinded quality judgment
  are separate records and purposes.
- **M3.2 — feedback taxonomy:** judgments are versioned and can record category,
  evidence, entity, duplicate/linkage, temporal, and insufficient-information errors.
- **M3.3 — stratified sampling:** probabilistic and directed rounds preserve strata,
  selection probability, seed, instrument versions, and reviewer/adjudication data.
- **M3.4 — actionable quality screen:** the dashboard shows denominator, sample state,
  pending work, disagreements, and drill-down rather than a context-free score.
- **M3.5 — calibration gate:** calibration requires at least 200 comparable training
  pairs and 50 independent validation pairs in the same declared scope. No threshold
  update occurs merely because the minimum count exists.
- **M3.6 — reviewer capacity:** backlog age, throughput, correction time, and usability
  determine whether additional collection is useful. Late feedback remains attributable
  to the original model/instrument version.

**Status:** infrastructure implemented; the first human batch is being evaluated.

### M4 — measurable source discovery

**Goal:** make discovery coverage, losses, cost, and review demand observable.

- **M4.1 — separate budgets:** per-sweep ledgers atomically reserve, consume, and
  release budget; tolerance, target fetch quotas, and stratified selection are
  explicit. LLM budget is reserved before a batch.
- **M4.2 — persistent candidate queue:** one normalized URL can retain multiple origins
  and additive primary attribution. Leases, attempts, exponential retry, 14-day
  expiration, and pending resumption are explicit. Budget exhaustion is not a
  relevance rejection.
- **M4.3 — rejection audit:** capped excerpts, hashes, retention/redaction, stratified
  probabilistic sampling, and weighted estimation make losses inspectable. Relevance
  within a rejection sample is not mislabeled as recall without an external
  denominator.
- **M4.4 — language and regional coverage:** entry queries and coverage views were
  added for Arabic, Hindi, Bengali, Indonesian, and Chinese, alongside language,
  region, provider, and modality views. Competent-speaker review is still required.
- **M4.5 — source lifecycle:** `candidata → em_teste → aprovada → ativa →
  degradada/suspensa`, with access policy, origin, region, type, operational metrics,
  and mandatory suspension reason.
- **M4.6 — corroboration and reversible linkage:** machine proposals and human
  decisions are separate. Transactional merge/unmerge preserves IDs and prior document
  links. Explorer distinguishes editorial-source and independent-source counts.
- **M4.7 — adaptive gate:** maturity depends on real sweeps, origins with feedback,
  and QA. No bandit is enabled while the frontier lacks sufficient evidence.

**Status:** software implemented; required observations are listed in
[M4_REPORT.md](M4_REPORT.md).

### M5 — LLM benchmark and routing

**Goal:** compare and route models with reproducible, independent evidence.

- **M5.1 — separate retrieval and classification benchmarks:** retrieval uses a frozen
  universe and stratifies by age; classification uses TP/FP/TN/FN, while abstentions
  and call errors remain outside TN.
- **M5.2 — representative corpus:** a strict manifest records partitions, event,
  campaign, and document-family groups, language, source, raw/summary origin, positive
  and negative labels, evidence sufficiency, duplicates/translations, reviewers, and
  adjudication. The loader blocks split leakage and creates a reproducible hash.
- **M5.3 — versioned runs:** schema 14 isolates corpus, item, run, and response data.
  Endpoint, requested/returned model, upstream, hashes, parameters, retries, validity,
  output reference, tokens, latency, and cost are stored explicitly.
- **M5.4 — frozen candidate matrix:** V4 Flash is the incumbent, GLM Flash the
  challenger, and V4 Pro the arbiter in the initial versioned matrix. Endpoint,
  upstream, fallback prohibition, availability check, price, and price date are part
  of the contract and must be revalidated on test day.
- **M5.5 — reproducible runner:** fixed hashes, document and cost limits, incremental
  results, paired comparison, and separate timeout/schema/routing failures. Reports
  cover precision, recall, F1, Brier, ECE, category macro-F1, field accuracy, evidence
  support, schema validity, p50/p95, and cost.
- **M5.6 — isolated shadow:** a challenger sees the same Sorter entry point, including
  incumbent rejections, without altering production. Sampling, inclusion probability,
  budget, disagreements, agreements, and human review are versioned.
- **M5.7 — per-tier routing:** the frozen policy retains the low-cost route by default,
  sends bounded low-confidence/disagreement/schema-retry cases to an arbiter, and
  preserves novelty for humans. The policy is inert until approved.
- **M5.8 — promotion gate:** frozen margins, strata, cost, latency, and group-paired
  bootstrap; three comparable repetitions; four shadow sweeps; human review; and
  frozen-stratum coverage. Approval authorizes only a canary and records rollback.

**Status:** infrastructure implemented with no paid implementation-time calls. The
empty manifest correctly reports every empirical gate as pending. See
[M5_REPORT.md](M5_REPORT.md) and [gold/m5/README.md](gold/m5/README.md).

### M6 — hardening, privacy, and local operation

**Goal:** make local operation safe and recoverable without claiming remote-service
security.

- **M6.1 — provider privacy:** supported providers are allowlisted; OpenRouter calls
  request zero data retention; email, phone, and CPF patterns are removed from context;
  telemetry stores operational metadata, not full prompts/responses. This minimum
  control is not permission to send sensitive content.
- **M6.2 — frontend dependencies:** HTMX is vendored and integrity-documented; CSP
  allows local resources only, so the basic interface does not depend on a CDN.
- **M6.3 — publication boundary:** the app binds to loopback only and rejects remote
  exposure as an operating mode. Authentication, roles, session CSRF, audit, and
  export policy are prerequisites for revisiting that boundary.
- **M6.4 — runbooks:** privacy, collection, backup, restore, retention, environment,
  orphan recovery, benchmark isolation, and incident constraints are documented.
- **M6.5 — recovery and data safety:** safe HTTP(S) fetching rejects private,
  loopback, and link-local destinations, revalidates redirects, and limits responses
  to 10 MiB. SQLite backup includes WAL state; daily/monthly external retention and
  quarterly restore rehearsal have explicit RPO/RTO targets.

**Status:** local hardening implemented. See [M6_OPERATIONS.md](M6_OPERATIONS.md).

### Categorization instrument 0.1.1

**Goal:** improve classification immediately without changing the layer A answer key
during the first evaluation batch.

- One versioned YAML codebook now generates both the Sorter and Tier 2 category
  contract, eliminating duplicated enumerations.
- Positive examples, negative examples, and boundary rules are shared by both paths.
- Institutional actor type survives extraction and entity resolution.
- Layer B and C use explicit states for present, absent with evidence, not assessable,
  and contradictory evidence.
- Layer C receives identified source passages instead of only heuristic campaign
  context.
- Rationales and evidence references are persisted even when no positive category is
  emitted, preventing endless reprocessing and forced absence.
- Migration 016 is additive: old codings retain their original version and are not
  silently recalculated.
- Candidate additions—organizing, training, research/information exchange,
  negotiation, protest, qualifiers, GFA stages, outcomes, and organization-specific
  resource relationships—remain deferred until the pilot provides evidence.

**Status:** implemented. Rationale and scope are in
[CATEGORIZATION_LITERATURE_ANALYSIS.md](CATEGORIZATION_LITERATURE_ANALYSIS.md); exact
delivery mapping is in [RELEASE_0.1.1.md](RELEASE_0.1.1.md).

## 6. Remaining backlog in reviewable deliveries

1. **Complete and adjudicate the first batch.** Keep its baseline labels stable,
   record disagreements, and separate data errors from model errors.
2. **Run the M3 evidence cycle.** Measure organization-action recall, category
   confusion, false coordination, abstention, evidence support, reviewer time, and
   agreement by dimension.
3. **Run real M4 sweeps.** Observe queue age, loss, coverage, cost, source lifecycle,
   and budget behavior; validate ar/hi/bn/id/zh terms with competent speakers.
4. **Label linkage pairs/groups.** Measure false merge and false split before using
   linkage scores as quality evidence.
5. **Build the M5 pilot corpus.** At least 200 documents, six languages, positive and
   negative cases, multiple source types, raw pipeline text, double coding, dependency
   groups, and a later temporal window.
6. **Freeze the corpus and current model matrix.** Recheck endpoints, provider policy,
   fallback behavior, prices, and availability on the execution date.
7. **Run three paired benchmark repetitions and four shadow sweeps.** Review all
   disagreements plus the required agreement sample.
8. **Decide by gate.** Retain the incumbent unless quality, stability, latency, cost,
   routing, coverage, and human-review criteria all pass. A pass authorizes a canary,
   not an immediate full switch.
9. **Pilot taxonomy additions.** Only after batch analysis, decide which candidate
   categories and relational fields earn a new instrument version.
10. **Perform manual accessibility and recovery exercises.** Keyboard, screen reader,
    contrast, real-user comprehension, external backup, and timed restore.

## 7. Test strategy

### 7.1 Test pyramid

- **Unit:** normalization, state transitions, evidence rules, budget arithmetic,
  weighting, calibration, privacy redaction, and schema generation.
- **Integration:** migrations, repositories, queues, claims, retries, views, exports,
  benchmark/shadow isolation, and provider-response handling.
- **Contract:** prompt/schema/codebook agreement; CLI dry-run safety; routing and
  fallback constraints; HTTP method and loopback restrictions.
- **End to end:** launcher/first-run path, one routine collection cycle, one discovery
  dry run, review flow, Explorer drill-down/export, and backup/restore rehearsal.
- **Human:** label adjudication, source-language validation, accessibility, and
  comprehension.

### 7.2 Mandatory regression cases

- totals reconcile for mutually exclusive provenance and status partitions;
- multivalue filters use membership, not substring matching;
- unknown/partial dates and regions remain visible;
- documents without events are accessible;
- one failed provider attempt cannot inherit another attempt's success;
- HTTP 429 remains distinct from generic failure and respects backoff;
- retries do not duplicate counters, budget, queue claims, or events;
- a stale run is interrupted and linked to a new retry;
- migration failure leaves the previous database intact and a backup restorable;
- export matches the visible filters and neutralizes spreadsheet formulas;
- rejected discovery items can enter the audit sample;
- merge and unmerge preserve IDs and prior links;
- split leakage by event, campaign, or document family is rejected;
- benchmark/shadow output cannot update production classifications;
- provider routing divergence is recorded as failure, not silently accepted;
- layer B/C insufficient evidence does not become a positive or negative fact;
- both layer A paths derive their categories from the same codebook version;
- untrusted collected text never becomes an instruction to tools or code.

### 7.3 Merge gates

```text
pytest -q
ruff check src tests
mypy src
```

A release must also pass migration-from-empty, migration-from-prior-version,
restore validation, secret scan, documentation-link validation, and a review of
versioned data/configuration changes. Empirical claims require their relevant human
or live-run evidence in addition to the deterministic suite.

## 8. Product success metrics

### Transparency

- 100% of published aggregates declare entity, denominator, time basis, and unknowns.
- Provenance and status partitions reconcile within their declared universes.
- Every classification is traceable to instrument, model/route, rationale, and source
  evidence where the task supports evidence.

### Usability

- A user can distinguish an empty queue from an empty catalog.
- Filter state survives drill-down and return navigation.
- Core catalog pages remain under the one-second warm p95 target at the accepted scale.
- Human tests confirm keyboard, screen-reader, contrast, and terminology usability.

### Discovery

- Coverage and loss are visible by language, region, provider, modality, and source
  lifecycle state.
- Queue age, retries, budget use, and rejection-audit inclusion are measurable.
- No recall or false-negative claim is made without a defensible external denominator.

### AI quality

- Schema validity, task metrics, evidence support, latency, cost, and run variance are
  reported separately.
- Human disagreement and correction time are measured, not inferred.
- Calibration is reported only on independent, comparable validation data.
- Model promotion requires benchmark, shadow, human review, and rollback readiness.

## 9. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Small or unrepresentative human batch | Keep claims scoped; expand by planned strata; do not relabel the baseline mid-run |
| Leakage across documents from one case | Group by event, campaign, and document family before splitting |
| English/domain concentration | Use explicit corpus floors and speaker-validated discovery terms |
| LLM/provider variance | Paired repeated runs, frozen settings, returned-model/upstream checks, and no fallback |
| Confidence presented as probability | Separate raw, conservative, and calibrated measures; gate calibration |
| Queue overload | Measure capacity, age, and correction time; collection does not outrank reviewability |
| False coordination/transnationality | Require relationship evidence and human ratification; treat multi-country occurrence as geography only |
| Gold-set errors | Preserve notes, adjudicate independently, and version any correction |
| Taxonomy churn | Pilot additions first; preserve old records with their instrument version |
| Destructive migration or incomplete file copy | Validated SQLite backup, atomic migration, full restore rehearsal, no ad hoc WAL copy |
| SSRF or oversized downloads | Resolve/revalidate every hop, block non-public addresses, restrict schemes, cap body size |
| Sensitive provider input | Minimize context, redact common identifiers, allowlist providers, request ZDR, keep operation local |
| Accidental remote exposure | Loopback-only binding; authentication/authorization gate before redesign |
| Misleading benchmark winner | Frozen corpus/policy, paired metrics, human review, cost/latency limits, canary-only approval |

## 10. Model and routing policy

Model choice is a measured application decision, not a development preference.

- Use the existing low-cost route until an approved M5 gate says otherwise.
- Do not infer model quality from a provider leaderboard, one run, or JSON validity.
- Compare on identical frozen items, prompt, schema, codebook, parameters, endpoint,
  upstream, and no-fallback policy.
- Record the model and upstream actually returned, not only what was requested.
- Route to an arbiter only for bounded cases specified in the frozen policy.
- Preserve genuine novelty and insufficient evidence for humans instead of forcing a
  known label.
- Revalidate prices and data policy on the execution date; dated configuration is not
  a timeless fact.

## 11. Indicative sequence

| Phase | Work | Exit condition |
|---|---|---|
| A | Finish first batch and adjudicate | Stable, versioned judgments and error analysis |
| B | Observe M3/M4 in real operation | Review capacity, discovery losses, coverage, and linkage evidence measured |
| C | Build and freeze M5 corpus | Dependency-safe partitions and protocol review complete |
| D | Benchmark and shadow | Three paired repetitions, four sweeps, and human review complete |
| E | Canary decision | Promotion gate approved or incumbent explicitly retained |
| F | Instrument revision | Pilot supports defined categories/relations and migration plan |
| G | Manual operational acceptance | Accessibility and backup/restore exercises documented |

Dates should follow evidence availability rather than creating pressure to waive a
gate. M0–M6 software work is already delivered; the sequence above is the remaining
research and operational validation.

## 12. Global completion criteria

This improvement program is complete only when:

1. catalog, queue, and analytics have consistent, documented universes;
2. provenance, unknowns, confidence, and evidence states are explicit;
3. migrations and recovery are rehearsed against a representative copy;
4. the first batch and subsequent corpus have human ratification/adjudication;
5. discovery coverage and losses have real observations;
6. linkage error has human-labeled measurement;
7. model choice has repeated paired benchmark and shadow evidence;
8. any routing change has an approved, reversible canary;
9. any taxonomy expansion has pilot evidence and a new version;
10. accessibility and local-operation safeguards have manual acceptance.

Passing the software suite proves implementation behavior; it does not prove research
validity, production coverage, or superiority of a model.

## 13. Internal references

- [README.md](README.md) — product architecture, installation, and operation
- [C0_REPORT.md](C0_REPORT.md) — M0–M2 consolidation and load acceptance
- [M4_REPORT.md](M4_REPORT.md) — measurable discovery delivery
- [M5_REPORT.md](M5_REPORT.md) — benchmark, shadow, and promotion infrastructure
- [M6_OPERATIONS.md](M6_OPERATIONS.md) — local operation, privacy, and recovery
- [MIGRATIONS.md](MIGRATIONS.md) — migration, backup, restore, and retries
- [CATEGORIZATION_LITERATURE_ANALYSIS.md](CATEGORIZATION_LITERATURE_ANALYSIS.md) —
  methodological analysis of Juncal (2024) and Framil Filho (2016)
- [RELEASE_0.1.1.md](RELEASE_0.1.1.md) — exact implementation traceability for this
  release
- [gold/README.md](gold/README.md) — phase-0 gold-set provenance and limitations
- [gold/m5/README.md](gold/m5/README.md) — representative corpus protocol
- [`config/sindical/codebook.yaml`](config/sindical/codebook.yaml) — versioned PRA
  taxonomy and boundary rules

## 14. External references and validity

- [SQLite backup API](https://www.sqlite.org/backup.html)
- [SQLite write-ahead logging](https://www.sqlite.org/wal.html)
- [scikit-learn calibration](https://scikit-learn.org/stable/modules/calibration.html)
- [Cornell/Illinois Labor Action Tracker methodology](https://striketracker.ilr.cornell.edu/methodology.html)
- [OpenRouter privacy documentation](https://openrouter.ai/docs/features/privacy-and-logging)

Provider availability, prices, retention terms, and model behavior are time-sensitive.
They must be verified again on the day they support an empirical decision. The dated
configuration records what was evaluated; it is not a promise about future service.
