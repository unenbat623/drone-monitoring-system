"""Bounded API rate limiting for trusted socket addresses and failed logins."""

from collections import OrderedDict
from time import monotonic


class RateLimit:
    def __init__(self, requests_per_minute, *, max_clients=256, clock=monotonic):
        self.per_minute = requests_per_minute
        self.max_clients = max_clients
        self.clock = clock
        self.buckets = OrderedDict()

    def __call__(self, request, authenticated):
        if authenticated and not request.url.path.startswith("/api/v1/"):
            return True
        client = request.client.host if request.client else "unknown"
        key = (client, authenticated)
        now = self.clock()
        rate = self.per_minute if authenticated else 8
        capacity = min(rate, 32)
        prior = self.buckets.pop(key, None)
        if prior is None:
            tokens = capacity
            if len(self.buckets) >= self.max_clients:
                self.buckets.popitem(last=False)
        else:
            tokens = min(capacity, prior[0] + (now - prior[1]) * rate / 60)
        allowed = tokens >= 1
        self.buckets[key] = (tokens - 1 if allowed else tokens, now)
        return allowed
