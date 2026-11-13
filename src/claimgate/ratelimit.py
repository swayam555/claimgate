"""Sliding-window rate limiter (pure ASGI middleware).

Each client IP keeps a deque of request times per bucket. A request is allowed
if fewer than `limit` requests happened in the last `window` seconds, so there is
no burst at window boundaries the way fixed windows allow.
"""
from __future__ import annotations

import json
import math
import threading
import time
from collections import defaultdict, deque


class SlidingWindowLimiter:
    def __init__(self, app, rules: list[tuple[str, str, int, float]], clock=time.monotonic, trust_proxy: bool = False):
        """rules: (bucket, path prefix or '*', limit, window seconds); first matching prefix wins."""
        self.app = app
        self.rules = rules
        self.clock = clock
        self.trust_proxy = trust_proxy
        self.hits: dict[tuple[str, str], deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def _rule(self, method: str, path: str):
        for bucket, prefix, limit, window in self.rules:
            m, _, p = prefix.partition(" ") if " " in prefix else ("*", "", prefix)
            if (m == "*" or m == method) and (p == "*" or path.startswith(p)):
                return bucket, limit, window
        return None

    def check(self, ip: str, bucket: str, limit: int, window: float) -> tuple[bool, int, float]:
        now = self.clock()
        with self.lock:
            q = self.hits[(ip, bucket)]
            while q and q[0] <= now - window:
                q.popleft()
            if len(q) >= limit:
                return False, 0, q[0] + window - now
            q.append(now)
            return True, limit - len(q), 0.0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        rule = self._rule(scope["method"], scope["path"])
        if rule is None:
            return await self.app(scope, receive, send)
        bucket, limit, window = rule
        ip = (scope.get("client") or ("unknown", 0))[0]
        if self.trust_proxy:
            for k, v in scope.get("headers", []):
                if k == b"x-forwarded-for":
                    ip = v.decode().split(",")[0].strip()
        ok, remaining, retry = self.check(ip, bucket, limit, window)
        headers = [(b"x-ratelimit-limit", str(limit).encode()), (b"x-ratelimit-remaining", str(remaining).encode())]
        if not ok:
            body = json.dumps({"detail": f"Too many requests: limit is {limit} per {int(window)} s. Try again in {math.ceil(retry)} s."}).encode()
            await send({"type": "http.response.start", "status": 429, "headers": [
                (b"content-type", b"application/json"), (b"retry-after", str(math.ceil(retry)).encode()), *headers]})
            await send({"type": "http.response.body", "body": body})
            return

        async def send_with_headers(msg):
            if msg["type"] == "http.response.start":
                msg = {**msg, "headers": [*msg.get("headers", []), *headers]}
            await send(msg)
        await self.app(scope, receive, send_with_headers)
