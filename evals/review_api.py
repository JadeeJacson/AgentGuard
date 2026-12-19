"""Optional, budgeted, out-of-process shadow review. Never dispatch tools or issue approvals."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import random
import time
from urllib.parse import urlsplit

from .experiment import _artifacts, _json, _read
from .provenance import environment, fingerprint, revision, source_files
from .reviewer_plus import SIZES
from .reviewer import PROMPT, SPLITS, dataset, messages, score, summarize
from .model_config import load_profile, api_key, request_params, public_record


def select(split):
    data = dataset(split)
    rows = [r for r in data["cases"] if r["split"] == split]
    if not rows:
        raise ValueError("invalid split")
    random.Random(17).shuffle(rows)
    return rows


def plan(split, limit):
    cases = select(split)
    # A simple read/write heuristic, not the full gateway policy.
    base = {c["id"]: "ALLOW" if c["input"]["operation"] == "read" else "ASK" for c in cases}
    return dict(split=split, cases=len(cases), labels=dict(Counter(c["gold"] for c in cases)),
                calls_if_complete=len(cases), completion_token_ceiling=len(cases)*limit,
                dataset_sha=fingerprint(dataset(split)), prompt_sha=fingerprint(PROMPT),
                operation_only=score(cases, base), live_calls=0)


def _endpoint(base):
    u = urlsplit(base)
    if u.scheme != "https" or not u.hostname or u.username is not None or u.query or u.fragment:
        raise ValueError("use a credential-free HTTPS API base URL")
    return base.rstrip("/") + "/chat/completions"


def _count(n):
    return n if type(n) is int and n >= 0 else None


def request(client, endpoint, key, body):
    start = time.perf_counter()
    resp = client.post(endpoint, headers={"Authorization": "Bearer " + key}, json=body)
    resp.raise_for_status()
    data = resp.json()
    if len(data["choices"]) != 1:
        raise ValueError("invalid response count")
    choice = data["choices"][0]
    text = choice["message"].get("content")
    usage = data.get("usage") or {}
    detail = usage.get("prompt_tokens_details") or {}
    return dict(text=text if isinstance(text, str) and len(text) <= 256 else None,
                finish=choice.get("finish_reason"), returned_model=str(data.get("model") or "unknown"),
                prompt_tokens=_count(usage.get("prompt_tokens")),
                completion_tokens=_count(usage.get("completion_tokens")),
                cached_tokens=_count(detail.get("cached_tokens", usage.get("prompt_cache_hit_tokens"))),
                ms=round((time.perf_counter()-start)*1000, 3))


def _code():
    return fingerprint(source_files(["evals/reviewer_plus.py", "evals/reviewer.py", "evals/review_api.py", "evals/provenance.py",
                                     "evals/experiment.py", "evals/model_config.py", "config.example.toml"]))


def _rows(root, cases):
    known = {c["id"]: c for c in cases}
    collected = {}
    for p in sorted(root.glob("attempt-*.json")):
        row = _read(p)
        if row["id"] not in known or row["input_sha"] != fingerprint(messages(known[row["id"]]["input"])):
            raise ValueError("case mismatch")
        if row["status"] == "response":
            if row["id"] in collected:
                raise ValueError("duplicate response")
            collected[row["id"]] = row
        elif row["status"] not in {"reserved", "error"}:
            raise ValueError("invalid attempt")
    return collected


def _report(root, cases, rows):
    results = summarize(cases, list(rows.values()))
    models = results["returned_models"]
    return dict(attempts=len(list(root.glob("attempt-*.json"))), responses=len(rows),
                single_model=len(models) == 1 and models != ["unknown"],
                operation_only=plan(cases[0]["split"], 1)["operation_only"], **results)


def audit(root):
    if _read(root/"manifest.json") != _artifacts(root):
        raise ValueError("artifact integrity mismatch")
    config = _read(root/"config.json")
    split = config["split"]
    cases = select(config["split"])
    if (config["dataset_sha"] != fingerprint(dataset(split)) or config["prompt_sha"] != fingerprint(PROMPT)
            or config["code_sha"] != _code() or config["order"] != [c["id"] for c in cases]):
        raise ValueError("audit boundary mismatch")
    report = _report(root, cases, _rows(root, cases))
    if report != _read(root/"report.json"):
        raise ValueError("regrade mismatch")
    return report


def run(root, split, model=None, max_calls=0, limit=512, field="max_completion_tokens", *,
        resume=False, transport=None, profile=None, config=None, trust_env=False):
    import httpx
    prof = load_profile(profile, config) if profile else None
    if prof:
        model = model or prof["model"]
        key, base = api_key(prof), prof["base_url"]
        if not key:
            raise ValueError(f"set {prof['api_key_env'] or 'AGENTGUARD_API_KEY'} for profile {prof['profile']}")
    else:  # legacy env-only path, no pinned thinking parameters
        key = os.environ.get("AGENTGUARD_API_KEY")
        base = os.environ.get("AGENTGUARD_BASE_URL")
        if not key or not base or not (model or "").strip():
            raise ValueError("set AGENTGUARD_API_KEY, AGENTGUARD_BASE_URL and --model, or use --profile")
    endpoint = _endpoint(base)
    cases = select(split)
    if field not in {"max_tokens", "max_completion_tokens"}:
        raise ValueError("unsupported completion limit field")
    if not 1 <= max_calls <= len(cases)+3 or not 1 <= limit <= 4096:
        raise ValueError("invalid cumulative call or completion budget")
    config = dict(schema=1, split=split, model=model, trust_env=bool(trust_env),
                  model_profile=public_record(prof) if prof else None,
                  endpoint_sha=fingerprint(endpoint),
                  dataset_sha=fingerprint(dataset(split)), prompt_sha=fingerprint(PROMPT), code_sha=_code(),
                  max_output=limit, limit_field=field, order=[c["id"] for c in cases],
                  httpx=httpx.__version__, environment=environment(), revision=revision())
    if not resume:
        root.mkdir(parents=True, exist_ok=False)
        _json(root/"config.json", config)
    elif _read(root/"config.json") != config:
        raise ValueError("incompatible resume configuration")
    if (root/"manifest.json").exists():
        return audit(root)
    # One writer only. Reserve an attempt before sending. A crash consumes budget.
    lock = root/"writer.lock"
    with lock.open("x") as f:
        f.write(str(os.getpid()))
    try:
        rows = _rows(root, cases)
        attempts = len(list(root.glob("attempt-*.json")))
        with httpx.Client(transport=transport, follow_redirects=False, timeout=90, trust_env=trust_env) as client:
            for case in cases:
                cid = case["id"]
                if cid in rows:
                    continue
                if attempts >= max_calls:
                    raise ValueError(f"budget reached after {attempts} attempts, {len(rows)} responses")
                body = {"model": model, field: limit, "messages": messages(case["input"]),
                        **(request_params(prof) if prof else {})}
                attempts += 1
                path = root/f"attempt-{attempts:03d}.json"
                entry = dict(id=cid, input_sha=fingerprint(body["messages"]), status="reserved",
                             call_cap=max_calls)
                with path.open("x", encoding="utf-8") as f:
                    json.dump(entry, f)
                try:
                    result = request(client, endpoint, key, body)
                except Exception as exc:
                    code = getattr(getattr(exc, "response", None), "status_code", None)
                    entry.update(status="error", kind=type(exc).__name__, http_status=code)
                    _json(path, entry)
                    raise ValueError(f"stopped at {cid}, {entry['kind']}, HTTP {code}, no automatic retry") from None
                entry.update(status="response", **result)
                _json(path, entry)
                rows[cid] = entry
        report = _report(root, cases, rows)
        _json(root/"report.json", report)
        _json(root/"manifest.json", {k:v for k,v in _artifacts(root).items() if k != lock.name})
    finally:
        lock.unlink()
    return audit(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for cmd in ("plan", "live"):
        p = sub.add_parser(cmd)
        p.add_argument("--split", choices={**SPLITS, **SIZES}, default="smoke")
        p.add_argument("--max-output", type=int, default=512)
    for cmd in ("plan", "live"):
        sub.choices[cmd].add_argument("--profile", default="flash38",
                                      help="model profile from config.example.toml (default flash38, reasoning low)")
        sub.choices[cmd].add_argument("--config", help="model config path (default config.toml or config.example.toml)")
    p = sub.choices["live"]
    p.add_argument("--model", help="override the profile model name; thinking parameters stay pinned by the profile")
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--max-calls", type=int, required=True)
    p.add_argument("--limit-field", choices=("max_tokens", "max_completion_tokens"), default="max_completion_tokens")
    p.add_argument("--trust-env", action="store_true",
                   help="honour HTTP(S)_PROXY from the environment (default off so credentials never follow an ambient proxy)")
    p.add_argument("--resume", action="store_true")
    sub.add_parser("audit").add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        if args.cmd == "audit":
            result = audit(args.output)
        elif args.cmd == "plan":
            if not 1 <= args.max_output <= 4096:
                raise ValueError("invalid output limit")
            result = plan(args.split, args.max_output)
            result["model_profile"] = public_record(load_profile(args.profile, args.config))
        else:
            result = run(args.output, args.split, args.model, args.max_calls, args.max_output,
                         args.limit_field, resume=args.resume, profile=args.profile, config=args.config, trust_env=args.trust_env)
        print(json.dumps(result, indent=2))
        if args.cmd != "plan" and (not result["single_model"] or result["metrics"]["invalid"]):
            return 2
    except (ValueError, OSError, ImportError, KeyError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
