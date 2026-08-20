# SyndiTracker

Transnational union action tracker, collected by scraping and coded with the
**Power Resources Approach** (PRA / FES toolkit).

## How it works

### General pipeline

A document enters through any collection channel, goes through an increasing-cost
cascade (free filter → cheap LLM → expensive LLM only on candidates), becomes a
proposed event and campaign, and only a human ratifies it — never the pipeline.

```mermaid
flowchart TD
    COLETA["Collection<br/>(see diagram below)"] --> DOC[("document")]
    DOC --> T0["Tier 0 filter<br/>gazetteer + regex, zero cost<br/>~85% discarded"]
    T0 -->|passed| L1["Triage — LLM Tier 1<br/>is this union action?"]
    T0 -->|rejected| DESC(("discarded"))
    L1 -->|relevant| L2["Extraction — LLM Tier 2<br/>structured event + evidence spans"]
    L1 -->|not relevant| DESC
    L2 --> RES["Entity resolution<br/>+ event clustering (embeddings)"]
    RES --> EVT[("event")]
    EVT --> CAMP["Campaign linkage<br/>≥2 countries, same target, within window"]
    CAMP --> CAMPT[("campaign")]
    EVT --> PB["Layer B — LLM proposes<br/>power resource (structural/associational/<br/>institutional/societal × mobilizes/builds/converts)"]
    CAMPT --> PC["Layer C — LLM proposes<br/>capacities (articulation, brokering...)"]
    PB & PC --> REV["Human review queue<br/>ratifies, rejects, or corrects — never the pipeline"]
    REV --> PAINEL["Analytics dashboard<br/>human/machine provenance + error measured across every aggregate"]
```

All LLM calls (Tiers 1, 2, B, C) run on `deepseek-v4-flash` — no Anthropic provider
is used in this project (runtime cost considered too high for the pipeline's volume).

### The tiers, in detail

"Tier" shows up in **two different places** in the project, with two different
meanings — mixing the two up is the easiest way to get confused reading the code.

**Collection tiers** (`sources.yaml`, each source's `tier:` field; command
`synditracker ingest --tier N`) — **how** the document arrives:

| Tier | Mechanism | Library | Registered example |
|---|---|---|---|
| 1 | RSS/Atom — reads the feed the source already publishes | `feedparser` | UNI Global, ITF, LabourStart (en/pt) |
| 2 | Sitemap/listing HTML — follows links from a listing page (depth 1, requires `filtro_url`) | `lxml` + trafilatura | mechanism ready, no source uses it yet |
| 3 | Site-specific adapter — code tailored to that site's API/structure | custom | IndustriALL via `/wp-json/wp/v2/article` |

**Processing tiers** (`config/sindical/tiers.yaml`; command
`synditracker process --stage X`) — the increasing-cost cascade that decides **what**
to do with a document once it's already been collected. Note that the `tiers.yaml`
number doesn't always match the `--stage` name — Layers B and C are tiers 3 and 5,
but run via `--stage pra_b`/`pra_c`, not `--stage tier3`/`tier5`:

| Tier (`tiers.yaml`) | `process --stage` | What it does | Cost | PRA layer |
|---|---|---|---|---|
| 0 | `tier0` | Gazetteer + regex filter — discards ~85% at zero cost | free, no LLM | — |
| 1 | `tier1` | Triage: "is this concrete union action?" | cheap LLM | — |
| 2 | `tier2` | Extraction: structured event + evidence spans + entity resolution | LLM | Layer A |
| — | `campaign` | Groups events into a campaign (≥2 countries, same target, same window) | free, no LLM — pure Python | — |
| 3 | `pra_b` | Proposes the power resource mobilized/built/converted, per event | LLM | Layer B |
| 4 | *(none yet)* | Sorter — classifies discovery documents by the codebook's global taxonomy | LLM | — |
| 5 | `pra_c` | Proposes the campaign's coordination capacities (articulation, brokering...) | LLM | Layer C |
| 6 | *(not a stage)* | Web assistant's connection test — just confirms the pasted key works | LLM, minimal call | — |

Layers B and C **always keep a human in the loop**: the pipeline only proposes
(`codificador_id='pipeline:...'`); ratifying, rejecting, or correcting is always a
human action in the review UI (`/fila`, `/eventos/<id>`, `/campanhas/<id>`) — never
automatic. Tier 4 (Sorter) is implemented and tested, but doesn't yet have a
`process --stage` that calls it against real documents — see "Known limitations".

### Collection and discovery

Two quite different paths populate `documento`: **routine** collection (sources you've
already registered in `sources.yaml`) and the **discovery sweep**
(`synditracker sweep`, which searches sources the system didn't know about yet).

```mermaid
flowchart TD
    subgraph ROTINA["Routine collection — sources.yaml"]
        R1["Tier 1: feedparser reads RSS"]
        R2["Tier 2: extracts links from a listing page<br/>(depth 1, filtro_url required)"]
        R3["Tier 3: site-specific adapter<br/>e.g. IndustriALL via /wp-json/wp/v2/article"]
    end
    FETCH["Fetcher<br/>robots.txt + rate limit + retry"]
    R1 & R2 & R3 --> FETCH

    subgraph VARREDURA["Discovery sweep — synditracker sweep"]
        FRONT[("Frontier<br/>alvo_fronteira, least-observed first")]
        MODA["Vertical<br/>domain that already pays off"]
        MODB["Lateral<br/>1 hop on an outgoing link"]
        MODC["Query<br/>GDELT DOC 2.0, no key required"]
        FRONT --> MODA & MODB & MODC
    end
    MODA & MODB & MODC -.reuses.-> FETCH

    FETCH --> ESCADA["Extraction ladder<br/>JSON-LD → OpenGraph/meta → trafilatura"]
    ESCADA --> ORIGEM{"where did it come from?"}
    ORIGEM -->|routine| DOC1[("document")]
    ORIGEM -->|sweep| T0D["Tier 0-D<br/>broad gazetteer: union actor OR<br/>generic term ('union'/'workers') AND verb"]
    T0D -->|rejects| DROP(("discarded — NOT stored,<br/>zero cost is the point of the filter"))
    T0D -->|passes| DOC2[("document<br/>with varredura_id + virtual source 'descoberta:*'")]

    DOC2 -.-> FUTURO["still no dedicated process --stage —<br/>see 'Known limitations'"]
```

Two defenses measured live, not hypothetical: GDELT rate-limits without documenting it
(HTTP 429 received in production during this session) — the system applies a 15-minute
backoff and never insists; company queries use `repeat2:`/`near20:` with a union term,
never the bare name (a naive query for "Amazon" once returned coverage of the state of
Amazonas instead).

## Current status

**M1–M7, M2.5–M2.7, and M9.1 implemented** (foundation, Tier 1/2/3 ingestion, Tier 0 +
Tier 0-D filter, LLM cascade (triage, extraction, Layers B/C), entity resolution +
clustering, campaign linkage with a polymorphic target (company/sector/state), global
discovery sweep, review UI + reliability, analytics dashboard). On top of that, a
terminal-free UI layer: launcher (`SyndiTracker.bat`/`.command`), first-run assistant,
job engine with live progress and cancellation, Home dashboard, monthly budget, and
advanced mode — see "Installation" and "How to use" above. **377 tests, `ruff`/`mypy
--strict` clean.** Deliberately still out of scope: M2.8 (recurrence memory — bandit,
source reputation — gated until ~4 real `sweep` runs exist), M8 (export/packaging),
M9.2/M9.3 (PRA screens and dashboard sector coverage), a web editor for the gazetteer
vocabulary (risk of corrupting hand-commented YAML — sources added via the web stay in
the database only, never in `sources.yaml`), and automatic search scheduling (the
budget cap and upfront cost estimate are implemented; scheduling via cron/Task
Scheduler is not).

Validated live in this session, not just in mocked tests: the IndustriALL adapter
against the real JSON endpoint (`/wp-json/wp/v2/article`, found by route enumeration —
the obvious endpoint `/wp-json/wp/v2/posts` exists but returns an empty list); `sweep`
against real GDELT, including the 429 and its corresponding backoff; and the dashboard's
Quality screen reproducing the exact same Krippendorff's α that `/concordancia` already
showed.

**Known limitations (not bugs — this is the project's actual state):**
- The **Sorter** (`sort/`) — classifying sweep-discovered documents by the codebook's
  global taxonomy — is implemented and tested (dynamic schema, calibration, novelty
  detection), but **no `process --stage` calls it yet** against real documents.
  `sweep` populates `documento` already filtered by Tier 0-D; wiring that up to real
  classification is the next step, not a bug in what exists today.
- `process --stage tier0` (the long-standing Amazon-only filter) doesn't distinguish a
  document's origin — it would in theory also reprocess documents coming from `sweep`,
  since `documentos_pendentes_tier0()` doesn't filter by `varredura_id`. Not a problem
  until the Sorter exists as a stage, but it's an undesigned interaction, recorded here
  so it isn't discovered by accident later.
- Missing a **global gold standard** (beyond the Amazon scope) to recalibrate
  `resolve/entities.py`'s threshold and truly validate the Sorter — top priority before
  running `sweep` extensively in production.
- `sources.yaml` has 5 registered sources — below M2's target of ~15; the discovery
  sweep exists precisely so the system doesn't depend solely on that curated registry.

Earlier findings (M2/M3/M5/M6), still valid and not superseded by this work:
- LabourStart aggregates links to third-party sites, and a fraction of them block
  collection via `robots.txt` — `documento` ends up without `texto` in those cases, but
  keeps `titulo` (the headline survives). See notes in `config/sindical/sources.yaml`.
- Trigram-similarity entity resolution has a structural limit: an acronym like "AWS"
  shares no trigram with "Amazon Web Services". Mitigation: `seed_from_gazetteer()`
  loads curated aliases before fuzzy matching kicks in. With global scope, the threshold
  (calibrated only against the Amazon gazetteer) gained actor-level blocking — see
  `resolve/entities.py`.
- Campaign grouping by (target, window) is coarser than genuinely "belongs to the same
  campaign" — a thematically unrelated event within the window can suppress detection
  of a coordinating body. See `campaign/link.py`.

**Phase 0** (final PRA codebook + 30 hand-coded events) is nearly closed —
`codebook.yaml` v0.1.0 and `gold/eventos/*.json` (30 events) exist, but were compiled
by AI via web search, still without a line-by-line human review. See `gold/README.md`.

## Installation

Two ways to install — pick one. Both end up in the same place: a working SyndiTracker
on this computer, with its own database in `data/` (never versioned).

### No terminal required (recommended for non-programmers)

**Prerequisites:** [Python 3.12 or newer](https://www.python.org/downloads/) installed
— on the Windows installer, check **"Add python.exe to PATH"**, otherwise the launcher
won't find Python. Internet connection (only the first time, to install dependencies).
An account at [platform.deepseek.com](https://platform.deepseek.com) to generate the
reading-service key — the assistant asks for this in the second step, not before.

1. Download or clone this entire repository (the green "Code" button on GitHub, or
   `git clone`).
2. Double-click **`SyndiTracker.bat`** (Windows) or **`SyndiTracker.command`**
   (macOS/Linux — functional, but not yet tested on a real machine; if Finder refuses
   to open it because it's from an "unidentified developer", right-click → Open, once).
3. The first time, the launcher creates an isolated Python environment (`.venv/`) and
   installs dependencies — takes a few minutes, only happens once. From the second run
   on, it opens in seconds.
4. The browser opens on its own at the **first-run assistant**: where the data lives,
   pasting the key (with a "Test connection" button that makes a real call and shows
   the latency, not a generic "ok"), and final setup (database + downloading the local
   text-reading model, ~1 min, only the first time).
5. From then on it opens straight to the **Home** screen — a single button, "Search for
   updates", chains collection and processing in the right order, with live progress,
   accumulated cost in dollars, and safe cancellation (whatever's already been
   processed stays saved). Monthly budget, the key, and advanced mode live in
   **Settings**; the method's glossary and what to do when something gets stuck live in
   **Help**.

To update after a `git pull` that changes dependencies (`pyproject.toml`), delete the
`.venv/` folder and run the launcher again — it reinstalls from scratch. The launcher
only reinstalls on its own when `.venv/` doesn't exist; it doesn't do incremental
upgrades.

### Terminal / development

Requires Python ≥ 3.12.

```bash
python -m venv .venv
.venv/Scripts/activate   # Windows; on POSIX: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env      # fill in SYNDITRACKER_DEEPSEEK_API_KEY (the only key this project uses)
synditracker init         # creates the database, applies migrations, loads sources + gazetteer
synditracker doctor       # diagnostics: database, config, API keys
```

```bash
ruff check .
mypy src
pytest
```

## How to use

### Via the web (no terminal)

`synditracker start` (or the launcher — see "Installation" above) opens the whole UI in
the browser: Home, Review, Results, Sources, Settings, Help. Every terminal command
below has an equivalent there — the Home screen's "Search for updates" button is the
entire `ingest 1→2→3` + `process --stage tier0→tier1→tier2→campaign→pra_b→pra_c` chain,
in the right order, automatically. The CLI and the web call exactly the same code
(`src/synditracker/jobs/stages.py`) — they aren't two separate implementations.

The discovery sweep (`sweep`) is deliberately kept **outside** the single button — see
"Known limitations" above.

### Via command (terminal)

```bash
synditracker start        # equivalent to init (if needed) + review, with a browser — see "Via the web"

# routine collection
synditracker ingest --tier 1        # RSS
synditracker ingest --tier 2        # HTML sitemap/listing
synditracker ingest --tier 3        # site-specific adapter (e.g. --fonte industriall)
synditracker reextract              # reprocesses archived raw HTML, no network

# global discovery sweep
synditracker sweep --dry-run        # just shows what would be searched
synditracker sweep                  # real sweep (GDELT + known domains)

# processing cascade
synditracker process --stage tier0     # gazetteer filter
synditracker process --stage tier1     # LLM triage
synditracker process --stage tier2     # extraction + entity resolution + proposed event
synditracker process --stage campaign  # groups events into a proposed campaign (≥2 countries)
synditracker process --stage pra_b     # Layer B (power resource) proposed by LLM
synditracker process --stage pra_c     # Layer C (capacities) proposed by LLM

synditracker review       # just the web UI, no auto-opening browser or first-run check
```

`export` still exists in the CLI as a stub — data export/packaging (M8) isn't
implemented yet.

## Configuration structure

One research theme = one directory under `config/`. Switching themes doesn't require
changing code:

```
config/sindical/
├─ sources.yaml              # source registry — only manually verified sources go in
├─ codebook.yaml              # PRA taxonomy across 3 layers (A/B/C)
├─ tiers.yaml                 # LLM routing per tier
├─ gazetteer.yaml              # Tier 0 filter — focus vertical (Amazon)
├─ gazetteer_descoberta.yaml   # Tier 0-D filter — global discovery, no company required
├─ consultas.yaml              # sweep query templates (Query modality)
└─ prompts/                    # Jinja templates, one per tier/task
```
