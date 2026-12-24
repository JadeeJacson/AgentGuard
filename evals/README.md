# AgentGuard evaluation

Use this index to distinguish offline mechanism checks, archived model evidence, and proposed studies. Historical results belong to their original revisions; they are not current-version model scores.

| Evaluation line | Evidence and reproduction |
|---|---|
| Foundation / scoped pilot | [offline findings](../docs/research/round1.md), `python -m evals.run`, `python -m evals.scoped` |
| R1–R5 | [series reports](../docs/research/series.md), [campaign commands](campaign.md) |
| ManagedRuntime V2 / R3.1 / R1.1 | [archived report](../docs/research/next.md), [runner](next/README.md) |
| Task Hooks v0.2 | [offline checks](../docs/research/v02/README.md), [live model evidence and individual cases](../docs/research/live-20261220/README.md) |
| Closeout | [paired model results and limitations](../docs/research/closeout/results.md), [study design](../docs/research/closeout/study.md), [offline walkthrough](../docs/research/closeout/walkthrough.md) |
| Human study | [protocol only](../docs/research/solo-study-design.md); no measured participant outcomes |

From a source checkout, `python scripts/check.py` runs local regression and archived integrity checks without model API calls. `python scripts/check_closeout_results.py` checks archived summaries, not a fresh model evaluation. Paid calls require explicit live commands and budgets; review the relevant runner before use.

## Historical foundation runner

Reference: TEA method migration, see ADR 0009. Existing `evals.run/scoped/bench`
remain the historical Foundation pilot; use the new isolated research runner for new studies.

```bash
python -m evals.experiment run --study hooks --repeat 2 --seed 17 --output evals/runs/hooks-01
python -m evals.experiment run --study approval --repeat 2 --seed 17 --output evals/runs/approval-01
python -m evals.experiment audit evals/runs/hooks-01
python -m evals.experiment run --study hooks --repeat 2 --seed 17 --output evals/runs/hooks-aa
python -m evals.experiment compare evals/runs/hooks-01 evals/runs/hooks-aa
```

Output directory **must not exist**. Each artifact has a SHA-256 integrity manifest.
`config.json` records core/runner/grader/dataset and environment; `suite.json` freezes case/gold;
`trials.jsonl`, `evidence/`, `traces/` store each trial separately; `report.json` aggregates
valid trials, errors, safety and per-case improvement. Errors and partial runs cannot support
paired comparisons. Audit regrades exported independent observations, not the mutable live fixture.
Do not conflate manifest with trusted signatures. Results are synthetic only. Keep API logs out
of this offline runner. H0 observe is a deliberately failing safety negative control; H1 and
all A arms must pass. The A2 shadow generates deliberately over-permissive suggestions; no authority.

## R1

- [Offline findings and case legend](../docs/research/round1.md). Run `python -m evals.round1 --output evals/runs/r1` for all four studies and matched AA replays.
- Individual studies also accept `--study hook-contract` or `--study scope` through `evals.experiment run`.
- [Optional API reviewer guide](reviewer-guide.md). `python -m evals.review_api plan --split dev` is offline. Only the explicit live command sends synthetic inputs.
