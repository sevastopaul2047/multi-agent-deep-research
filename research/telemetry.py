"""Reduce safe engine events in memory; forward to any sink without storing payloads."""

from collections import Counter
from collections.abc import Callable


class SessionEvents:
    def __init__(self, sink: Callable[[dict], None]):
        self.sink = sink
        self.stage_ms = Counter()
        self.outcomes = {}
        self.tokens = Counter()
        self.usage_samples = 0
        self.retries = 0
        self.hits = 0
        self.misses = 0
        self.review_start = None

    def __call__(self, event: dict):
        stage, status = event["stage"], event["status"]
        if event.get("kind") and status in ("completed", "error"):
            self.stage_ms[stage] += event["duration_ms"]
            usage = {
                k: event[k]
                for k in ("input_tokens", "output_tokens")
                if isinstance(event.get(k), int)
            }
            if usage:
                self.usage_samples += 1
                self.tokens.update(usage)
        if status == "cache_hit":
            self.hits += 1
        if status == "started" and event.get("kind") == "tool" and event["attempt"] == 1:
            self.misses += 1
        if status == "retry":
            self.retries += 1
        if stage == "task":
            self.outcomes[event["task_id"]] = {"status": status, "error": event.get("error")}
        if stage == "approval" and status == "requested":
            self.review_start = event["duration_ms"]
        elif self.review_start is not None and stage in ("approval", "session"):
            self.stage_ms["approval"] = event["duration_ms"] - self.review_start
            self.review_start = None
        if stage == "session" and status != "started":
            for outcome in self.outcomes.values():
                if outcome["status"] == "started":
                    outcome.update(
                        status="cancelled" if status == "cancelled" else "unfinished",
                        error=event.get("error"),
                    )
            event["summary"] = {
                "stage_ms": {k: round(v, 2) for k, v in self.stage_ms.items()},
                "task_outcomes": self.outcomes,
                "input_tokens": self.tokens.get("input_tokens"),
                "output_tokens": self.tokens.get("output_tokens"),
                "usage_samples": self.usage_samples,
                "retries": self.retries,
                "cache_hits": self.hits,
                "cache_misses": self.misses,
            }
        self.sink(event)
