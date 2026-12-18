import time


class Expiring:
    """A value with an absolute expiry time."""

    def __init__(self, value, ttl_s: float, clock=time.monotonic):
        self.value = value
        self.expires_at = clock() + ttl_s
        self._clock = clock

    def expired(self) -> bool:
        return self._clock() >= self.expires_at
