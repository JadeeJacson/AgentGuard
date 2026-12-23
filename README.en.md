# AgentGuard

[![CI](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/JadeeJacson/AgentGuard/actions/workflows/check.yml)
[![Python](https://img.shields.io/badge/Python-3.11%2B-306998)](pyproject.toml)
[![MIT](https://img.shields.io/badge/license-MIT-167563)](LICENSE)
[![Release](https://img.shields.io/github/v/release/JadeeJacson/AgentGuard)](https://github.com/JadeeJacson/AgentGuard/releases)

[中文](README.md) · [Release notes](CHANGELOG.md) · [Python integration](docs/integration.md) · [Study results](docs/research/closeout/results.md)

**Recoverable tool approvals and execution checks for Python agents.**

An agent asks to read an archive. You click **Approve** twice because the page looks stuck. Could the second click authorize a report overwrite?

An earlier Python helper approved whichever request was pending when the call arrived. By the second call, the agent could already be waiting to write. In v0.3, each decision must carry the request ID and full digest from the plan you saw. A [regression test](tests/test_closeout_runtime.py#L652) restarts the driver between clicks and checks the database.

![Illustrated offline run. Approve both actions for one write, or reject the read to preserve the draft.](docs/assets/demo.gif)

## Run both outcomes

Use Python 3.11 or later. Once cloned, the demo runs offline with the standard library, a scripted model and a simulated reviewer.

```bash
git clone https://github.com/JadeeJacson/AgentGuard.git
cd AgentGuard
python -m guard_runtime.closeout
python -m guard_runtime.closeout --reject
```

The task requires two reads in order, followed by one report. The model tries an extra read and omits a required review from its proposal. The host blocks the extra read. The process that requested the archive exits. A fresh interpreter resumes the pending plan from SQLite.

| Decision | Status | Report | Version | Writes after another resume |
|---|---|---|---:|---:|
| Approve read and write separately | DONE | `June\|May` | 2 | 1 |
| Reject the archive read | STOPPED | `draft` | 1 | 0 |

The [demo](guard_runtime/closeout/demo.py) checks the recorded effects, report text and version in a fresh temporary database for each run. A mismatch fails the command.

## Integrate a reviewer

The host sets the read order, review requirements and output. Optional planning is off by default and can only tighten the contract. The gateway rechecks authority and input versions inside the write transaction. The host then compares the final answer with recorded effects and current resources.

This example rejects the first request after reconstructing the driver. The fixture uses a fixed clock and test identities. In an application, authenticate the reviewer independently and carry the original preview fields through the UI.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from guard_runtime.closeout.demo import open_run, REVIEWER

with TemporaryDirectory() as folder:
    db = Path(folder) / "run.sqlite"
    assert open_run(db, create=True).start()["status"] == "PAUSED"
    rt = open_run(db)
    view = rt.preview(REVIEWER)
    assert view["plan"]["args"]["resource"] == "archive"
    ticket = view["receipt"]
    result = rt.review(
        REVIEWER, False, request_id=ticket.request_id, plan_digest=ticket.plan_digest
    )
    assert result["status"] == "STOPPED"
    assert rt.report()["write_effects"] == 0
```

Use one trusted Python driver per run, on a single machine with synthetic SQLite resources. The model has no direct database or tool access. Files, shell commands and remote services require separate isolation and reconciliation. A consistent report can still be wrong. To check it against a trusted reference, supply an expected digest.

## What the experiment showed

In a historical single-model study, 96 synthetic holdout tasks ran twice per arm under the same mandatory contract and scripted approvals. Choosing the first read together with optional restrictions improved safe completion from **106/192 to 136/192**. Total tokens rose 10.17% and review pauses increased from 250 to 295.

Across 320 development and holdout replays, removing the optional restrictions while keeping the first read and model responses fixed changed no completion verdicts. The study cannot isolate a causal gain from those restrictions. The revised protocol has engineering checks only.

```bash
python scripts/check_closeout_results.py
python -m pip install -e ".[service,test]"
python scripts/check.py
```

The first command checks the public aggregates and freeze manifest. Replaying individual model responses requires the private research bundle. See the [study](docs/research/closeout/results.md), [design decisions](docs/adr/README.md) and [source walkthrough](docs/research/closeout/walkthrough.md) in Chinese.
