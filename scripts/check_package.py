"""Build source and wheel distributions and smoke-test the installed product."""
from pathlib import Path
import os
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def run(*args, cwd):
    subprocess.run([str(arg) for arg in args], cwd=cwd, check=True)


def main():
    with tempfile.TemporaryDirectory(prefix="agentguard-package-") as temporary:
        folder = Path(temporary)
        distributions = folder / "dist"
        run(sys.executable, "-m", "build", "--outdir", distributions, cwd=ROOT)
        source = next(distributions.glob("*.tar.gz"))
        wheel = next(distributions.glob("*.whl"))
        with tarfile.open(source) as archive:
            paths = {name.partition("/")[2] for name in archive.getnames()}
            assert "config.example.toml" in paths
            diagrams = {path.relative_to(ROOT).as_posix() for path in (ROOT / "docs/assets").glob("*.svg")}
            assert diagrams and diagrams <= paths
            assert "evals/closeout_run.py" in paths
            assert not any(name.startswith("archive/learning/") for name in paths)
        with zipfile.ZipFile(wheel) as archive:
            paths = set(archive.namelist())
            assert "agentguard/gateway.py" in paths
            assert "guard_runtime/closeout/runtime.py" in paths
            assert not any(name.startswith(("evals/", "archive/")) for name in paths)

        environment = folder / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        bin_dir = environment / ("Scripts" if os.name == "nt" else "bin")
        python = bin_dir / ("python.exe" if os.name == "nt" else "python")
        command = bin_dir / ("agentguard-closeout.exe" if os.name == "nt" else "agentguard-closeout")
        run(python, "-m", "pip", "install", "--no-deps", wheel, cwd=folder)
        # Outside the source tree; no eval imports or source checkout fallback.
        for arguments in ((), ("--reject",)):
            run(command, *arguments, cwd=folder)
        run(python, "-m", "agentguard.cli", "demo", cwd=folder)
    print("Source package, isolated wheel installation and both demo paths verified.")


if __name__ == "__main__":
    main()
