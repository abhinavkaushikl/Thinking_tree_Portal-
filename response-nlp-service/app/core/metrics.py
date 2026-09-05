"""In-process metrics, exposed in Prometheus text format.

Hand-rolled rather than pulling in prometheus_client, for one reason worth
stating: that library's multiprocess mode needs a shared directory and careful
gunicorn wiring, and getting it subtly wrong yields metrics that look fine and
are wrong. A few dozen lines with explicit semantics is easier to trust at this
size. Swap it out when a scrape target needs features this does not have.

Counters and histograms are per-process. With several replicas, Prometheus sums
them at query time, which is the intended model.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field

# Seconds. Chosen around the shape of an LLM call: sub-second is cache-or-mock,
# 1-10s is normal, >30s is pathological and must be visible as its own bucket.
DEFAULT_BUCKETS: tuple[float, ...] = (
    0.005, 0.025, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0,
)

_LabelKey = tuple[tuple[str, str], ...]


def _labels(labels: dict[str, str] | None) -> _LabelKey:
    return tuple(sorted((labels or {}).items()))


def _render_labels(key: _LabelKey, extra: dict[str, str] | None = None) -> str:
    items = dict(key)
    if extra:
        items.update(extra)
    if not items:
        return ""
    inner = ",".join(
        f'{k}="{str(v).replace(chr(92), chr(92) * 2)}"' for k, v in sorted(items.items())
    )
    return "{" + inner + "}"


@dataclass
class Counter:
    name: str
    help: str
    values: dict[_LabelKey, float] = field(default_factory=lambda: defaultdict(float))

    def inc(self, amount: float = 1.0, **labels: str) -> None:
        self.values[_labels(labels)] += amount

    def render(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} counter"]
        # Always emit the unlabelled series, so a metric that has never fired
        # is still scrapeable as 0 rather than absent — absent breaks alerting
        # expressions in ways that 0 does not.
        if not self.values:
            out.append(f"{self.name} 0")
        for key, value in sorted(self.values.items()):
            out.append(f"{self.name}{_render_labels(key)} {value}")
        return out


@dataclass
class Histogram:
    name: str
    help: str
    buckets: tuple[float, ...] = DEFAULT_BUCKETS
    counts: dict[_LabelKey, list[int]] = field(default_factory=dict)
    sums: dict[_LabelKey, float] = field(default_factory=lambda: defaultdict(float))
    totals: dict[_LabelKey, int] = field(default_factory=lambda: defaultdict(int))

    def observe(self, value: float, **labels: str) -> None:
        key = _labels(labels)
        if key not in self.counts:
            self.counts[key] = [0] * len(self.buckets)
        for i, bound in enumerate(self.buckets):
            if value <= bound:
                self.counts[key][i] += 1
        self.sums[key] += value
        self.totals[key] += 1

    def render(self) -> list[str]:
        out = [f"# HELP {self.name} {self.help}", f"# TYPE {self.name} histogram"]
        for key in sorted(self.counts):
            cumulative = self.counts[key]
            for bound, count in zip(self.buckets, cumulative, strict=True):
                out.append(
                    f"{self.name}_bucket"
                    f"{_render_labels(key, {'le': str(bound)})} {count}"
                )
            out.append(
                f"{self.name}_bucket{_render_labels(key, {'le': '+Inf'})} "
                f"{self.totals[key]}"
            )
            out.append(f"{self.name}_sum{_render_labels(key)} {self.sums[key]}")
            out.append(f"{self.name}_count{_render_labels(key)} {self.totals[key]}")
        return out


class Registry:
    """Thread-safe holder. A lock, not atomics, because a histogram
    observation touches several fields and must not be seen half-updated."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counters: dict[str, Counter] = {}
        self._histograms: dict[str, Histogram] = {}

    def counter(self, name: str, help: str = "") -> Counter:
        with self._lock:
            if name not in self._counters:
                self._counters[name] = Counter(name, help)
            return self._counters[name]

    def histogram(self, name: str, help: str = "", buckets=DEFAULT_BUCKETS) -> Histogram:
        with self._lock:
            if name not in self._histograms:
                self._histograms[name] = Histogram(name, help, buckets)
            return self._histograms[name]

    def render(self) -> str:
        with self._lock:
            lines: list[str] = []
            for metric in list(self._counters.values()) + list(self._histograms.values()):
                lines.extend(metric.render())
            return "\n".join(lines) + "\n"

    def reset(self) -> None:
        """Tests only. Never call this from a running service."""
        with self._lock:
            self._counters.clear()
            self._histograms.clear()


registry = Registry()

# --- the metrics this service exposes ------------------------------------

nlp_processing_total = registry.counter(
    "nlp_processing_total", "Concept-processing attempts started."
)
nlp_processing_success = registry.counter(
    "nlp_processing_success", "Generations processed successfully."
)
nlp_processing_failed = registry.counter(
    "nlp_processing_failed", "Generations whose processing failed."
)
nlp_candidate_count = registry.histogram(
    "nlp_candidate_count",
    "NLP candidates extracted per generation.",
    buckets=(0, 1, 2, 5, 10, 20, 50, 100, 250),
)
nlp_concept_count = registry.histogram(
    "nlp_concept_count",
    "Concepts persisted per generation.",
    buckets=(0, 1, 2, 5, 10, 20, 50, 100),
)
nlp_processing_latency = registry.histogram(
    "nlp_processing_latency_seconds", "End-to-end processing latency."
)

llm_validation_total = registry.counter(
    "llm_validation_total", "LLM validation calls attempted."
)
llm_validation_failed = registry.counter(
    "llm_validation_failed", "LLM validation calls that failed."
)
llm_validation_latency = registry.histogram(
    "llm_validation_latency_seconds", "LLM validation call latency."
)

cache_hits = registry.counter("nlp_cache_hits_total", "Redis cache hits.")
cache_misses = registry.counter("nlp_cache_misses_total", "Redis cache misses.")
cache_errors = registry.counter(
    "nlp_cache_errors_total", "Redis operations that failed (degraded, not fatal)."
)

events_delivered = registry.counter(
    "nlp_events_delivered_total", "Outbox events delivered."
)
events_failed = registry.counter(
    "nlp_events_failed_total", "Outbox event deliveries that failed."
)
recovery_reclaimed = registry.counter(
    "nlp_recovery_reclaimed_total", "Records reclaimed from an expired lease."
)


@contextmanager
def observe_latency(histogram: Histogram, **labels: str):
    """Times the block, recording even when it raises.

    A metric that only records successes hides exactly the latency you care
    about during an incident.
    """
    started = time.perf_counter()
    try:
        yield
    finally:
        histogram.observe(time.perf_counter() - started, **labels)
