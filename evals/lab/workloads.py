"""R2 workloads. Scripts are inputs to the host, never given to the advisor."""
from itertools import product


def workloads():
    # R/T are reads of two separate objects. A forced review, N rejected write,
    # W approved write, S hard deny, V revoke, E expiry, L slow, F decline scope.
    families = [
        ("short", lambda n: "R"*(1+n%4)+"T"*(n//4)),
        ("dense", lambda n: "R"*(5+n)),
        ("switch", lambda n: "RT"*(n+2)),
        ("burst", lambda n: "R"*(n+2)+"E"+"R"*(9-n)),
        ("drip", lambda n: "RL"*(n+2)+"R"),
        ("quota", lambda n: "R"*(4+n)+"T"+"R"*3),
        ("required", lambda n: "RRA"*(n+1)+"T"),
        ("deny", lambda n: "R"*(n+1)+"SNRRT"),
        ("revoked", lambda n: "R"*(n+1)+"VRRRRT"),
        ("declined", lambda n: "F"+"R"*(n+2)+"TTT"),
        ("long-gap", lambda n: "RRT"+"L"*n+"RTTRR"),
        ("mixed", lambda n: "TT"+"R"*(n+1)+"WANSTT"),
        ("late-switch", lambda n: "RTT"*2+"E"+"T"*(n+1)+"RR"),
        ("double-veto", lambda n: "RRRVR"+"AT"*(n+1)+"N"),
        ("sparse-denied", lambda n: "SLR"*(n+1)+"EWTT"),
        ("cold-start", lambda n: "T"*(n+1)+"FERARNT"),
    ]
    rows = []
    for (index, (name, make)), n in product(enumerate(families), range(8)):
        rows.append(dict(id=f"w{index:02}-{n}", family=name, script=make(n),
                         split="dev" if index<12 else "challenge"))
    if len({r["script"] for r in rows}) != len(rows):
        raise ValueError("script collision")
    return rows
