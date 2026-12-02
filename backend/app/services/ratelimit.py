"""Per-user sliding-window rate limiter (in-process).

Protects the expensive endpoints (LLM spend, CPU-heavy extraction) from a single noisy or abusive account.
In-memory means each replica counts separately; with several replicas move the counters to Redis/Postgres.
"""
import threading
import time
from collections import defaultdict, deque
from typing import Callable


class RateLimiter:
    def __init__(self, limits: dict[str, int], window_s: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.limits, self.window, self.clock = limits, window_s, clock
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, user: str, bucket: str) -> float | None:
        """Return None if allowed, else seconds until the caller may retry."""
        limit = self.limits.get(bucket, 0)
        if limit <= 0:  # 0 disables the limit
            return None
        now = self.clock()
        with self._lock:
            q = self._hits[(user, bucket)]
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= limit:
                return max(self.window - (now - q[0]), 0.1)
            q.append(now)
            if len(self._hits) > 10_000:  # bound memory: drop idle keys
                for k in [k for k, v in self._hits.items() if not v or now - v[-1] >= self.window]:
                    del self._hits[k]
            return None
