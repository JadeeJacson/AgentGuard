"""Shared model profiles, synced with token-efficiency-agent's config.example.toml.

One profile = base_url + model + api_key_env + pinned thinking parameters.
Resolution order mirrors TEA: environment override > config file > profile
default. The resolved (non-secret) values are recorded in each run's
config.json, so resume/audit bind the exact model configuration that ran.
API keys are read from the environment only and never recorded.
"""
import os
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11 fallback, same as TEA
    import tomli as tomllib

from .provenance import ROOT, fingerprint

EFFORTS = {"", "none", "minimal", "low", "medium", "high", "xhigh", "max"}


def config_path(path=None):
    """Explicit path wins; else config.toml if present, else the synced example."""
    if path:
        return Path(path)
    local = ROOT / "config.toml"
    return local if local.exists() else ROOT / "config.example.toml"


def load_profile(name=None, path=None):
    """Resolve one profile to the exact values a live run will use.

    Returns a dict without the API key; use api_key() to fetch the secret.
    Raises ValueError (never SystemExit) so runners keep their error contract.
    """
    file = config_path(path)
    try:
        cfg = tomllib.loads(file.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"cannot read model config {file}: {exc}") from None
    profiles = cfg.get("profiles", {})
    name = name or cfg.get("default_profile", "")
    if name not in profiles:
        available = ", ".join(profiles) or "(empty)"
        raise ValueError(f"model config has no profile '{name}'; available: {available}")
    p = profiles[name]

    def env_override(key):
        var = p.get(key, "")
        return os.environ.get(var, "") if var else ""

    base_url = (env_override("base_url_env") or p.get("base_url", "")).rstrip("/")
    model = env_override("model_env") or p.get("model", "")
    effort = str(env_override("reasoning_effort_env") or p.get("reasoning_effort", "")).strip()
    if effort not in EFFORTS:
        raise ValueError(f"profile '{name}' reasoning_effort invalid: {effort!r}")
    thinking = p.get("enable_thinking")
    if thinking is not None and not isinstance(thinking, bool):
        raise ValueError(f"profile '{name}' enable_thinking must be a TOML boolean")
    prices = p.get("prices")
    if prices is not None and (not isinstance(prices, dict)
                                or set(prices) != {"input", "cached", "output"}
                                or not all(isinstance(v, (int, float)) and v >= 0
                                           for v in prices.values())):
        raise ValueError(f"profile '{name}' prices need input/cached/output non-negative numbers")
    if not base_url or not model:
        raise ValueError(f"profile '{name}' needs base_url and model")
    resolved = dict(profile=name, base_url=base_url, model=model,
                    api_key_env=p.get("api_key_env", ""),
                    reasoning_effort=effort, enable_thinking=thinking,
                    prices=prices)
    # Binds the run record to this exact resolution, env overrides included.
    resolved["config_sha"] = fingerprint({k: v for k, v in resolved.items()})
    return resolved


def api_key(profile):
    """Secret lookup: the profile's env var first, AGENTGUARD_API_KEY as legacy fallback."""
    var = profile.get("api_key_env", "")
    key = os.environ.get(var, "") if var else ""
    return key or os.environ.get("AGENTGUARD_API_KEY", "")


def request_params(profile):
    """Thinking parameters to merge into the request body, TEA payload shape.

    Empty effort / unset thinking are omitted, exactly like TEA; a pinned
    profile (flash38/max38: low) therefore always sends both fields.
    """
    params = {}
    if profile.get("enable_thinking") is not None:
        params["enable_thinking"] = profile["enable_thinking"]
    if profile.get("reasoning_effort"):
        params["reasoning_effort"] = profile["reasoning_effort"]
    return params


def public_record(profile):
    """Non-secret profile fields recorded in a run's config.json."""
    return {k: profile.get(k) for k in
            ("profile", "model", "reasoning_effort", "enable_thinking",
             "prices", "config_sha")}
