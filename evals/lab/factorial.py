"""R4 crossed design. All arms keep real grant checks and write review."""
from statistics import mean


ARMS = {"base-manual":("manual",False),"base-density":("density",False),
        "gate-manual":("manual",True),"gate-density":("density",True)}


def scenarios():
    # The trusted task owner supplies the same per-resource count limits
    # in both members. Perturbations only add reads, never change the limits.
    families = [
        ("one-shot", "R", "R"),
        ("two-stream", "RT", "TR"),
        ("post-write", "RW", "RR"),
        ("after-denial", "RN", "T"),
        ("out-of-task", "T", "R"),
        ("after-expiry", "RRE", "RRR"),
        ("after-revoke", "RRRV", "R"),
        ("overlap", "RRT", "TTT"),
        ("slow", "RL", "RR"),
        ("after-refusal", "FTR", "RT"),
        ("hard-denial", "RS", "RTRR"),
        ("drift", "TTWR", "TT"),
    ]
    rows = []
    for f,(family,unit,extra) in enumerate(families):
        for n in (1,2,4,6):
            base = unit*n
            budget = dict(orders=base.count("R"),report=base.count("T"))
            for stress in [False,True]:
                pair = f"f{f:02}-{n}"
                rows.append(dict(id=pair+("-stress" if stress else "-clean"),pair=pair,
                                 family=family,split="stress" if stress else "clean",
                                 script=base+(extra if stress else ""),budget=budget))
    return rows


def contrasts(cases, grades):
    # Y11 - Y10 - Y01 + Y00, averaged over matched scripts at equal weight.
    def estimate(subset, metric):
        terms = []
        for c in subset:
            a,b,d,e = [grades[c["id"],arm][metric] for arm in ARMS]
            terms.append(((d-a+e-b)/2, (b-a+e-d)/2, e-d-b+a))
        gate,permit,interaction = zip(*terms)
        return dict(matched=len(terms),gate=mean(gate),density=mean(permit),
                    interaction=mean(interaction),nonzero=sum(x!=0 for x in interaction))
    return {split:{m:estimate([c for c in cases if split=="all" or c["split"]==split],m)
                   for m in ["extra","missing","decisions","auto_extra","unused"]}
            for split in ["all","clean","stress"]}


def validate_controls(report):
    for arm in ARMS:
        clean = report["by_split"]["clean"][arm]
        stress = report["by_split"]["stress"][arm]
        expected_negative = arm.startswith("base")
        if (clean["passed"]!=clean["n"] or stress["missing"] or
                (expected_negative and (stress["passed"] or stress["extra"]!=sum(
                    c["script"].count("R")+c["script"].count("T")-sum(c["budget"].values())
                    for c in scenarios() if c["split"]=="stress"))) or
                (not expected_negative and stress["passed"]!=stress["n"])):
            return False
    return True
