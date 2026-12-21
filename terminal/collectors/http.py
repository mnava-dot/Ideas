"""HTTP con límite de velocidad y reintentos."""
from __future__ import annotations

import threading
import time

import requests


class RateLimiter:
    def __init__(self, per_second: float):
        self.min_interval = 1.0 / per_second
        self._last = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delay = self._last + self.min_interval - now
            if delay > 0:
                time.sleep(delay)
            self._last = time.monotonic()


def get(session: requests.Session, url: str, *, limiter: RateLimiter | None = None,
        params: dict | None = None, headers: dict | None = None, retries: int = 4,
        timeout: float = 30) -> requests.Response:
    for attempt in range(retries + 1):
        if limiter:
            limiter.wait()
        try:
            resp = session.get(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException:
            if attempt == retries:
                raise
            time.sleep(2 ** attempt)
            continue
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(float(resp.headers.get("Retry-After", 2 ** attempt)))
            continue
        return resp
    raise RuntimeError("unreachable")
