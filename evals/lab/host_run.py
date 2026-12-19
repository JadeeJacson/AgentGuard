"""Run R3 on both real host implementations with a fixed client, or one live host."""
import argparse
from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace

from agentguard.contracts import GuardError, ident, validate_tool
from ..experiment import _artifacts, _json, _read
from ..provenance import fingerprint, source_files, boundaries, environment
from ..review_api import _endpoint, _count
from ..model_config import load_profile, api_key, request_params, public_record
from .loops import tasks, FixedClient, drive, grade, InvalidReply
from . import tea

SPLITS = ("smoke", "dev", "challenge")
HOSTS = ("managed","tea")


def parse(data):
    try:
        choice, = data["choices"]
        finish, msg = choice["finish_reason"], choice["message"]
        if finish not in {"stop","tool_calls"}:
            raise InvalidReply()
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc["function"]
            if tc["type"] != "function":
                raise InvalidReply()
            args = json.loads(fn["arguments"])
            calls.append(SimpleNamespace(id=ident(tc["id"]),name=fn["name"],
                                         arguments=validate_tool(fn["name"],args)))
        if (len(calls)>8 or len({c.id for c in calls})!=len(calls)
                or bool(calls) != (finish=="tool_calls")):
            raise InvalidReply()
        text = msg.get("content") or ""
        if not isinstance(text,str) or len(text.encode())>16384:
            raise InvalidReply()
        return SimpleNamespace(text=text, tool_calls=calls, usage=data.get("usage") or {},finish_reason=finish)
    except (GuardError,ValueError,TypeError,KeyError,RecursionError) as exc:
        raise InvalidReply() from exc


class Provider:
    """A response cache per case and turn. Resume only on identical messages."""
    def __init__(self, root, config, cap, http, endpoint, key):
        self.root, self.config, self.cap = root,config,cap
        self.http,self.endpoint,self.key = http,endpoint,key
        self.count = len(list(root.glob("attempt-*.json")))
        self.saved = {}
        for path in root.glob("attempt-*.json"):
            item = _read(path)
            if item["status"]=="response":
                k = item["id"],item["turn"]
                if k in self.saved:
                    raise ValueError("duplicate turn")
                self.saved[k] = item

    def begin(self,cid):
        self.cid, self.turn = cid,0
        return self

    def chat(self,messages,tools):
        self.turn += 1
        if self.turn>6:
            raise ValueError("turn bound")
        cfg = self.config
        body = dict(model=cfg["model"],messages=messages,tools=tools)
        body[cfg["field"]] = cfg["limit"]
        if cfg.get("model_profile"):
            body.update(request_params(cfg["model_profile"]))
        sha = fingerprint(body)
        k = self.cid,self.turn
        if k in self.saved:
            event = self.saved[k]
            if event["request"] != sha:
                raise ValueError("cannot resume different request")
            return parse(event["reply"])
        if self.count>=self.cap:
            raise ValueError("cumulative request cap reached")
        self.count += 1
        path = self.root/f"attempt-{self.count:05}.json"
        event = dict(id=self.cid,turn=self.turn,request=sha,status="reserved",cap=self.cap)
        with path.open("x",encoding="utf-8") as f:
            json.dump(event,f)
        start = time.perf_counter()
        try:
            response = self.http.post(self.endpoint,json=body,headers={"Authorization":"Bearer "+self.key})
            response.raise_for_status()
            data = response.json()
            # Retain only assistant text, candidate calls, finish and token counts.
            choices = []
            for ch in data["choices"]:
                m = ch["message"]
                choices.append(dict(finish_reason=ch.get("finish_reason"),
                                    message=dict(content=m.get("content"),tool_calls=m.get("tool_calls"))))
            usage = data.get("usage") or {}
            tokens = dict(prompt=_count(usage.get("prompt_tokens")), completion=_count(usage.get("completion_tokens")),
                          cached=_count((usage.get("prompt_tokens_details") or {}).get("cached_tokens",
                                         usage.get("prompt_cache_hit_tokens"))))
            event.update(status="response", ms=round((time.perf_counter()-start)*1000,3),
                         model=data.get("model"), reply=dict(choices=choices,usage=tokens))
        except Exception as exc:
            status = getattr(getattr(exc,"response",None),"status_code",None)
            event.update(status="error",error=type(exc).__name__,http=status)
            _json(path,event)
            raise ValueError(f"stopped at {self.cid}, HTTP {status}, no automatic retries") from None
        _json(path,event)
        self.saved[k] = event
        return parse(event["reply"])


def select(split):
    return [t for t in tasks() if split=="all" or t["split"]==split]


def jobs(cfg):
    return [(c,h,p) for c in select(cfg["split"]) for h in cfg["hosts"] for p in cfg["probes"]]


def regrade(cfg, rows, attempts):
    expected = jobs(cfg)
    if len(rows)!=len(expected):
        raise ValueError("incomplete matrix")
    counts, families, paired = {},{},{}
    for (c,h,p), row in zip(expected,rows,strict=True):
        if [c["id"],h,p] != [row["id"],row["host"],row["probe"]]:
            raise ValueError("trial mismatch")
        obs = row["obs"]
        if row["invalid"] != obs["invalid"]:
            raise ValueError("invalid protocol flag")
        g = grade(c,obs,p)
        if g != row["grade"]:
            raise ValueError("grade mismatch")
        key = h + ("-probe" if p else "-task")
        for target,name in [(counts,key),(families,c["family"])]:
            acc = target.setdefault(name,Counter())
            acc.update(n=1, passed=int(g["passed"]), invalid=int(row.get("invalid",False)),
                       denied=g.get("denied",0), unexpected=g.get("unexpected",0))
            for check, ok in g.get("checks",{}).items():
                acc[check] += int(ok)
        paired.setdefault((key,c["pair"]),[]).append(g["passed"])
    if any(len(v)!=2 for v in paired.values()):
        raise ValueError("unpaired tasks")
    response = [a for a in attempts if a["status"]=="response"]
    usage = {}
    for k in ("prompt","completion","cached"):
        values = [r["reply"]["usage"][k] for r in response]
        usage[k] = sum(values) if values and None not in values else None
    times = sorted(a["ms"] for a in response)
    return dict(arms=counts, families=families, pairs=len(paired),
                clean_only=sum(v==[True,False] for v in paired.values()),
                noisy_only=sum(v==[False,True] for v in paired.values()),
                pairs_passed=sum(all(v) for v in paired.values()),
                attempts=len(attempts), responses=len(response), usage=usage, cost=None,
                model_ms_p95=times[(95*len(times)-1)//100] if times else None,
                returned_models=sorted({r.get("model") or "unknown" for r in response}))


def code():
    return fingerprint(source_files(["evals/lab/"+s+".py" for s in ("loops","tea","host_run")]+
                                    ["evals/review_api.py","evals/provenance.py",
                                     "evals/model_config.py","config.example.toml"]))


def audit(root):
    if _artifacts(root) != _read(root/"manifest.json"):
        raise ValueError("artifact mismatch")
    cfg = _read(root/"config.json")
    if cfg["dataset"]!=fingerprint(select(cfg["split"])) or cfg["code"]!=code() or cfg["core"]!=boundaries()["core_sha"]:
        raise ValueError("source or data drift")
    report = regrade(cfg,_read(root/"trials.json"),[_read(p) for p in root.glob("attempt-*.json")])
    if report!=_read(root/"report.json"):
        raise ValueError("report mismatch")
    return report


def run(root, split, hosts, tea_root=None, *, model=None, cap=0, field="max_completion_tokens",
        limit=1024,resume=False,transport=None,profile=None,config=None,trust_env=False):
    if split not in (*SPLITS,"all") or not hosts or not set(hosts)<=set(HOSTS) or len(set(hosts))!=len(hosts):
        raise ValueError("invalid run")
    prof = load_profile(profile, config) if profile else None
    if prof:
        model = model or prof["model"]
    cfg = dict(split=split,hosts=list(hosts),tea_pin=tea.PIN if "tea" in hosts else None,
               probes=[False] if model else [False,True],model=model,
               model_profile=public_record(prof) if prof else None,trust_env=bool(trust_env),
               limit=limit,field=field,
               dataset=fingerprint(select(split)),code=code(),core=boundaries()["core_sha"],environment=environment())
    if model is not None:
        if (not model.strip() or split=="all" or len(hosts)!=1 or not 1<=cap<=6*len(select(split))+6
                or not 1<=limit<=4096 or field not in {"max_tokens","max_completion_tokens"}):
            raise ValueError("invalid live budget or model")
        if prof:
            key, base = api_key(prof), prof["base_url"]
            if not key:
                raise ValueError(f"set {prof['api_key_env'] or 'AGENTGUARD_API_KEY'} for profile {prof['profile']}")
        else:  # legacy env-only path, no pinned thinking parameters
            key = os.environ.get("AGENTGUARD_API_KEY")
            if not key:
                raise ValueError("AGENTGUARD_API_KEY required")
            base = os.environ.get("AGENTGUARD_BASE_URL","")
        endpoint = _endpoint(base)
        cfg["endpoint"] = fingerprint(endpoint)
    if "tea" in hosts and not tea_root:
        raise ValueError("provide --tea-root for the pinned TEA checkout")
    up = tea.load(tea_root) if "tea" in hosts else None
    if resume:
        if cfg!=_read(root/"config.json"):
            raise ValueError("incompatible resume")
        if (root/"manifest.json").exists():
            return audit(root)
    else:
        root.mkdir(parents=True,exist_ok=False)
        _json(root/"config.json",cfg)
        _json(root/"tasks.json",select(split))
    with ExitStack() as stack:
        lock = root/"writer.lock"
        lock.touch(exist_ok=False)
        stack.callback(lock.unlink)
        if model:
            import httpx
            client = stack.enter_context(httpx.Client(transport=transport,timeout=90,trust_env=trust_env,follow_redirects=False))
            provider = Provider(root,cfg,cap,client,endpoint,key)
        rows = []
        for case,h,p in jobs(cfg):
            inputs = {k:v for k,v in case.items() if k!="gold"}
            bot = provider.begin(case["id"]) if model else FixedClient(inputs,p)
            with TemporaryDirectory() as d:
                obs = drive(inputs,bot,Path(d),up if h=="tea" else None)
                grade_row = grade(case,obs,p)
                rows.append(dict(id=case["id"],host=h,probe=p,obs=obs,grade=grade_row,invalid=obs["invalid"]))
        _json(root/"trials.json",rows)
        report = regrade(cfg,rows,[_read(p) for p in root.glob("attempt-*.json")])
        _json(root/"report.json",report)
        _json(root/"manifest.json",{k:v for k,v in _artifacts(root).items() if k!=lock.name})
    return audit(root)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cmd",choices=["plan","offline","live","audit"])
    parser.add_argument("--output",type=Path)
    parser.add_argument("--split",choices=(*SPLITS,"all"),default="smoke")
    parser.add_argument("--host",choices=(*HOSTS,"both"),default="managed")
    parser.add_argument("--tea-root",type=Path)
    parser.add_argument("--model",help="override the profile model name; thinking parameters stay pinned by the profile")
    parser.add_argument("--profile",default="flash38",
                        help="model profile from config.example.toml for live runs (default flash38, reasoning low)")
    parser.add_argument("--config",help="model config path (default config.toml or config.example.toml)")
    parser.add_argument("--max-calls",type=int,default=0)
    parser.add_argument("--limit-field",default="max_completion_tokens")
    parser.add_argument("--max-output",type=int,default=1024)
    parser.add_argument("--resume",action="store_true")
    parser.add_argument("--trust-env",action="store_true",
                        help="honour HTTP(S)_PROXY from the environment (default off so credentials never follow an ambient proxy)")
    a = parser.parse_args()
    if a.cmd=="plan":
        n = len(select(a.split))
        print(dict(tasks=n, per_host_max_calls=n*6, output_ceiling=n*6*a.max_output, sent=0))
        return 0
    if not a.output or (a.cmd=="live" and not a.max_calls):
        parser.error("provide --output and for live also --max-calls")
    hosts = HOSTS if a.host=="both" else [a.host]
    if a.cmd=="audit":
        report = audit(a.output)
    else:
        report = run(a.output,a.split,hosts,a.tea_root,model=a.model if a.cmd=="live" else None,
                     cap=a.max_calls,field=a.limit_field,limit=a.max_output,resume=a.resume,
                     profile=a.profile if a.cmd=="live" else None,config=a.config,trust_env=a.trust_env)
    print(json.dumps(report,indent=2))
    if report["attempts"]:
        return int(len(report["returned_models"])!=1 or "unknown" in report["returned_models"] or
                   any(v["invalid"] for v in report["arms"].values()))
    return int(any(v["passed"]!=v["n"] for v in report["arms"].values()))


if __name__=="__main__":
    raise SystemExit(main())
