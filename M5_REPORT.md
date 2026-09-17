# M5 report — infrastructure through M5.8

**Date:** 2026-09-07

## Implemented scope

- **M5.1:** separate types and reports for retrieval and classification. Retrieval measures
  only a frozen universe, names selection limitations, and stratifies by age;
  classification uses TP/FP/TN/FN and keeps abstentions and errors outside TN.
- **M5.2:** strict manifest with partitions and event, campaign, and document-family
  groups. The loader prevents split leakage, verifies ID/language/label, and produces a
  reproducible hash. The audit exposes pilot floors without declaring readiness early.
- **M5.3:** migration 014 and isolated persistence for corpus, items, run configuration,
  and responses. Endpoint, requested and returned model, upstream, prompt/schema/codebook
  hashes, parameters, retries, validity, output hash or reference, tokens, latency, and
  costs are explicit fields.
- **M5.4:** versioned matrix with V4 Flash as incumbent, GLM Flash as challenger, and
  V4 Pro as arbiter. All use the same OpenRouter endpoint and DeepInfra upstream, with
  fallback prohibited and verified price/date recorded. The arbiter uses OpenRouter
  structured output; Flash models use tools as declared by the endpoint.
- **M5.5:** reproducible runner with prompt/schema/codebook hashes, document and cost
  limits, incremental persistence of success/timeout/invalid schema/routing divergence,
  and paired comparison on the same corpus. Reports include precision, recall, F1,
  Brier, ECE, category macro-F1, field accuracy, supported evidence, schema validity,
  p50/p95, and cost.
- **M5.6:** per-sweep isolated shadow evaluation at the same Sorter entry point,
  including rejected documents. Sampling, inclusion probability, and budget are stored;
  challenger failure cannot affect production. Divergences and a sample of agreements
  receive versioned human review.
- **M5.7:** frozen per-tier policy keeps Flash as the default route, sends low confidence,
  disagreement, and limited invalid-schema retries to the arbiter, and preserves novelty
  for human review. The policy is not activated without the gate.
- **M5.8:** auditable gate freezes margins, strata, cost, p95, and group-paired bootstrap.
  It requires three comparable repetitions, four shadow sweeps, and human review.
  Approval authorizes only a canary and records the previous route for rollback without
  editing `tiers.yaml`.

`synditracker eval --stage corpus --gold gold/` validates the manifest without network
access. `synditracker benchmark` is safe by default: it displays candidate, endpoint,
upstream, partition, price, and budget without calling the API; only `--executar`
authorizes calls. After a run,
`synditracker benchmark-report ID --comparar-com INCUMBENT --saida report.json`
materializes a versioned, self-contained JSON artifact. The initial manifest remains
empty because the older gold does not meet the human, multilingual, negative-example
protocol.

## Technical validation

- integrated suite: 841 tests passed, including 24 focused on M5;
- Ruff passed on M5 files and changed integrations;
- strict mypy passed on the eight M5 modules and integrations checked;
- CLI audit of the initial manifest correctly reported zero documents and every gate
  still pending, without requiring an LLM credential;
- matrix dry-run made zero LLM calls at zero cost.

At that milestone, whole-`src` mypy still reported six legacy untyped `yaml.safe_load`
calls in five modules outside M5. They predated this slice and were not hidden by
unrelated changes. The final 0.1.1 release check later passed across all source files.

## Required before an empirical result

- recruit, label, and adjudicate at least the 200-document pilot;
- freeze partitions after checking dependencies and adding a later time window;
- define and populate independent sources for the retrieval universe;
- re-freeze availability, data policy, and prices for all three candidates on test day;
- run endpoint compatibility, then three comparable repetitions on the frozen corpus;
- measure between-run variance and human correction time once observations exist;
- run four shadow sweeps and review disagreements and agreements before promotion.

No paid call was made while implementing this infrastructure. The matrix and runner are
not evidence that any model is superior; they are the mechanism for producing that
evidence after labeling.
