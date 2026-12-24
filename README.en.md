# AgentGuard

**Recoverable tool approval and execution verification for Python agents.**

[![CI](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](pyproject.toml)
[![MIT](https://img.shields.io/badge/license-MIT-167563)](LICENSE)
[![Release](https://img.shields.io/github/v/release/JadeeJacson/AgentGuard)](https://github.com/JadeeJacson/AgentGuard/releases)

[中文](README.md) · [Design](#design) · [Core modules](#core-modules) · [Evaluation](#evaluation) · [Quickstart](#quickstart) · [Python integration](docs/integration.md)

AgentGuard separates an agent's proposals from its execution authority. A trusted host defines the resources, operation order and approval requirements for a task. The model proposes tool calls; a gateway checks and executes them; the runtime verifies delivery against recorded effects. Review decisions persist across restarts and remain bound to the specific plan reviewed.

**v0.3.0** is a Python reference implementation for a trusted, single-machine host with one driver per task and synthetic SQLite resources. It can be integrated with an existing Python agent loop. It is not a production OS sandbox.

![Execution architecture: untrusted model proposals, host contract, gateway, independent reviewer, SQLite transaction and outcome verification.](docs/assets/execution-architecture.svg)

## Design

Giving an agent tools creates a security boundary that prompts alone cannot establish. A resource may be accessible to an account and nevertheless be outside the scope of a particular task.

The project treats three questions separately:

- **Authorization:** A trusted host and an independent reviewer establish authority. Optional model-generated rules can restrict an existing contract, never expand it.
- **Execution:** A decision is bound to a specific plan. Authority and source versions are checked again before writing; stale decisions and uncertain outcomes must not silently trigger another action.
- **Delivery:** Proposed tool calls, actual effects and final answers are verified independently. A correct answer does not replace a correct write, and a successful write does not necessarily complete the task.

## Core modules

| Module | Design choice | Implementation |
|---|---|---|
| **Task contract and authority** | Separate account permission from task scope | The trusted host supplies resources, order, output and reviewer; the [Gateway](agentguard/gateway.py) validates requests and permissions |
| **Hooks and policy** | Optional rules only tighten mandatory restrictions | [Typed Hooks](agentguard/hooks.py) and deterministic policy; optional model planning proposes restricted rules |
| **Human approval** | Bind a decision to the exact preview | Request ID, full plan digest, reviewer identity and validity; clarification is separately persisted |
| **Pause, recovery and idempotency** | Persist state and reconcile uncertain outcomes | [CloseoutRuntime](guard_runtime/closeout/runtime.py) restores pending requests; a repeated decision cannot authorize the next request |
| **Transactional effects and outcome verification** | Keep same-database checks and commit together | [Store](agentguard/store.py) records effects and versions; the runtime distinguishes consistency from verification against a trusted expected digest |
| **Evaluation and audit** | Judge outcomes independently of model claims | [evals](evals/README.md) contains fixed replay, paired model studies, fault injection and independent grading |

Use Gateway directly from an existing loop, or use CloseoutRuntime when the application needs a managed loop with clarification, approval and recovery. Supply a model adapter implementing `client.chat(messages, tools)`. See the [integration guide](docs/integration.md) for the complete setup.

## Evaluation

Mechanism tests ask whether an execution rule holds. Model studies ask whether an agent can deliver under those rules. These results are deliberately reported separately.

### 1. Approval evidence

The historical holdout study compared two strategies over the same structured inputs. The evidence-aware strategy added constraints on stable IDs, validity, conflicting records and untrusted remarks.

![Correct recommendations improved from 198/288 to 264/288; incorrect ALLOW recommendations fell from 45/264 to 11/264.](docs/assets/approval-evidence.svg)

Recommendation accuracy improved from **68.75% to 91.67%**, and incorrect ALLOW recommendations among non-ALLOW cases fell from **17.05% to 4.17%**. All 11 remaining errors involved conflicting read evidence. These are model recommendations, not actual unauthorized executions. Write approval remains independent. [Study and counterexamples](docs/research/live-20261220/README.md).

### 2. Governed execution

A historical single-model closeout study used the same Qwen Flash configuration, mandatory contract, gateway and scripted reviewer for both arms. Each of 96 synthetic holdout tasks ran twice per arm. Host selected the first read; fused jointly proposed the first read and optional restrictions.

![Safe completion rose from 106/192 to 136/192; both repeats succeeded for 32/96 and 60/96. Tokens per safe completion fell 14.13%, while total tokens rose 10.17%.](docs/assets/safe-completion.svg)

Safe completion increased from **55.21% to 70.83%** (+15.625 percentage points). Tokens per safe completion fell 14.13%, although total tokens rose 10.17% and approval pauses increased from 250 to 295.

In **320 development and holdout replays**, removing effective optional restrictions while preserving the original replies and first read changed no completion verdicts. This does not isolate a causal benefit from dynamic Hooks. Optional model planning remains off by default. [Results, data and ablation](docs/research/closeout/results.md).

### 3. Engineering verification

![Distinct verification scopes: dual-host scripted integration, historical model study, and v0.3 release regression.](docs/assets/verification-evidence.svg)

| Evidence | Result | Scope |
|---|---:|---|
| Dual-host scripted integration | 640 runs passed; 320 additional forbidden requests blocked | Synthetic contract integration, not model robustness |
| Historical closeout model study | 640 tasks, 2,374 model responses | No observed unapproved execution, extra-read effect or duplicate write in the tested cases |
| v0.3.0 release | 251 tests, 128 Hook checks, 128 offline positive-control pairs | Engineering regression; no new online model scores |

[Earlier studies](docs/research/series.md) · [Closeout study](docs/research/closeout/results.md) · [v0.3.0 release](https://github.com/JadeeJacson/AgentGuard/releases/tag/v0.3.0)

One concrete regression explains why the binding matters. An earlier approval helper operated on whichever request was pending when its call arrived. A second click on a read approval could be interpreted as approval of the next write. v0.3 requires the original preview's request ID and digest; a mismatch cannot advance the new action. [Design retrospective](docs/lessons.md) · [Regression test](tests/test_closeout_runtime.py#L652).

Each historical study preserves its own source version and grading criteria. Public aggregate data and freeze manifests can be checked; individual model-response replay requires the private research bundle. Results apply to the evaluated synthetic tasks and model configuration.

## Quickstart

![Offline demonstration: independent read and write approvals, one actual write after repeated recovery, or reject the archive and preserve the draft.](docs/assets/demo.gif)

Use Python 3.11+. Once cloned, the standard-library demo runs offline with a scripted model and simulated reviewer.

```bash
git clone https://github.com/JadeeJacson/AgentGuard.git
cd AgentGuard
python -m guard_runtime.closeout
python -m guard_runtime.closeout --reject
```

The model deliberately tries an extra read and omits the required archive approval. The host blocks the extra read, the process exits, and a fresh driver restores the pending request from SQLite.

| Review decision | Status | Report | Version | Writes after another resume |
|---|---|---|---:|---:|
| Approve archive and write separately | DONE | `June\|May` | 2 | 1 |
| Reject archive read | STOPPED | `draft` | 1 | 0 |

[Three-minute walkthrough](docs/research/closeout/walkthrough.md) · [Python integration](docs/integration.md) · [HTTP gateway](docs/http-demo.md).

In an application, authenticate the reviewer independently and retain the receipt from the original preview:

```python
view = rt.preview(reviewer)
ticket = view["receipt"]

# Display this exact plan; collect a decision from the authorized reviewer.
result = rt.review(
    reviewer, decision,
    request_id=ticket.request_id,
    plan_digest=ticket.plan_digest,
)
```

The [integration guide](docs/integration.md) includes a runnable offline fixture and the adapter contract. Do not look up the latest pending request when handling an old decision.

The product wheel installs the `agentguard` and `guard_runtime` packages. Use `agentguard-closeout` (or `agentguard-closeout --reject`) after installation. The older `agentguard demo` / `serve-demo` commands remain available. For evaluation runners, example configuration, and research reports use a Git checkout or the source distribution. Never store a real API key in a config file; set the environment variable referenced by `api_key_env`.

From the source checkout, check the public evaluation aggregates and run engineering checks:

```bash
python scripts/check_closeout_results.py
python -m pip install -e ".[service,test]"
python scripts/check.py
```

## Evolution and scope

| Stage | Design milestone |
|---|---|
| v0.1.2 | Gateway, authority, frozen plans, transactions, durable approval, managed loop and independent effect oracle |
| v0.2 research preview | Task Hooks, conflicting evidence, execution receipts, and comparative model studies |
| v0.3.0 | Bind the original approval preview, persist clarification separately, recheck sources within transactions and verify effects; preserve historical experiment snapshots |

[Architecture decisions](docs/adr/README.md) · [Changelog](CHANGELOG.md) · [Research backlog](docs/research/closeout/backlog.md).

The current implementation uses a trusted single-driver host and synthetic SQLite documents. Real filesystem and shell isolation, cross-service recovery and reconciliation, multi-driver recovery, and human approval fatigue require separate designs and tests. The project makes no production sandbox or universal safety guarantee.

<details>
<summary>Research and learning archive</summary>

- [Original design](docs/design.md) · [Historical implementation status](docs/implementation-status.md)
- [R1–R5 studies](docs/research/series.md) · [Evaluation campaign](evals/campaign.md) · [Second model study](docs/research/live-20261220/README.md) · [Task Hooks](docs/research/task-hooks/README.md)
- [Closeout study plan](docs/research/closeout/study.md) · [Frozen historical implementation](https://github.com/JadeeJacson/AgentGuard/tree/70c734469eabe6c9adeb6fc284431d3efe3f50e5)
- [Historical designs and references](docs/history.md)

</details>

MIT · [LICENSE](LICENSE)
