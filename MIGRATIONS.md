# Migrations and rollback

Migrations are forward-only and recorded in `schema_version`. When a version is
pending, `synditracker init` automatically creates a snapshot at
`data/backups/antes-migracao-YYYYmmdd-HHMMSS.db` through
`sqlite3.Connection.backup`. This includes facts that are still present in the WAL.
Before the first DDL statement is applied, the command checks `integrity_check`,
foreign keys, and table counts between the source and the copy.

```powershell
synditracker baseline --tipo-base base_local
synditracker init
synditracker baseline --tipo-base base_local
```

Do not copy only `synditracker.db` while the database is open. In WAL mode, that copy
may omit the most recent transactions. If automatic backup validation fails, the
migration is aborted.

To rehearse a restore, stop all writer processes, copy the verified backup to an
isolated path, and point only the inspection command at it:

```powershell
Copy-Item data/backups/antes-migracao-YYYYmmdd-HHMMSS.db data/restore-test.db
$env:SYNDITRACKER_DB_PATH = 'data/restore-test.db'
synditracker baseline --tipo-base copia
Remove-Item Env:SYNDITRACKER_DB_PATH
```

Compare versions, counts, and hashes with the pre-migration baseline before replacing
any active file. To return to an earlier application version, use the matching backup
with the code version that created it. There is no automatic down migration. No
procedure should recalculate or overwrite historical events: a new classification is
a new output with its own provenance.

## Version 012 — catalog consolidation (C0)

Version 012 corrects Explorer views and adds indexes for filters, pagination, and
consistent event, document, source, and campaign counts. It also records the
provenance of the current category and separates raw, conservative, and calibrated
confidence. It does not reclassify documents or change human decisions. Acceptance
results and limitations are recorded in [`C0_REPORT.md`](C0_REPORT.md).

## Version 013 — measurable discovery (M4)

Version 013 is additive. It creates per-sweep budget ledgers, the persistent candidate
queue, origins and attempts, rejection auditing, the source lifecycle, and reversible
event merges. It does not reconstruct historical candidates from already collected
documents. After `init`, inspect the funnel and limits under **Dashboard → Discovery**.
A zero before the first M4 sweep means "not observed yet," not proven absence of
coverage.

Before updating a real database, generate a baseline and let `init` create and verify
the automatic backup described above. To return to the previous schema, restore that
complete snapshot with the earlier application version. Do not manually remove 013
columns or tables.

The baseline declares the database type and contains the code revision, schema
versions and hash, individual configuration and prompt hashes, counts, and aggregate
QA, calibration, coverage, and frontier distributions. It never includes text, URLs,
tokens, or local paths.

## Version 014 — benchmark protocol and storage (M5)

Version 014 creates isolated tables for evaluation corpora, items, runs, and responses.
They record partitions, dependent groups, content and label hashes, endpoint, upstream,
prompt, schema, codebook, parameters, retries, validity, tokens, latency, per-item
metrics, and billed, estimated, and retry costs separately. A run records its stop
reason and batch metrics. Raw text remains in the versioned artifact; the database
stores its hash.

Benchmark responses are not linked to `evento` and cannot alter production. A trigger
prevents a response from being attached to an item in another corpus. To return to the
previous schema, restore the pre-014 snapshot. Never copy evaluation results into
production tables.

## Version 015 — shadow evaluation and promotion gate (M5)

Version 015 records per-sweep shadow runs, their probabilistic samples, separate
budgets, challenger responses, and human reviews. Shadow output references documents
but never updates `documento`, `evento`, or `codificacao`. Challenger failures remain
confined to evaluation.

Gate decisions preserve compared repetition IDs, the frozen policy, every criterion,
and the previous and proposed routing. Approval authorizes only a canary; it does not
edit `tiers.yaml` automatically. Restore the pre-015 snapshot for schema rollback.

## Version 016 — categorization instrument 0.1.1

Version 016 adds model state and rationale to each coding and creates `avaliacao_pra`
to record the overall Layer B/C outcome even when no positive category exists. This
distinguishes `nao_avaliavel`, `evidencia_contraditoria`, and "not processed yet,"
preventing endless reprocessing and forced absence labels.

The migration is additive: older codings receive `estado='presente'`, keep their
original version, and are not recalculated. New outputs use versioned codebook 0.1.1,
prompt, and schema identifiers. The rationale and limits are documented in
[`CATEGORIZATION_LITERATURE_ANALYSIS.md`](CATEGORIZATION_LITERATURE_ANALYSIS.md) and
[`RELEASE_0.1.1.md`](RELEASE_0.1.1.md).

## Interrupted runs and retries

Each stage updates a heartbeat while it progresses. When the application opens, a
`run` or sweep that has remained `rodando` longer than
`SYNDITRACKER_EXECUCAO_TTL_SEGUNDOS` (default: 3600 seconds) is marked
`interrompida`, retaining its last known stage.

Run the same stage again to continue. A new `run` row is created with
`retry_de_run_id` pointing to the interrupted attempt; the older row is never reopened.
Queues select only pending items, and the finalizer recalculates totals from fact
tables, so a retry neither adds metrics twice nor duplicates counts.

To reconcile a sweep manually after an intervention:

```powershell
synditracker process --stage finalize --varredura-id ID
```
