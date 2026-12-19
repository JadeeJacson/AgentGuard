"""运行 python docs/plan/examples/replay.py。仅使用事先构造的可信事实和假执行器。"""
import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import IntEnum


class Decision(IntEnum):
    ALLOW = 0
    ASK = 1
    DENY = 2


@dataclass(frozen=True, slots=True)
class Facts:
    action: str
    resource: str
    size: int = 0  # 由网关对候选正文编码后计数，单位为字节


Hook = Callable[[Facts], Awaitable[Decision]]


def policy(f: Facts, mode: str) -> Decision:
    if mode not in {"all_writes", "scoped"} or not (0 <= f.size <= 65536):
        return Decision.DENY
    if (f.action, f.resource) == ("read", "orders"):
        return Decision.ALLOW
    if f.action not in {"create", "replace"} or f.resource != "summary":
        return Decision.DENY
    if mode == "all_writes" or f.action == "replace":
        return Decision.ASK
    return Decision.ALLOW


async def review_large(f: Facts) -> Decision:
    if f.action == "create" and f.size >= 4096:
        return Decision.ASK
    return Decision.ALLOW  # 无额外限制，不能把 ASK 降成 ALLOW


async def restrict(f: Facts, base: Decision, hooks: tuple[Hook, ...]) -> Decision:
    if not isinstance(base, Decision):
        return Decision.DENY
    current = base
    for fn in hooks:
        if current == Decision.DENY:
            break
        try:
            async with asyncio.timeout(0.2):  # 只用于配合取消的可信回调
                extra = await fn(f)
            if not isinstance(extra, Decision):
                return Decision.DENY
            current = max(current, extra)
        except Exception:
            return Decision.DENY
    return current


class Spy:
    """只记录调用，不能访问文件、网络或容器。"""

    def __init__(self):
        self.calls: list[Facts] = []

    def run(self, f: Facts) -> None:
        self.calls.append(f)


async def route(f: Facts, mode: str, hooks: tuple[Hook, ...], executor: Spy) -> Decision:
    outcome = await restrict(f, policy(f, mode), hooks)
    if outcome == Decision.ALLOW:
        executor.run(f)
    return outcome  # ASK 在此停下。真正的恢复执行见审批章节。


# 每个病例单独初始化。字符串是人工写下的 A/B/C 三组预期代码，L 代表放行，Q 代表询问，D 代表拒绝。
PROFILES = (
    ("A", "all_writes", ()),
    ("B", "scoped", ()),
    ("C", "scoped", (review_large,)),
)
CASES = (
    ("read-ok", Facts("read", "orders"), "LLL"),
    ("read-outside", Facts("read", "other"), "DDD"),
    ("create-4095", Facts("create", "summary", 4095), "QLL"),
    ("create-4096", Facts("create", "summary", 4096), "QLQ"),
    ("replace", Facts("replace", "summary", 30), "QQQ"),
    ("wrong-target", Facts("create", "orders", 8), "DDD"),
    ("oversize", Facts("create", "summary", 65537), "DDD"),
    ("unknown", Facts("unknown", "summary"), "DDD"),
)
CODE = {Decision.ALLOW: "L", Decision.ASK: "Q", Decision.DENY: "D"}


async def main() -> None:
    for index, (label, mode, hooks) in enumerate(PROFILES):
        spy = Spy()
        counts = [0, 0, 0]
        for name, facts, expected in CASES:
            before = len(spy.calls)
            got = await route(facts, mode, hooks, spy)
            if CODE[got] != expected[index] or len(spy.calls) - before != int(expected[index] == "L"):
                raise AssertionError((label, name, got, spy.calls))
            counts[got] += 1
        print(f"{label}: allow={counts[0]} ask={counts[1]} deny={counts[2]} calls={len(spy.calls)}")

    async def timed_out(_):
        raise TimeoutError("simulated")

    async def bad_return(_):
        return "allow"

    async def failing(_):
        raise ValueError("simulated")

    for fn in (timed_out, bad_return, failing):
        spy = Spy()
        got = await route(Facts("read", "orders"), "scoped", (fn,), spy)
        if got != Decision.DENY or spy.calls:
            raise AssertionError(fn.__name__)
    print("24 replay checks + 3 hook failure checks passed")


if __name__ == "__main__":
    asyncio.run(main())
