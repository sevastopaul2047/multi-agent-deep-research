# Adaptive deep research • requirements v1.0

## Goal
Turn a question into a reviewed plan, bounded evidence collection and a cited Markdown report. Prove this offline with simulated model conversations and MCP results, including partial and rejected runs. Deliver to `main` without making live research calls.

## Non-goals
No parallel agents, queue, distributed cache, web UI/API, deployment, advanced tracing, financial guarantee, model benchmarks or automated truth scoring. Live integration belongs to the user.

## Current state
At `2dbb444` five offline tests pass. `research/pipeline.py` plans, validates a split, runs a single batch and numbers citations. `research/providers.py` filters MCP by name but forwards complex schemas to ToolCallingAgent. A mixed `developer` search category failed with -32602; fallback model calls and internal retries make budgets hard to enforce. `research/__main__.py` owns startup and one replaceable report.

## Design
```mermaid
flowchart LR
 CLI --> Pipeline
 Pipeline --> Planner --> Review --> Splitter --> Batch
 Batch --> Researcher --> Tools[Validated Firecrawl + cache]
 Batch --> Coordinator
 Coordinator -->|new questions within limits| Batch
 Coordinator -->|finish or bounded stop| Synthesis
 Synthesis --> Output
 Runtime[Session limits + events] --> Pipeline
```
`research.pipeline` will expose a CLI-free async session accepting a topic, async model and tool adapters, approval callback, limits and event sink. Approval returns the plan, revised text or rejection. Persist task IDs, questions, findings or safe failure codes in memory across batches. Coordinator JSON is either finish or more with questions. Python controls deduplication, admission and stop conditions. Every external attempt checks monotonic time and call ceilings, protecting synthesis time and a final model call. Reject empty evidence, missing citations, invented source IDs and unobserved URLs. Mark interrupted or incomplete coverage explicitly. Session directories hold JSONL events and successful reports; an explicit output path receives a copy.

## Decisions
- Use an explicit sequential tool-call loop with Hugging Face chat and the MCP SDK instead of unmetered fallback calls. Validate provider-independent JSON with Pydantic. Reuse baseline helpers and keep original tests.
- Review before splitting and opening MCP. Default to interactive review; require explicit noninteractive consent. Duplicate detection is textual, not semantic. One source-validated finding permits a partial synthesis.
- Per-role HF model/provider overrides inherit shared defaults. Only transient faults get bounded retries. Do not log raw prompts, outputs, exceptions or credentials.
- A future backend can substitute approval and output adapters. Bounded workers replace batch execution with atomic budget reservations. Persistent cache, tracing, quality evaluation and cost estimation extend the cache, event and result interfaces, not the coordinator.

## Risks
1. MCP and model payload differences: M1 simulates SDK objects and checks pinned npm schemas. Only live validation can establish service compatibility.
2. Hidden dispatch, stalls or runaway rounds: M2 counts attempts before calls, caps researcher turns and deadlines, and tests exhaustion, rejection and failure.
3. Leaks and lost results: M3 uses safe event fields, checks isolated sessions and tests a complete offline CLI path. URL presence cannot prove factual support.

## Milestones
Run from the repository root after `uv sync --locked --python 3.12`. Gate each step on `uv run --offline --locked python -m unittest discover -s tests -v`.

1. **Firecrawl boundary** (depends on none). Add `research/firecrawl.py`, update `research/providers.py` and CLI wiring. In `tests/test_firecrawl.py` require only query or HTTP(S) URL input, fixed safe payloads, rejection before dispatch, bounded errors and observed sources. Done when these and baseline tests pass. Commit separately.
2. **Working checkpoint** (depends on 1). Add `research/runtime.py`, `research/execution.py`, adapt `research/pipeline.py`, `research/providers.py` and `research/__main__.py`. In `tests/test_pipeline.py` check reviewed plans, structured gap decisions, preserved findings, duplicates, partial work, retry policy and every limit including synthesis reserve. Done when simulated sessions and `uv run --offline --locked python -m research --help` pass. Commit and push.
3. **Session delivery** (depends on 2). Add `research/output.py`, session caching and role configuration, update `.env.example`, `.gitignore`, `README.md`, `docs/architecture.md` and this spec. `tests/test_session.py` verifies isolation, safe telemetry, token usage, overrides and simulated end-to-end execution. Done when the full offline suite and help pass and `git ls-remote origin refs/heads/main` matches `git rev-parse HEAD`.

## Execution rules
Commit versioned requirements before code. Make incremental commits, exclude credentials and generated session data. No live tools, inference or deployment. Stop for an irreversible or out-of-scope choice only. Leave a tested checkpoint if constrained.
