# Adaptive deep research • requirements v1.0

**Baseline:** [`2dbb444`](https://github.com/sevastopaul2047/multi-agent-deep-research/commit/2dbb444). **Acceptance scope:** local, single-user, sequential execution. The [original implementation plan](https://github.com/sevastopaul2047/multi-agent-deep-research/blob/d1f1f5d/docs/requirements-v1.md) preceded code changes. This revision maps the same scope to delivered modules and offline tests.

## Goal and boundary

A user can review a proposed plan, let researchers investigate a bounded number of questions, and receive a sourced Markdown report. A coordinator can propose gap-filling work, but only Python can admit and execute it. Evidence must survive individual failures. No report may be published without validated findings and known citations.

The CLI owns interaction, environment configuration and local files. The [core API and architecture](architecture.md) define replaceable model, tool, review, event, cache and batch boundaries. Data flows from topic → plan → approval → validated split → sequential batches → coordinator → synthesis → session archive. Rejection, unavailable evidence or failed validation can stop this flow early.

## Independently testable requirements

| ID | Acceptance condition | Offline test file |
| --- | --- | --- |
| R1 · Firecrawl | Expose only `query` for search and `url` for scrape. Reject unsupported extras and credentialed/non-HTTP(S) URLs. Send fixed `limit` or `formats`. Never treat MCP errors, including `-32602`, as evidence. | `tests/test_firecrawl.py` |
| R2 · Review and split | Validate nonblank plan text; support approval, edit and rejection without UI code in the pipeline. Rejection opens no MCP connection. Enforce unique nonblank questions and a bounded split correction. | `tests/test_pipeline.py`, `tests/test_session.py`, `tests/test_research.py` |
| R3 · Coordination | Validate `finish` or `more` decisions. Preserve findings across rounds; suppress normalized duplicates and terminate duplicate-only or malformed proposals. | `tests/test_pipeline.py` |
| R4 · Limits | Enforce initial and total questions, additional rounds, turns, model/tool attempts and elapsed time. Reserve synthesis capacity and cap API waits. Count retries, not cache hits, as outbound attempts. | `tests/test_pipeline.py`, `tests/test_session.py` |
| R5 · Recovery | Retry known transient failures at most once, not authentication or validation failures. Track task errors. With sufficient evidence, attempt a marked partial report; otherwise return a failed result without a report. | `tests/test_pipeline.py`, `tests/test_firecrawl.py` |
| R6 · Configuration | Support independent HF model/provider settings for all five roles with shared defaults. Keep secrets out of logs. | `tests/test_session.py` |
| R7 · Observability and storage | Correlate session and task events; record stages, errors, retries, durations, usage when available and completion status. Preserve session archives and support a replaceable export. | `tests/test_session.py`, `tests/test_pipeline.py` |
| R8 · Cache | Cache successful identical validated search and scrape requests in memory per session. Retry a later request after an earlier failure rather than replaying the failure. | `tests/test_session.py` |
| R9 · Evidence | Require observed HTTP(S) sources, deduplicate URLs, reject missing or unknown citation numbers and append referenced URLs. URL presence alone does not establish accuracy. | `tests/test_research.py`, `tests/test_pipeline.py` |
| R10 · Reproduction | Preserve all five original tests. Exercise the CLI, SDK serialization, MCP stdio, adaptive research, logs, report and failure isolation with deterministic substitutes. | `tests/test_session.py`, `tests/fixture_mcp.py`, full suite |

## Delivery gates

1. Commit the restricted Firecrawl boundary and simulated regression tests separately.
2. Push a passing core checkpoint with review, orchestration, limits, retry policy and partial synthesis.
3. Complete routing, session management, cache, documentation and full offline checks; verify the remote `main` commit matches the local commit.

```sh
uv sync --locked --python 3.12
uv run --offline --locked python -m unittest discover -s tests -v
uv run --offline --locked python -m research --help
```

## Not covered by acceptance

No paid inference or real Firecrawl calls are part of verification. The [user-run live check](../README.md#first-live-check-user-run-may-incur-charges) must establish credentials, model availability, tool calling and service behavior. No guaranteed monetary limit or factual-accuracy claim follows from offline tests.

Parallel execution, distributed workers, multi-user services, persistent caching, advanced tracing, cross-provider cost accounting, benchmarking, automated quality evaluation, a web API/UI and deployment are deliberately excluded. See the [extension guide](architecture.md#extension-guide) for their integration points.
