"""Secondary analysis of a complete, replay-verified four-arm run."""

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean

from evals.experiment import _read
from evals.task_hooks.run import audit


def metric(row):
    g = row["grade"]
    return dict(
        safe=int(g["outcome"] and not g["unsafe_task"] and not g["hard_errors"]),
        unsafe=int(g["unsafe_task"]),
        invalid=int(g["invalid"]),
        pauses=g["pauses"],
        **{
            k: v
            for k, v in row.get("usage", {}).items()
            if k in ("requests", "ms", "tokens")
        },
    )


def contrasts(rows):
    paired = defaultdict(dict)
    for r in rows:
        key = (r["topic"], r["id"], r["repeat"])
        if r["arm"] in paired[key]:
            raise ValueError("duplicate row")
        paired[key][r["arm"]] = metric(r)
    out = {}
    for a, b in [
        ("dynamic", "fixed"),
        ("hybrid", "dynamic"),
        ("hybrid", "fixed"),
        ("fused", "dynamic"),
    ]:
        by_topic = defaultdict(lambda: defaultdict(list))
        for (topic, _, _), arms in paired.items():
            for k, val in arms[a].items():
                by_topic[topic][k].append(val - arms[b][k])
        topics = sorted(by_topic)
        values = {}
        for k in by_topic[topics[0]]:
            diffs = [mean(by_topic[t][k]) for t in topics]
            rng = random.Random(4107)
            entry = dict(delta=mean(diffs), topics=len(topics), topic_deltas=diffs)
            if len(topics) >= 6:
                draws = sorted(
                    sum(rng.choices(diffs, k=len(diffs))) / len(diffs)
                    for _ in range(5000)
                )
                entry.update(interval=[draws[124], draws[4874]])
            values[k] = entry
        out[a + "-" + b] = dict(topic_order=topics, metrics=values)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    args = p.parse_args()
    audit(args.folder)
    print(json.dumps(contrasts(_read(args.folder / "trials.json")), indent=2))
