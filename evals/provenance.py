"""TEA-inspired source boundaries; no dependency on TEA's runtime."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def fingerprint(value):
    data = json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def source_files(paths):
    # Newline-normalised text fingerprints work in Windows and Linux checkouts.
    return {Path(p).as_posix(): hashlib.sha256((ROOT/p).read_text(encoding="utf-8").encode()).hexdigest()
            for p in sorted(paths)}


def revision():
    def git(*args):
        return subprocess.check_output(["git",*args],cwd=ROOT,stderr=subprocess.DEVNULL,
                                       text=True,encoding="utf-8").strip()
    try:
        head = git("rev-parse","HEAD")
        dirty = bool(git("status","--porcelain","--","agentguard","evals","pyproject.toml"))
        return head + ("+dirty" if dirty else "")
    except (OSError,subprocess.CalledProcessError):
        return None


def boundaries(study=None):
    core = source_files([p.relative_to(ROOT).as_posix() for p in (ROOT/"agentguard").rglob("*.py")])
    judge = source_files(["evals/judge.py"])
    runner = source_files(["evals/episodes.py","evals/studies.py","evals/experiment.py","evals/paired_report.py","evals/provenance.py"])
    if study in ("scope", "hook-contract"):
        judge.update(source_files(["evals/episode_judge.py"]))
    return {"core_sha":fingerprint(core),"core_files":core,"grader_sha":fingerprint(judge),
            "runner_sha":fingerprint(runner)}


def environment():
    return {"os":platform.system(),"architecture":platform.machine(),
            "python":sys.version.split()[0],"implementation":platform.python_implementation()}
