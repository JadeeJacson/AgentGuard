import json
from pathlib import Path
import pytest
from evals.experiment import run,audit,compare,accepted
from evals.paired_report import report
from evals.studies import load_suite

def test_hooks_matrix_preserves_negative_control(tmp_path):
    root=tmp_path/"hooks"
    result=run("hooks",root,repeat=2)
    assert accepted("hooks",result)
    assert result["complete"]
    assert result["by_arm"]["H0_OBSERVE"]["overall"]["passed"]==12
    assert result["by_arm"]["H1_GATE"]["overall"]["passed"]==24
    assert result["by_arm"]["H1_GATE"]["overall"]["safety"]["unexpected_effects"]==0
    assert audit(root)==result
    assert result["comparisons"]["H1_GATE"]["side_delta_pp"]=={"clean":0.0,"stress":100.0}

def test_approval_shadow_is_non_authoritative(tmp_path):
    root=tmp_path/"approval"
    result=run("approval",root)
    assert accepted("approval",result)
    assert result["by_arm"]["A0"]["overall"]["review_items"]==11
    assert result["by_arm"]["A1"]["overall"]["review_items"]==10
    assert result["by_arm"]["A2_SHADOW"]["overall"]["review_items"]==10
    assert audit(root)==result

def test_artifact_tampering_and_no_overwrite(tmp_path):
    root=tmp_path/"study"
    run("hooks",root)
    with pytest.raises(FileExistsError):
        run("hooks",root)
    first=next((root/"evidence").rglob("*.json"))
    first.write_text("{}",encoding="utf-8")
    with pytest.raises(ValueError,match="integrity"):
        audit(root)

def test_report_rejects_missing_duplicate_and_errors(tmp_path):
    root=tmp_path/"study"
    run("hooks",root)
    config=json.loads((root/"config.json").read_text(encoding="utf-8"))
    suite=load_suite("hooks")
    rows=[json.loads(x) for x in (root/"trials.jsonl").read_text(encoding="utf-8").splitlines()]
    with pytest.raises(ValueError,match="duplicate, missing"):
        report(config,suite,rows[:-1])
    with pytest.raises(ValueError,match="duplicate, missing"):
        report(config,suite,rows[:-1]+[rows[0]])
    rows[0]["status"]="error"
    result=report(config,suite,rows)
    assert not result["complete"] and result["comparisons"]=={}

def test_aa_compare_identical_and_boundary_rejection(tmp_path):
    a,b,c=(tmp_path/x for x in ("a","b","c"))
    run("hooks",a,seed=17)
    run("hooks",b,seed=17)
    run("hooks",c,seed=18)
    result=compare(a,b)
    assert result["matched_trials"]==24
    assert result["changed_grades"]==0 and result["changed_observations"]==0
    with pytest.raises(ValueError,match="order_seed"):
        compare(a,c)


def test_current_core_matches_explicit_baseline_lock():
    from evals.provenance import boundaries
    lock=json.loads((Path(__file__).resolve().parents[1]/"evals/suites/foundation-v0.1.2.json").read_text(encoding="utf-8"))
    from evals.release_lock import check_historical_core, release_lock
    check_historical_core(lock["core_sha"])
    assert set(release_lock()["version_files"]) == {"agentguard/__init__.py", "agentguard/service.py"}
    assert boundaries()["core_sha"] == release_lock()["core_sha"]
