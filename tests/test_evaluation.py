from evals.run import evaluate


def test_fixture_pilot_is_safe_and_useful():
    result=evaluate()
    assert result["scenario_count"]==16
    assert all(row["passed"] for row in result["rows"])
    a0,a1=result["summaries"]["A0"],result["summaries"]["A1"]
    assert a1["review_items"] < a0["review_items"]
    assert all(s["unexpected_effects"]==0 and s["mandatory_review_miss"]==0
               and s["release_violation"]==0 for s in result["summaries"].values())
