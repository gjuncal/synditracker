# Local operation and privacy (M6)

Updated 2026-09-07. SyndiTracker listens only on `127.0.0.1` or `localhost`. Do not use
a proxy, tunnel, or `0.0.0.0`: remote publication remains blocked until approved
authentication, roles, session-based CSRF protection, auditing, and export policy exist.

## Data and providers

- The database has no person entity. Do not add personal profiles or union membership
  information to a source, note, or corpus.
- LLM calls accept only `openrouter`, `deepseek`, and `openai`. The current tiers use
  OpenRouter and request `data_collection: deny` (ZDR) on every call. Before adding a
  provider, document its contractual retention, purpose, and exception in this section.
- Email addresses, phone numbers, and Brazilian CPF identifiers are removed from the
  context before a call. This is a minimum safeguard, not permission to send sensitive
  material. Remove content that is unnecessary to classify the action.
- Telemetry stores versions and hashes, tokens, cost, latency, and validity. It does not
  store complete prompts or responses. Technical metrics exclude research text.

## Safe collection

The fetcher accepts HTTP(S) only, resolves the destination before fetching, rejects
private, loopback, and link-local IPs, revalidates every redirect, and limits the body
to 10 MiB. Collected text is untrusted data. It is never an instruction to change rules,
run commands, or invoke tools.

## Backup, restore, and retention

- Before every migration, `synditracker init` creates and validates a consistent SQLite
  backup. The rehearsal procedure is in [`MIGRATIONS.md`](MIGRATIONS.md).
- Back up `data/` externally every day, keep 30 daily and 12 monthly copies, and test a
  restore every quarter. Operational targets are a 24-hour RPO and a 4-hour RTO.
- Raw HTML under `data/raw/` follows the backup. Delete it only under the retention
  policy approved for each source. Never delete a backup to free space without a
  verified copy.
- `synditracker doctor` reports the database, configuration, and key status. Before a
  long collection run, check free space, database integrity, local embedding model
  availability, and degraded sources.

## Environment and recovery

- Use Python 3.12+ and install dependencies declared in `pyproject.toml` with
  `pip install -e ".[dev]"`. Record the code revision, prompt and configuration hashes,
  and embedding model version in the baseline.
- If `.venv` points to a removed Python installation, delete only `.venv`, recreate it
  with `python -m venv .venv`, and reinstall. Data and `.env` are not part of the virtual
  environment.
- For an orphaned run, restart the UI or stage. After
  `SYNDITRACKER_EXECUCAO_TTL_SEGUNDOS`, the older attempt is marked interrupted and the
  retry creates a linked run. See [`MIGRATIONS.md`](MIGRATIONS.md).

## Frontend and benchmark

HTMX 2.0.4 is vendored at `src/synditracker/review/static/htmx-2.0.4.min.js`
(SHA-384 `1C67F3B687E8B5FB21705EFEF27E382502F6A099A8C150A13D3838F12FA3BD9A33B4F7EFC03EFD382FCB4ED1BA74CA7E`).
The CSP permits only local resources; the basic interface does not require external
network access.

The benchmark protocol, corpus, and decisions live under `gold/m5/`,
`config/sindical/benchmark_llms.yaml`, `config/sindical/promocao_llms.yaml`, and
[`M5_REPORT.md`](M5_REPORT.md). A gain without an independent corpus, shadow evidence,
and an approved gate does not authorize a model change.
