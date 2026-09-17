# Milestone 4 execution report

**Date:** 2026-09-06

**Scope:** M4.1–M4.7 in [`APPLICATION_IMPROVEMENT_PLAN.md`](APPLICATION_IMPROVEMENT_PLAN.md)

## Outcome

The software required to make discovery measurable was implemented. M4 does not enable
adaptive learning or manufacture empirical evidence: real sweeps, review by competent
speakers, and human linkage labels remain the next required observations.

## Deliverables

- **M4.1 — budgets:** persistent per-sweep ledger, atomic reserve/consume/release,
  explicit tolerance, fetch quotas per target, and stratified selection by modality,
  language, region, and priority. Discovery LLM calls reserve budget before the batch.
- **M4.2 — queue:** one candidate per normalized URL, multiple origins preserved,
  additive primary attribution, leases, separate attempts, exponential retry, 14-day
  expiration, and pending-queue resumption without turning budget exhaustion into a
  rejection.
- **M4.3 — rejections:** auditable excerpt capped at 4,000 characters, hashes,
  retention and redaction, stratified probabilistic sampling, and weighted estimation.
  The dashboard does not label relevance among rejected items as recall or false-negative
  rate without an external denominator.
- **M4.4 — coverage:** entry queries for ar/hi/bn/id/zh and coverage views by language,
  region, provider, and modality. New terms still require validation by competent speakers.
- **M4.5 — sources:** lifecycle `candidata → em_teste → aprovada → ativa →
  degradada/suspensa`, with access policy, origin, region, type, metrics, and a mandatory
  suspension reason.
- **M4.6 — linkage:** proposals and human decisions are separate; transactional and
  auditable merge/unmerge preserves IDs and prior document links. Explorer exposes
  editorial and independent-source counts as an observable corroboration level.
- **M4.7 — gate:** factual maturity evaluation based on sweeps, origins with feedback,
  and QA. No bandit is enabled; the frontier remains deterministic and auditable.

## Persistence and operation

Migration `013_m4_descoberta_mensuravel.sql` creates budget ledgers, the queue, origins
and attempts, rejection auditing, source lifecycle, merge proposals and decisions, and
funnel and coverage views. `/painel/descoberta` combines budget, losses, coverage,
auditing, and gate state.

## Verification

- migrations 001–013 applied from scratch and M4 objects inspected;
- M4 tests for budgets, multiple origins, leases, retries, expiration, auditing, sources,
  reversible merge, and the gate;
- integrated sweep, Sorter, frontier, dashboard, QA, Explorer, migration, and privacy tests;
- `ruff check src tests` passed and strict mypy found no errors in the ten M4 modules
  and integrations.

## Evidence still required

- run real waves and measure cost, age, and loss by stratum;
- validate ar/hi/bn/id/zh with competent speakers;
- label event pairs and groups and measure false merge and false split;
- accumulate enough QA and ratifications to reassess the adaptive gate.
