# Gold standard — Phase 0 (M0)

Thirty real events, manually coded against `config/sindical/codebook.yaml` v0.1.0.
This dataset implements `IMPLEMENTATION_PLAN.md` §7 M0. All 30 cases use Amazon as
the anchor organization (`CLAUDE.md`, locked decision 7: “Phase 1 is vertical and
narrow: Amazon only”); at least ten belong specifically to the Make Amazon Pay arc
(2022–2025).

## How this batch was assembled

This first batch was researched and coded by an AI assistant (Claude) through search
and reading of real primary sources—not by a human researcher reading every original
document in full. That changes what “verified” means here, so this README is more
explicit than usual about provenance.

**Before treating this batch as the project's definitive gold standard, a human
researcher should: (a) open at least a sample of the `fonte_url` links and confirm
that `documento_texto` and `tier2_esperado` match the source; and (b) decide whether
the layer A classifications are acceptable, especially where
`notas_verificacao` contains a warning.**

## Verification protocol

The protocol was modeled after the
[Cornell/Illinois Labor Action Tracker](https://striketracker.ilr.cornell.edu/methodology.html),
whose methodology uses tiered sources—Tier I includes a union or organizing body's
own press release, the Bloomberg Law Work Stoppage Database, major news outlets, and
local news—and includes an event only when adequate verifiable information exists.

For this batch, the protocol was adapted as follows:

1. **A mandatory, checkable source.** Every event has a `fonte_url`, without
   exception (`GoldEvento.fonte_url` has been required since M0). Primary sources
   were preferred: 26 of 30 events come directly from UNI Global Union releases, the
   campaign organizer/coordinator, which qualifies as Tier I under the Cornell
   criterion for a release from the convening organization.
2. **`documento_texto` is a researcher summary, not a raw scrape.** Unlike the
   production pipeline (M2, `extract/text.py`, which uses Trafilatura on the real
   HTML), each event text here is a faithful summary written from the cited source,
   with one or two attributed verbatim excerpts when available. This is a deliberate
   limitation of this round, not of the format: the goal was to produce 30 real,
   checkable cases quickly. Raw scraping of these 30 URLs remains future work and
   would provide span offsets against actual HTML instead of a summary.
3. **Confidence.** All 30 layer A cases use `confianca: 1.0`. This does not mean
   certainty that an event occurred exactly as reported—that is a property of the
   source. It means that, given the text, the selected codebook category is the most
   direct reading.
4. **When a source does not name the local organizer,** `organizacoes_atores` uses
   the umbrella coalition (Amazon Global Union Alliance) instead of inventing a
   specific union. These cases are flagged in `notas_verificacao`.
5. **M0 acceptance criterion** (`IMPLEMENTATION_PLAN.md` §7): `outro` in fewer than
   20% of events. This batch has **0/30 (0%)** residual cases. Use
   `synditracker.eval.harness.carregar_gold` to recompute the result.

## The 30 events

| Date | Country or countries | Layer A | Source |
|---|---|---|---|
| 2013-05-14 | DE | `greve_total` | [Jacobin](https://jacobin.com/2017/06/amazon-germany-union-strikes-works-councils) |
| 2018-07 | DE, PL, ES, GB | `solidariedade_transfronteirica` | [In These Times](https://inthesetimes.com/article/amazon-strike-jeff-bezos-germany-spain-poland-workers-labor) |
| 2022-11-03 | — | `criacao_de_rede` | [UNI Global Union](https://uniglobalunion.org/news/amazonalliance/) |
| 2022-11-25 | DE | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | FR | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | US | `paralisacao` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | IE | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | ZA | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2022-11-25 | BD | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/map22/) |
| 2023-10-27 | GB | `reuniao_de_rede` | [UNI Global Union](https://uniglobalunion.org/news/map-summit/) |
| 2023-11-24 | GB | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | IT | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | US | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | ES | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | JP | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | CA | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2023-11-24 | BD | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/makeamazonpay2023/) |
| 2024-11-25 | DE | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/map24/) |
| 2024-11-25 | FR | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/map24/) |
| 2024-11-25 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/map24/) |
| 2025-11-28 | DE | `greve_total` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | IN | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | ZA | `coalizao_com_ong` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | CO | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | ID | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | AU | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-11-28 | BD | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |
| 2025-12-01 | US | `campanha_denuncia` | [UNI Global Union](https://uniglobalunion.org/news/make-amazon-pay-day-2025/) |

Layer A distribution: `campanha_denuncia` 13, `greve_total` 9,
`coalizao_com_ong` 4, `solidariedade_transfronteirica` 1,
`criacao_de_rede` 1, `reuniao_de_rede` 1, `paralisacao` 1, and `outro` 0.

## Methodological findings from this batch

These findings are signals, not software defects.

- **No `greve_parcial` case appeared.** Strikes documented in the Make Amazon Pay
  campaign are consistently described as complete stoppages at one or more named
  warehouses (`greve_total` under the codebook definition), not partial stoppages
  inside one site. If this remains true when the real-document backlog is coded in
  M2+, the project should reconsider whether `greve_parcial` is genuinely rare or
  whether its definition needs adjustment.
- **North/South asymmetry in action form.** In countries with recognized collective
  bargaining for Amazon workers—Germany; the United Kingdom from 2023; Italy; Spain;
  and the United States from 2023—the predominant action is a formal strike. In
  almost every other country in this batch—India, Bangladesh, Indonesia, Colombia,
  South Africa, and Australia—the action is a public demonstration or denunciation,
  without formally organized Amazon workers able to stop operations. This is
  directly relevant to the project's North/South argument in layer C
  (`intermediacao`).
- **Layer A categories with no real example in this batch:** `queixa_ocde_pcn`,
  `queixa_oit`, `acao_lei_diligencia_devida`, `acordo_marco_global`, `boicote`, and
  `greve_parcial`. A specific search for a UNI complaint against Amazon before an
  OECD national contact point found no confirmed case, unlike documented complaints
  involving IKEA, Prosegur, and Falabella. It may not exist; the absence is not
  necessarily a search failure. `acordo_marco_global` is also likely to remain empty
  for a long time because Amazon is known to resist global framework agreements,
  unlike companies such as H&M and Inditex. This matters before writing M4 few-shot
  prompts: synthetic examples should not be forced merely to cover every category.

## First measurement against this gold set (2026-08-27)

`synditracker eval --stage tier2` became available on this date, and this was the
first Tier 2 evaluation against the gold set. Two runs separated model signal from
LLM noise:

| Field | Run 1 | Run 2 |
|---|---:|---:|
| **Valid JSON (schema adherence)** | **30/30 — 100%** | **30/30 — 100%** |
| `tipo_repertorio` | 25/30 — 83.3% | 24/30 — 80.0% |
| `data_evento` | 25/30 — 83.3% | 27/30 — 90.0% |
| `paises` | 29/29 — 100% | 29/29 — 100% |
| `empresas_alvo` | 30/30 — 100% | 30/30 — 100% |

**The risk declared in `CLAUDE.md`—JSON schema adherence as a real risk for the
low-cost model—did not materialize:** all 60 calls returned JSON that validated
against `ExtracaoEvento`. This was a claim to measure rather than assume, and it was
measured.

### The four systematic disagreements are errors in this gold set, not the model

The confusion `coalizao_com_ong → campanha_denuncia` appeared in **both runs for the
same four events**. It is systematic, not random noise:

- `2022-11-ie-protesto-ambiental-dublin`
- `2022-11-za-protesto-terra-sagrada`
- `2024-11-fr-protestos-attac`
- `2025-11-za-acao-cidade-do-cabo`

Codebook v0.1.0 defines `coalizao_com_ong` as a formal joint action—joint statement,
shared campaign, or joint funding—**between a union organization and one or more
NGOs**. Both conditions are required, and the union component is absent here.

**None of the four `documento_texto` values names a union organization.** In order,
they name “environmental campaigners,” “campaigners” from Khoi and San communities,
“the tax-justice NGO ATTAC,” and “campaigners.” Two cases acknowledge this in their
own `notas_verificacao` by saying that the specific environmental organization was
not named in the source read.

Under the written codebook, all four are `campanha_denuncia`: organized public
disclosure of the target company's practices—such as environmental harm or rights
violations—without an explicit boycott call. That is exactly what the texts describe.

**The error has a name, and the project architecture exists to prevent it.** These
actions occurred during Make Amazon Pay days, and Make Amazon Pay *is* a formal
coalition of unions and more than 80 NGOs. The coalition is real at the **campaign**
level, not necessarily at the event level. Assigning a campaign property to an
`Evento` violates locked decision 3 inside the gold set itself: a `Campanha` sits
above an `Evento` and is never extracted from a single document.

**This is a review by the same AI assistant that assembled the batch, not human
ratification.** The warning at the top of this README remains fully applicable. The
evidence nevertheless supports two concrete options, which a researcher must choose:

1. **Correct the four labels** to `campanha_denuncia` while preserving the codebook.
   This would raise `tipo_repertorio` from about 83% to 96.7%.
2. **Broaden `coalizao_com_ong`** to admit NGO-led actions inside a union-coordinated
   campaign. This requires explaining how a coder can know the campaign-level fact
   from one isolated document; the honest answer is that the document may not say.

The measurement supports option 1. Option 2 reintroduces at event level exactly the
inference prohibited by locked decision 3.

**No correction was applied here on purpose.** Changing gold labels changes the
ruler, and the party taking the measurement should not change the ruler alone.

### What this measurement does not cover

All 30 documents use **`documento_idioma: "en"`**. The PT-BR and European-language
quality risk listed in `CLAUDE.md` beside the schema risk remains entirely unmeasured
here. The command prints this warning after every run so the rate is not mistaken for
a general result.

### A robustness defect discovered while running the evaluation

One early run failed midway with `'NoneType' object is not iterable`, caused by an
upstream OpenRouter provider (`Relace`) returning a response without `tool_calls`.
The failure discarded the 29 events already processed.

The production pipeline already handled this condition: `stages.rodar_tier1` counts
the document as a failure and continues. **The evaluation harness was less robust
than the pipeline it measured.** It was corrected so call failures are reported in
`erros`, separately from classification disagreements in `discordancias`. “The model
selected something else” and “the call did not complete” are different diagnoses;
combining them obscures which problem occurred.

## Format

See the `GoldEvento` docstring in
[`src/synditracker/eval/harness.py`](../src/synditracker/eval/harness.py) for the full
validated schema (Pydantic with `extra="forbid"`). Reload and validate the set at any
time:

```bash
synditracker eval --gold gold/ --stage tier1
```

Evaluate extraction—layer A, dates, countries, and companies—with:

```bash
synditracker eval --gold gold/ --stage tier2
```
