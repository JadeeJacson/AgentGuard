"""Pin the v0.3 tree independently of the immutable research manifests."""
import json

from .provenance import ROOT, boundaries, fingerprint


def release_lock():
    path = ROOT / "evals/suites/release-v0.3.0.json"
    return json.loads(path.read_text(encoding="utf-8"))


def check_historical_core(producer):
    """Only package and OpenAPI version metadata changed in agentguard/."""
    lock = release_lock()
    old = json.loads((ROOT / "evals/suites/foundation-v0.1.2.json").read_text(encoding="utf-8"))
    if producer != old["core_sha"] or fingerprint(old["core_files"]) != producer:
        raise ValueError("historical core drift")
    expected = old["core_files"] | lock["version_files"]
    actual = boundaries()
    if actual["core_files"] != expected or actual["core_sha"] != lock["core_sha"]:
        raise ValueError("release core drift")


def check_historical_next(producer, current):
    lock = release_lock()
    if fingerprint(producer) != lock["next_producer"]:
        raise ValueError("historical lock drift")
    check_historical_core(producer["core"])
    # Only the two verification scripts and core metadata have new pins.
    expected = producer | {
        "core": lock["core_sha"],
        "scripts": producer["scripts"] | lock["verification_scripts"],
    }
    if current != expected:
        raise ValueError("release source or suite drift")
