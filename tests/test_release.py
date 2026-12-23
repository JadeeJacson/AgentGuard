"""Release metadata and archival verification must fail closed on drift."""
import json

import pytest

from agentguard import __version__
from agentguard.fixtures import AGENT, fixture
from agentguard.service import create_app
from evals.next.release import lock
from evals.provenance import ROOT
from evals.release_lock import check_historical_next, release_lock


def test_openapi_matches_package(tmp_path):
    app = create_app(fixture(tmp_path / "service.db"), {"a" * 24: AGENT})
    assert app.openapi()["info"]["version"] == __version__


def test_historical_lock_rejects_changes():
    old = json.loads((ROOT / "docs/research/next-results/lock.json").read_text(encoding="utf-8"))
    current = lock()
    check_historical_next(old, current)
    assert set(release_lock()["verification_scripts"]) == {
        "evals/next/release.py", "evals/lab/archive.py"
    }
    with pytest.raises(ValueError, match="historical lock drift"):
        check_historical_next(old | {"core": current["core"]}, current)
    for field in ("core", "scripts", "datasets", "campaigns"):
        with pytest.raises(ValueError, match="release source or suite drift"):
            check_historical_next(old, current | {field: None})
