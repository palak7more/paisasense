"""A small in-memory rate limiter: at most N requests per key in a time window.

It remembers the times of recent requests for each key (for example an IP
address). Old times fall out of the window. If there are already N in the
window, the request is refused.

It lives in memory, so it resets when the server restarts. That is fine for
one server; several servers would need a shared store such as Redis.
"""

import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, max_requests: int, per_seconds: int):
        self.max_requests = max_requests
        self.per_seconds = per_seconds
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        recent = self.hits[key]
        while recent and recent[0] <= now - self.per_seconds:
            recent.popleft()  # forget requests that are outside the window
        if len(recent) >= self.max_requests:
            return False
        recent.append(now)
        return True

    def reset(self) -> None:
        self.hits.clear()


sms_limiter = RateLimiter(max_requests=20, per_seconds=60)
join_limiter = RateLimiter(max_requests=10, per_seconds=60)  # family invite codes

# Log in: per email, so nobody can guess one account's password quickly,
# and per IP address, so one machine cannot try many accounts.
login_email_limiter = RateLimiter(max_requests=5, per_seconds=60)
login_ip_limiter = RateLimiter(max_requests=20, per_seconds=60)
assistant_limiter = RateLimiter(max_requests=20, per_seconds=60)  # questions to the assistant, per user
