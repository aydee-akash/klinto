"""A small in-memory rate limit for Ask Klinto, so nobody can run through the model quota.

Two sliding one-minute windows: one per visitor (ASK_PER_MINUTE, default 10) and one for
everyone together (ASK_TOTAL_PER_MINUTE, default 60). The visitor is the first address in
X-Forwarded-For when a proxy sent one (Next's dev proxy, Railway), else the socket address.
That header can be faked, which is why the shared limit exists: it caps spend whoever asks.
In memory, so it is per API process and resets on restart; enough for one Railway instance.
"""

from __future__ import annotations

import os
import threading
import time
from collections import deque

WINDOW_S = 60.0


def _limit(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, default)))
    except ValueError:
        return default


class RateLimiter:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}
        self._all: deque[float] = deque()

    def check(self, visitor: str) -> float | None:
        """Count one question. Returns None when allowed, else seconds until the next is."""
        per, total = _limit("ASK_PER_MINUTE", 10), _limit("ASK_TOTAL_PER_MINUTE", 60)
        now = self._clock()
        with self._lock:
            mine = self._hits.setdefault(visitor, deque())
            for q in (mine, self._all):
                while q and now - q[0] >= WINDOW_S:
                    q.popleft()
            for q, cap in ((mine, per), (self._all, total)):
                if len(q) >= cap:
                    return max(1.0, WINDOW_S - (now - q[0]))
            mine.append(now)
            self._all.append(now)
            if len(self._hits) > 10_000:  # forget visitors with nothing left in the window
                self._hits = {k: v for k, v in self._hits.items() if v}
            return None

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
            self._all.clear()


def visitor(forwarded_for: str | None, client_host: str | None) -> str:
    first = (forwarded_for or "").split(",")[0].strip()
    return first or client_host or "unknown"


ask_limiter = RateLimiter()
