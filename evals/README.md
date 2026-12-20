# AgentGuard evaluation

**2026-12-20** · [ManagedRuntime V2、Hooks 计时与 R5.1](../docs/research/next.md) · [R3.1 / R1.1 运行指南](../evals/next/README.md) · [个人实验设计](../docs/research/solo-study-design.md)

**R1–R5** · [实验报告](../docs/research/series.md) · [复现、API 与真人实验](../evals/campaign.md) · [ADR](../docs/adr/README.md)

扩展实验在 evals/lab。TEA 双宿主、合成许可实验、因子组合和压测已执行。模型 API 与真人实验待采集。下方保留基础版本说明。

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
