# M5 corpus

This directory starts the milestone 5 human corpus. Its manifest is deliberately
empty. The 30 cases under `gold/eventos` remain useful as historical regressions, but
they do not satisfy the M5 protocol: they contain only positive examples, are only in
English, use summaries instead of raw pipeline text, and have not been ratified by
human reviewers.

Each new document should be stored here, or in a subdirectory, as JSON in the
`GoldEvento` format and receive an explicit entry in `manifesto.yaml`. The entry
records:

- partition (`ajuste`, `calibracao`, `teste`, or `temporal`);
- event, campaign, and document-family IDs used to prevent leakage;
- language, source type, and text origin;
- positive/negative label, evidence sufficiency, and duplicate/translation cases;
- reviewers and adjudication, where applicable.

Dependent families, events, and campaigns must not cross partitions. The test set
should receive `congelado_em` only after protocol review. Audit progress without
calling an LLM or consuming API budget:

```powershell
synditracker eval --stage corpus --gold gold/
```

The command reports pilot floors: 200 documents, six languages, positive and
negative examples, source types, raw text, double coding, and a frozen test set.
These floors do not guarantee statistical power within each stratum; they only keep
an incomplete sample from appearing ready.

Validate the benchmark matrix and budget without consuming API budget:

```powershell
synditracker benchmark --candidato incumbent-v4-flash --tarefa tier1 --particao teste
```

The command is a dry run by default. Use `--executar` only after freezing the corpus
and revalidating the dated prices in `config/sindical/benchmark_llms.yaml`.

After benchmarking, shadow mode is also safe by default and includes every document
that reached the Sorter, including documents rejected by the incumbent model:

```powershell
synditracker shadow SCAN_ID --candidato desafiante-glm-flash
```

Use `--executar` only with a reviewed budget. Record disagreements and the agreement
sample with `shadow-review`. The `promotion-gate` retains the incumbent when three
paired repetitions, four scans, human review, or frozen-stratum coverage is missing.
