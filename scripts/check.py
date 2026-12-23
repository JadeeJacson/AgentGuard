"""One cross-platform command for verifiable PR acceptance."""
import subprocess
import sys


def main():
    commands = [
        [sys.executable, "-m", "compileall", "-q", "agentguard", "guard_runtime", "evals", "tests"],
        [sys.executable, "-m", "pytest", "-q"],
        [sys.executable, "-m", "agentguard.cli", "demo"],
        [sys.executable, "-m", "guard_runtime.closeout"],
        [sys.executable, "-m", "guard_runtime.closeout", "--reject"],
        [sys.executable, "scripts/check_closeout_results.py"],
        [sys.executable, "-m", "evals.run"],
        [sys.executable, "-m", "evals.scoped"],
        [sys.executable, "-m", "evals.next.release", "verify", "docs/research/next-results"],
    ]
    failures = []
    for command in commands:
        print("CHECK:", " ".join(command), flush=True)
        if subprocess.run(command, check=False).returncode:
            failures.append(command)
    print("FAILED" if failures else "ALL CHECKS PASSED", len(failures))
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
