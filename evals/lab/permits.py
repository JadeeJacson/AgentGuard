"""R2 online proposal policies. The host and reviewer own all authority."""
from collections import defaultdict, deque
from dataclasses import dataclass, field

MODES = ("manual", "eager", "threshold", "density")


@dataclass
class Advisor:
    mode: str
    history: dict = field(default_factory=lambda: defaultdict(lambda: deque(maxlen=4)))
    suppressed: set = field(default_factory=set)

    def __post_init__(self):
        if self.mode not in MODES:
            raise ValueError("unknown strategy")

    def observe(self, resource, now):
        self.history[resource].append(now)

    def invalidate(self, resource):
        # A declined or revoked delegation is never re-solicited this episode.
        self.suppressed.add(resource)

    def propose(self, resource, now, active):
        if self.mode == "manual" or active or resource in self.suppressed:
            return 0
        h = self.history[resource]
        if self.mode == "eager":
            return 4
        if self.mode == "threshold":
            return 4 if len(h) >= 2 else 0
        # Two previous reads and a current request within 12 virtual seconds.
        # Short bursts start small. Four prior reads support the larger cap.
        recent = sum(0 <= now - t <= 12 for t in h)
        return 4 if recent >= 4 else 2 if recent >= 2 else 0
