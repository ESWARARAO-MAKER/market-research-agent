"""One polite HTTP client shared by every outside data source.

It identifies itself honestly, waits between requests to the same host, and retries
a small number of times when a server is busy. It does not pretend to be a browser:
if a site refuses this client, that source is treated as unavailable.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx


class SourceError(Exception):
    """A data source could not be read."""


class NotFound(SourceError):
    """The source answered, but has no such resource (HTTP 404)."""


class Fetcher:
    def __init__(
        self,
        user_agent: str,
        *,
        timeout: float = 20.0,
        min_interval: float = 1.0,
        host_intervals: dict[str, float] | None = None,
        attempts: int = 3,
        client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client or httpx.Client(
            headers={"User-Agent": user_agent}, timeout=timeout, follow_redirects=True
        )
        self._min_interval = min_interval
        # Some hosts ask for a longer gap between requests than the default.
        self._host_intervals = host_intervals or {}
        self._attempts = attempts
        self._sleep = sleep
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self._lock = threading.Lock()  # tools may run in parallel threads

    def get_text(self, url: str, params: dict[str, str] | None = None, **limits: float) -> str:
        """Download a page. `timeout` and `attempts` override the defaults for this request."""
        return self._get(url, params, **limits).text

    def get_bytes(self, url: str, **limits: float) -> bytes:
        """Download a file such as a PDF."""
        return self._get(url, None, **limits).content

    def _get(
        self,
        url: str,
        params: dict[str, str] | None,
        timeout: float | None = None,
        attempts: int | None = None,
    ) -> httpx.Response:
        host = urlsplit(url).netloc
        attempts = attempts or self._attempts
        last_error = "no attempt made"
        for attempt in range(attempts):
            if attempt:
                self._sleep(2.0**attempt)  # 2s, then 4s
            self._wait_for_turn(host)
            try:
                response = self._client.get(
                    url,
                    params=params,
                    timeout=timeout if timeout is not None else httpx.USE_CLIENT_DEFAULT,
                )
            except httpx.TransportError as exc:
                last_error = f"network error: {exc.__class__.__name__}"
                continue
            if response.status_code == 404:
                raise NotFound(f"{host} has no such resource")
            if response.status_code == 429 or response.status_code >= 500:
                last_error = f"HTTP {response.status_code}"
                continue
            if response.status_code >= 400:
                raise SourceError(f"{host} refused the request (HTTP {response.status_code})")
            return response
        raise SourceError(f"{host} did not respond after {attempts} attempt(s) ({last_error})")

    def _wait_for_turn(self, host: str) -> None:
        with self._lock:
            last = self._last_request.get(host)
            if last is not None:
                interval = self._host_intervals.get(host, self._min_interval)
                remaining = interval - (self._clock() - last)
                if remaining > 0:
                    self._sleep(remaining)
            self._last_request[host] = self._clock()
