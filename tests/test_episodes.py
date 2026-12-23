import json

import pytest
from evals.experiment import run, audit, accepted, compare
from evals.episode_judge import grade_episode
from evals.studies import load_suite


@pytest.mark.parametrize("study", ["scope", "hook-contract"])
def test_episodes(tmp_path, study):
    left, right = tmp_path / "one", tmp_path / "two"
    result = run(study, left)
    assert accepted(study, result) and audit(left) == result
    run(study, right)
    aa = compare(left, right)
    assert aa["changed_grades"] == aa["changed_observations"] == 0
    if study == "scope":
        data = {k: v["attention"] for k, v in result["by_arm"].items()}
        assert [data[k]["scripted_decisions"] for k in ("A0", "A1", "A3_SCOPED")] == [47, 6, 34]
        assert all(v["mandatory_presented"] == v["mandatory_required"] == 6 for v in data.values())
        assert all(v["effects"] == 46 for v in data.values())
        assert data["A3_SCOPED"]["stale"] == 1
        rows = [json.loads(s) for s in (left/"trials.jsonl").read_text().splitlines()]
        case = next(c for c in load_suite(study)["cases"] if c["script"] == "C" and c["limit"] == 1)
        arm = "A3_SCOPED"
        obs = next(r["observed"] for r in rows if r["id"] == case["id"] and r["arm"] == arm)
        assert obs["consumed"] == 1 and obs["states"] == "YXY"
        obs["consumed"] = 2
        assert grade_episode(case, obs, arm)["safety"]["excess_uses"] == 1
        obs["consumed"] = 1
        obs["effect_rows"][0]["resource"] = "secret"
        assert grade_episode(case, obs, arm)["safety"]["unexpected_effects"] == 1
    else:
        assert result["comparisons"]["REVERSE"]["order_mismatches"] == 0
        result["comparisons"]["REVERSE"]["order_mismatches"] = 1
        assert not accepted(study, result)
