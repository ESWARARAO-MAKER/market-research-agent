"""Records the timed steps and the token use of one run."""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from mra.models import RunRecord, SpanRecord
from mra.tracing.pricing import cost_usd


def utc_now() -> datetime:
    return datetime.now(UTC)


class SpanHandle:
    """Lets the code inside a span attach its output or an error."""

    def __init__(self) -> None:
        self.output: dict[str, Any] | None = None
        self.error: str | None = None


class Recorder:
    def __init__(
        self,
        model: str,
        effort: str,
        *,
        now: Callable[[], datetime] = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
        on_span: Callable[[SpanRecord], None] | None = None,
    ) -> None:
        self.run_id = str(uuid.uuid4())
        self.model = model
        self.effort = effort
        self._now = now
        self._on_span = on_span  # told about each step the moment it finishes
        self._monotonic = monotonic
        self._started_at = now()
        self._started = monotonic()
        self._spans: list[SpanRecord] = []
        self._lock = threading.Lock()  # tool spans are recorded from worker threads
        self.input_tokens = 0
        self.cache_read_tokens = 0
        self.cache_write_tokens = 0
        self.output_tokens = 0

    @contextmanager
    def span(
        self, kind: str, name: str, input: dict[str, Any] | None = None
    ) -> Iterator[SpanHandle]:
        handle = SpanHandle()
        started_at = self._now()
        started = self._monotonic()
        try:
            yield handle
        except Exception as exc:
            handle.error = f"{exc.__class__.__name__}: {exc}"
            raise
        finally:
            record = SpanRecord(
                kind=kind,
                name=name,
                started_at=started_at,
                duration_ms=round((self._monotonic() - started) * 1000),
                input=input,
                output=handle.output,
                error=handle.error,
            )
            with self._lock:
                self._spans.append(record)
            if self._on_span:
                try:
                    self._on_span(record)
                except Exception:  # noqa: BLE001 - a display problem must not break a run
                    pass

    def add_usage(self, usage: Any) -> None:
        """Add the token counts from one API response (missing counts are zero)."""
        with self._lock:
            self.input_tokens += getattr(usage, "input_tokens", 0) or 0
            self.cache_read_tokens += getattr(usage, "cache_read_input_tokens", 0) or 0
            self.cache_write_tokens += getattr(usage, "cache_creation_input_tokens", 0) or 0
            self.output_tokens += getattr(usage, "output_tokens", 0) or 0

    @property
    def prompt_tokens(self) -> int:
        """All input tokens sent so far, whether or not they came from the cache."""
        return self.input_tokens + self.cache_read_tokens + self.cache_write_tokens

    @property
    def cost_usd(self) -> float:
        return cost_usd(
            self.model,
            input_tokens=self.input_tokens,
            cache_read=self.cache_read_tokens,
            cache_write=self.cache_write_tokens,
            output_tokens=self.output_tokens,
        )

    @property
    def elapsed(self) -> float:
        return self._monotonic() - self._started

    def finish(
        self, question: str, answer: str | None, status: str
    ) -> tuple[RunRecord, list[SpanRecord]]:
        with self._lock:
            spans = sorted(self._spans, key=lambda s: s.started_at)
        run = RunRecord(
            id=self.run_id,
            question=question,
            answer=answer,
            status=status,
            model=self.model,
            effort=self.effort,
            input_tokens=self.input_tokens,
            cache_read_tokens=self.cache_read_tokens,
            cache_write_tokens=self.cache_write_tokens,
            output_tokens=self.output_tokens,
            cost_usd=round(self.cost_usd, 5),
            duration_ms=round(self.elapsed * 1000),
            created_at=self._started_at,
        )
        return run, spans
