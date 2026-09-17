# SyndiTracker

Transnational union action tracker, collected by scraping and coded with the
**Power Resources Approach** (PRA / FES toolkit).

## In plain terms

*This section is for readers who want to understand what the system does and why,
without reading code. The technical detail starts at "How it works".*

### The problem

Union action is reported constantly and catalogued almost nowhere. A strike in a
warehouse in Germany, a protest in South Africa and a complaint filed in France may all
be part of **one coordinated campaign against the same company** — but they are published
by different outlets, in different languages, weeks apart, and nothing connects them.

Finding those connections by hand does not scale. Finding them badly is worse than not
finding them: a tracker that counts the same strike ten times because ten newspapers
covered it produces numbers that look impressive and mean nothing.

### The funnel: reading a lot, keeping a little

The system reads broadly and discards aggressively. Each step costs more than the one
before it, so cheap steps run first and only survivors reach the expensive ones.

```mermaid
flowchart TD
    A["<b>~2,000 news items a day</b><br/>collected from union sites,<br/>news feeds and web searches"]
    B["<b>~300 survive the word filter</b><br/>no article mentioning workers,<br/>a union and an action? discarded"]
    C["<b>~20 are real union action</b><br/>a reader-machine checks each one:<br/>is this an actual collective action?"]
    D["<b>~2 cross borders</b><br/>same company, different countries,<br/>same few weeks"]
    E["<b>a person decides</b><br/>confirms, corrects or rejects"]
    A -->|"free · costs nothing"| B
    B -->|"~US$ 0.00006 each"| C
    C -->|"grouping · costs nothing"| D
    D --> E

    style A fill:#e8e8e8,stroke:#666,color:#000
    style B fill:#d6e4f0,stroke:#4a6b8a,color:#000
    style C fill:#c5d9ea,stroke:#4a6b8a,color:#000
    style D fill:#b3cde3,stroke:#4a6b8a,color:#000
    style E fill:#f0d6d6,stroke:#8a4a4a,color:#000
```

The order is the whole trick. Reading all 2,000 items with an AI model would cost real
money and take hours; reading 300 costs a few cents. **Running the entire chain costs
roughly US$ 2 to 3 a month.** Money was never the constraint — *human review time* is,
and that is why the funnel narrows so sharply before a person is involved.

### One strike is not ten strikes

This is the distinction that separates a usable dataset from an inflated one.

```mermaid
flowchart LR
    subgraph DOCS["What gets collected"]
        D1["Reuters article"]
        D2["Union press release"]
        D3["Local paper"]
    end
    subgraph EV["What actually happened"]
        E1["<b>One event</b><br/>strike at the Leipzig<br/>warehouse, 14 May"]
    end
    D1 & D2 & D3 --> E1

    subgraph CAMP["The bigger picture"]
        C1["<b>One campaign</b><br/>same company, several<br/>countries, same period"]
    end
    E1 --> C1
    E2["Event: protest in<br/>South Africa"] --> C1
    E3["Event: complaint<br/>filed in France"] --> C1

    style E1 fill:#c5d9ea,stroke:#4a6b8a,color:#000
    style C1 fill:#b3cde3,stroke:#4a6b8a,color:#000
```

Three articles about the same strike are **one event, with three sources** — not three
events. And "this campaign is transnational" is never read off a single article: it is
*derived* by comparing events with each other. No single news story can tell you that a
protest in Cape Town and a strike in Leipzig belong together.

### Two ways news arrives

```mermaid
flowchart TD
    subgraph K["Sources we already know"]
        K1["Union websites and news feeds<br/>registered in advance —<br/>checked on a regular schedule"]
    end
    subgraph U["Sources we don't know yet"]
        U1["Web searches in several languages"]
        U2["Following links from pages<br/>that already proved useful"]
        U3["Digging deeper into sites<br/>that keep paying off"]
    end
    K1 --> P["Same collection rules for both:<br/>respect robots.txt, wait when asked,<br/>never hammer a server"]
    U1 & U2 & U3 --> P
    P --> Q[("everything collected")]

    style K1 fill:#d6e4f0,stroke:#4a6b8a,color:#000
    style U1 fill:#e4e0d6,stroke:#8a7a4a,color:#000
    style U2 fill:#e4e0d6,stroke:#8a7a4a,color:#000
    style U3 fill:#e4e0d6,stroke:#8a7a4a,color:#000
```

The second path matters because the most under-reported union action is precisely the
kind nobody has registered a source for. The system keeps a list of places worth
revisiting and grows it as it learns which ones actually yield.

### The machine proposes, a person decides

The project codes union action using the **Power Resources Approach**, a framework from
labour studies that asks not only *what happened* but *what kind of power workers drew
on*. It is applied in three layers, and they are not equally automatable.

```mermaid
flowchart LR
    A["<b>Layer A — what happened</b><br/>strike, protest, boycott,<br/>formal complaint…"]
    B["<b>Layer B — what power</b><br/>the ability to halt production?<br/>membership? law? public opinion?"]
    C["<b>Layer C — coordination</b><br/>did organisations across borders<br/>actually work together?"]
    A -->|"machine proposes,<br/>person spot-checks"| R
    B -->|"machine proposes,<br/><b>person always confirms</b>"| R
    C -->|"machine proposes,<br/><b>person always confirms</b>"| R
    R["<b>Reviewed record</b><br/>every figure shows how much was<br/>human-confirmed and how much<br/>is still a machine's guess"]

    style A fill:#d6e4f0,stroke:#4a6b8a,color:#000
    style B fill:#e4d6e0,stroke:#7a4a8a,color:#000
    style C fill:#e4d6e0,stroke:#7a4a8a,color:#000
    style R fill:#f0d6d6,stroke:#8a4a4a,color:#000
```

Layer A is descriptive and a machine does it well. Layers B and C are interpretive —
deciding that a strike demonstrates *structural* rather than *associational* power is an
analytical judgement, and the system never makes it alone. Every number on the dashboard
carries its own provenance: how many records a person confirmed, how many are still
proposals, and the measured error rate of the machine's share.

### What the system deliberately does not do

- **It stores no individual people.** Union membership is legally protected sensitive
  data. The database has no `person` table, and individual workers' profiles are never
  collected — only organisations.
- **It does not decide.** No figure is published as fact because a machine produced it.
  The dashboard always shows the split.
- **It does not hide its blind spots.** Which languages are covered, which regions have
  no sources, which categories have no real examples yet — all of that is reported rather
  than quietly omitted. A tracker that looks complete because it never counted what it
  missed is worse than one that admits the gap.

---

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

All LLM calls (Tiers 1, 2, B, C) run on `deepseek-v4-flash` through OpenRouter — no
Anthropic provider is used in this project (runtime cost considered too high for the
pipeline's volume).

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
| 4 | `sort` | Sorter — classifies discovery documents by the codebook's global taxonomy | LLM | Layer A |
| 5 | `pra_c` | Proposes the campaign's coordination capacities (articulation, brokering...) | LLM | Layer C |
| 6 | *(not a stage)* | Web assistant's connection test — just confirms the pasted key works | LLM, minimal call | — |

Layers B and C **always keep a human in the loop**: the pipeline only proposes
(`codificador_id='pipeline:...'`); ratifying, rejecting, or correcting is always a
human action in the review UI (`/fila`, `/eventos/<id>`, `/campanhas/<id>`) — never
automatic. Tier 4 (Sorter) got its stage on 2026-08-27 (`process --stage sort`): it is
the one that handles documents the *discovery sweep* found, using the codebook's global
taxonomy instead of the Amazon-only Tier 0 filter. Routine documents and discovery
documents partition cleanly — neither queue can pick up the other's work.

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

    DOC2 --> SORT["process --stage sort<br/>Sorter: global taxonomy, routes to<br/>human / proposed / novelty / uncertain"]
    SORT -->|"not union action"| DROP
    SORT -->|"union action"| EVT2[("event, with route and<br/>calibrated confidence recorded")]
```

Two defenses measured live, not hypothetical: GDELT rate-limits without documenting it
(HTTP 429 received in production during this session) — the system applies a 15-minute
backoff and never insists; company queries use `repeat2:`/`near20:` with a union term,
never the bare name (a naive query for "Amazon" once returned coverage of the state of
Amazonas instead).

The `Fetcher` all three tiers share carries the same posture, and it matters more now
that collection can run unattended:

- **`Crawl-delay`/`Request-rate` from `robots.txt` override the global rate limit** when
  they ask for a slower pace (never a faster one — `rate_limit_rps` in `sources.yaml` is
  the project's floor). Honouring robots.txt for Allow/Disallow while ignoring the pace
  the same file asks for is half a policy, and it's the half that gets the IP blocked.
- **429/502/503/504 are retried, honouring `Retry-After`** (capped at 30 s so one item
  can't hold a whole run). If retries run out, the status is `limite_taxa`, kept
  distinct from `erro` on purpose: "the server told us to wait" and "the source is
  broken" call for opposite reactions. 500 is *not* retried — it's a server-side
  application error, and repeating it just spends the host's patience.

Tier 1 (RSS) goes through the same **extraction ladder** as Tiers 2/3 and the sweep when
it has to fetch the origin page: JSON-LD → OpenGraph/meta → trafilatura. It used to call
trafilatura directly, which is why aggregator items whose publisher exposes a clean
`NewsArticle` in JSON-LD landed in the database with no text at all. It also archives the
raw HTML now, so `reextract` has something to reprocess for feed-sourced documents.

## Current status

**M0–M5 infrastructure, M6 hardening, and categorization instrument 0.1.1 implemented**
(foundation, Tier 1/2/3 ingestion, Tier 0 +
Tier 0-D filter, LLM cascade (triage, extraction, Layers B/C), entity resolution +
clustering, campaign linkage with a polymorphic target (company/sector/state), global
discovery sweep, review UI + reliability, analytics dashboard). On top of that, a
terminal-free UI layer: launcher (`SyndiTracker.bat`/`.command`), first-run assistant,
job engine with live progress and cancellation, Home dashboard, monthly budget, and
advanced mode — see "Installation" and "How to use" above. **Automatic collection** (the
"Coleta automática" switch in Settings and `synditracker auto`) runs the routine chain
unattended, gated by each source's `cadencia_h` and by the monthly cap. **854 tests,
`ruff` and `mypy` clean in the release verification.** Deliberately still out of scope: M2.8 (recurrence memory
— bandit, source reputation — gated until ~4 real `sweep` runs exist), M8
(export/packaging), M9.2/M9.3 (PRA screens and dashboard sector coverage), and a web
editor for the gazetteer vocabulary (risk of corrupting hand-commented YAML — sources
added via the web stay in the database only, never in `sources.yaml`).

Validated live in this session, not just in mocked tests: the IndustriALL adapter
against the real JSON endpoint (`/wp-json/wp/v2/article`, found by route enumeration —
the obvious endpoint `/wp-json/wp/v2/posts` exists but returns an empty list); `sweep`
against real GDELT, including the 429 and its corresponding backoff; and the dashboard's
Quality screen reproducing the exact same Krippendorff's α that `/concordancia` already
showed.

**Known limitations (not bugs — this is the project's actual state):**
- ~~The **Sorter** has no `process --stage` calling it.~~ **Wired up 2026-08-27**:
  `process --stage sort` classifies sweep documents by the codebook's global taxonomy.
  The gate that held this back ("the Sorter labelled 65% as `outro`, and `outro` routes
  straight to the human queue") fell to measurement: against the 30 gold documents —
  unambiguous union action — `outro` came out at **0 of 26**, with category accuracy of
  88.5%, *above* Tier 2's on the same corpus. The real defect was in the router, which
  ignored `e_acao_sindical` and so treated noise and genuine novelty as the same thing.
  A canary now reports the `outro` rate on every run (locked decision #9).
- ~~`process --stage tier0` doesn't distinguish a document's origin.~~ **Fixed
  2026-08-26**: it stopped being theoretical once automatic collection shipped — the
  cycle ran Tier 0 unprompted and silently rejected sweep documents with the Amazon-only
  filter. `documentos_pendentes_tier0()` now filters `varredura_id IS NULL`. The
  intended consequence is that those documents sit with `tier0_passou IS NULL` until
  `process --stage sort` exists: **stalled and visible beats processed by the wrong
  filter**.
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

**Phase 0** remains under human evaluation. `codebook.yaml` v0.1.1 keeps the 0.1.0
labels while adding shared examples and boundary rules; `gold/eventos/*.json` contains
30 AI-compiled cases that still need line-by-line human review. The ongoing first batch
must remain the baseline and must not be silently relabelled mid-evaluation. See
`gold/README.md` and `RELEASE_0.1.1.md`.

The implementation record for this version is in
[`RELEASE_0.1.1.md`](RELEASE_0.1.1.md). It maps the delivered changes
to [`APPLICATION_IMPROVEMENT_PLAN.md`](APPLICATION_IMPROVEMENT_PLAN.md),
[`CATEGORIZATION_LITERATURE_ANALYSIS.md`](CATEGORIZATION_LITERATURE_ANALYSIS.md), and the
C0/M4/M5/M6 reports, while keeping empirical validation separate from software delivery.

## Installation

Two ways to install — pick one. Both end up in the same place: a working SyndiTracker
on this computer, with its own database in `data/` (never versioned).

### No terminal required (recommended for non-programmers)

**Prerequisites:** [Python 3.12 or newer](https://www.python.org/downloads/) installed
— on the Windows installer, check **"Add python.exe to PATH"**, otherwise the launcher
won't find Python. Internet connection (only the first time, to install dependencies).
An account at [OpenRouter](https://openrouter.ai/) to generate the reading-service key —
the assistant asks for this in the second step, not before.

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
upgrades. When an update adds a database migration, run
`.\.venv\Scripts\synditracker.exe init` once before reopening the launcher; `init`
creates and validates a SQLite backup first.

### Terminal / development

Requires Python ≥ 3.12.

```bash
python -m venv .venv
.venv/Scripts/activate   # Windows; on POSIX: source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env      # fill in SYNDITRACKER_OPENROUTER_API_KEY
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

**Automatic collection.** Settings has a "Coleta automática" switch: with it on, the app
runs that same chain on its own every N hours for as long as the program is open. It
never queues — if something is already running (you clicked the button, or the previous
cycle hasn't finished), the cycle is skipped rather than stacked — and it stops firing
once the monthly spending cap is reached, resuming when the month turns. Off by default:
opening the program must never start spending network and LLM budget on its own.

The scheduler itself is deliberately dumb — it only asks "has it been N hours?". The
politeness lives one level down, in each source's `cadencia_h`: an automatic cycle every
hour does **not** mean 24 hits a day on a feed declared as daily, because a source that
isn't due yet is simply skipped. That's what makes a short interval safe.

### Via command (terminal)

```bash
synditracker start        # equivalent to init (if needed) + review, with a browser — see "Via the web"

# routine collection
synditracker ingest --tier 1        # RSS
synditracker ingest --tier 2        # HTML sitemap/listing
synditracker ingest --tier 3        # site-specific adapter (e.g. --fonte industriall)
synditracker ingest --tier 1 --respeitar-cadencia   # skips sources whose cadencia_h hasn't elapsed
synditracker reextract              # reprocesses archived raw HTML, no network

# automatic collection (the whole chain, unattended)
synditracker auto --once            # one cycle and exit — the form for Task Scheduler/cron
synditracker auto --intervalo-h 6   # continuous: one cycle every 6 h until Ctrl+C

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
