# Research workspace • requirements v2.0 and delivery plan

## Goal
Run the existing research engine from a single-user browser workspace. Support explicit offline demonstrations, reviewed live work and cited Markdown downloads. Ship tested checkpoints to `main`, not a public deployment.

## Non-goals
No new orchestrator, parallel agents, queues, multi-tenancy, distributed caching, external tracing, billing, benchmarks, generative UI, Kubernetes or cloud provisioning. Preserve the CLI and [v1.1 safeguards](requirements-v1.md).

## Current state
Priority 0 is a verification gate, not a rewrite. At `e74d860` all 51 tests passed on Linux, including the three-tool regression. The owner also reported a successful live run; this work does not make live calls. `research.pipeline.run_session` already accepts a reviewer, provider callables, event sink, session ID and limits. The CLI currently owns terminal review and output.

## Design
```mermaid
flowchart LR
    UI[React and TypeScript] -->|Same-origin bearer API| API[FastAPI]
    API --> Registry[One active asyncio job]
    Registry --> Core[run_session]
    Core -->|Draft| Review[Approval future]
    API -->|Edit, approve or reject| Review
    Review --> Core
    Core --> Live[HF and MCP]
    Core --> Demo[Explicit local fixtures]
    Core --> Archive[Events and Markdown]
    Archive --> API
```
The API injects adapters, never implements research decisions. It maps engine events to planning, awaiting approval, researching, reviewing evidence, synthesizing and terminal states. A bounded in-process registry holds review futures and results. The UI polls status/events and downloads via authenticated fetch. The built application shares one origin with FastAPI.

## Decisions
Keep one server process and one active job. Use an environment access token held only in browser memory. A separate loopback-only demo launcher can generate a temporary demo credential without accepting live requests. Never fall back to fixtures silently. Use the normal approval and citation gates even in demonstrations.

## Risks
Cancel while waiting for approval or awaiting I/O; reject duplicate work and malformed settings; never disclose provider secrets, private reasoning or raw errors. Verify browser Markdown rendering, cold installs, Docker runtime dependencies and the `PORT` contract. Explicitly report any unavailable platforms.

## Milestones
1. **API** (depends on P0). Add `backend/`, `tests/test_backend.py` and locked dependencies. Start, list, status, poll, edit, approve, reject, cancel and download; protect every research route, bound inputs, retention and resources, and close tasks on shutdown. Gate: `uv run --offline --locked python -m unittest discover -s tests -v` passes with mocked success, partial, failure, timeout, cancellation and access-control cases.
2. **Browser** (depends on 1). Add `frontend/` and explicit simulated providers. Provide responsive input and limits, Markdown review, cancellation, real counters and events, safe cited report and download. Gate: `cd frontend && npm ci && npm run build && npm test` plus a browser run from question through download, including small screens.
3. **Production preparation** (depends on 2). Add `Dockerfile`, `.dockerignore`, `render.yaml`, server static wiring, `.env.example`, README and screenshots. Gate: `docker build -t research-web .` and local smoke checks where supported; single process on `0.0.0.0:$PORT`, health, assets, demo, archive, pinned MCP runtime. Verify GitHub head and document untested live steps.

## Execution rules
Run regressions and push each tested milestone. No paid inference, live Firecrawl requests, account changes or deployment. Keep the single-worker safety guarantees over optional concurrency.
