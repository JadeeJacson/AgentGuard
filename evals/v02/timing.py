"""Paired timing of the actual task gates, excluding planning, SQL and network."""

import json
import platform
import random
import statistics
import time

from agentguard.hooks import Event, Gate, HookEngine
from guard_runtime.task import Contract
from guard_runtime.task.runtime import _compile


def benchmark(blocks=400, seed=41):
    rng = random.Random(seed)
    base = HookEngine()
    contract = Contract(("orders",), "report")
    engines = {
        "admin_only": base,
        "contract": _compile(base, contract, (), "1"),
        "proposed": _compile(
            base,
            contract,
            (("max_bytes", 16384), ("nonempty", None), ("deny_read", "orders")),
            "2",
        ),
    }
    result = {}
    for n in (128, 8192, 16384):
        for ev, payload in [
            (
                Event.TOOL_INTENT,
                dict(tool="write", args=dict(resource="report", content="a" * n)),
            ),
            (Event.BEFORE_STOP, dict(run_id="run", candidate_final="a" * n)),
        ]:
            rows = []
            order = list(engines)
            for i in range(blocks + 20):
                rng.shuffle(order)
                row = {}
                for arm in order:
                    engine = engines[arm]
                    start = time.perf_counter_ns()
                    out = engine.dispatch(ev, payload)
                    row[arm] = (time.perf_counter_ns() - start) / 1000
                    if out.gate != Gate.PASS:
                        raise ValueError("not a pass path")
                if i >= 20:
                    rows.append(row)

            def stats(xs):
                return [
                    round(statistics.median(xs), 3),
                    round(sorted(xs)[int(0.95 * len(xs)) - 1], 3),
                ]

            result[f"{ev.value}-{n}"] = {
                arm: stats([r[arm] for r in rows]) for arm in engines
            }
            for ref in ("contract", "admin_only"):
                result[f"{ev.value}-{n}"]["proposed_minus_" + ref] = stats(
                    [r["proposed"] - r[ref] for r in rows]
                )
    return dict(
        python=platform.python_version(),
        os=platform.system(),
        seed=seed,
        blocks=blocks,
        units="microseconds [p50,p95]",
        results=result,
    )


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
