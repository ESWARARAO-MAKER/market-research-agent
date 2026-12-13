"""Holds an API key typed into the dashboard.

The key lives only in this object's memory: it is lost when the server stops, is never written
to the database or a log, and can never be read back through the web interface. The page is
only ever told which source is active and the last four characters.
"""

from __future__ import annotations

import os
import threading

PREFIX = "sk-ant-"


class InvalidKey(ValueError):
    pass


class KeyStore:
    def __init__(self) -> None:
        self._typed: str | None = None
        self._lock = threading.Lock()

    def set(self, key: str) -> None:
        key = key.strip()
        if not key.startswith(PREFIX) or len(key) < 30 or any(c.isspace() for c in key):
            raise InvalidKey(
                "That does not look like an Anthropic API key (it starts with sk-ant-)."
            )
        with self._lock:
            self._typed = key

    def clear(self) -> None:
        with self._lock:
            self._typed = None

    def key_for_client(self) -> str | None:
        """The typed key, or None to let the SDK use the environment or an `ant auth login`."""
        with self._lock:
            return self._typed

    def status(self) -> dict[str, str | None]:
        """Which credential will be used, described without revealing it."""
        with self._lock:
            typed = self._typed
        if typed:
            return {"source": "typed", "hint": typed[-4:]}
        env = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        if env:
            return {"source": "environment", "hint": env[-4:]}
        return {"source": "default", "hint": None}  # `ant auth login` sign-in, or nothing
