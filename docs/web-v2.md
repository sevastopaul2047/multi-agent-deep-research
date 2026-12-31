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

## HTTP contract

Run `uv run --offline --locked python -m backend --demo` after `uv sync --locked`, or configure `APP_ACCESS_TOKEN` and run `uv run --locked python -m backend` for normal access. All `/api` research requests require `Authorization: Bearer <application token>`. Only the explicitly local simulation launcher enables `POST /api/local-demo`, a same-origin, loopback-only handshake using `X-Local-Demo: 1` that returns its random per-process demo credential, never the configured application token. This launcher cannot use live adapters. The public `GET /health` only reports readiness and whether that launcher is in use.

| Method and path | Contract |
| --- | --- |
| `GET /api/config` | Default and maximum limits, curated sample questions and whether live adapters are configured. |
| `POST /api/sessions` | JSON `{ "topic": "…", "mode": "demo" }` or explicit `live`, optionally with `limits`. Returns 202 and a snapshot. No implicit simulation. |
| `GET /api/sessions` | Retained in-process sessions, newest first. |
| `GET /api/sessions/{id}` | Current state, draft, questions, counters, limits, elapsed time and safe reason. |
| `GET /api/sessions/{id}/events?after=0` | Ordered event slice and next cursor. `after` counts already received events. |
| `POST /api/sessions/{id}/plan` | `{ "action": "edit", "plan": "…" }` saves a pending replacement. `approve` accepts the current plan or an accompanying edit. `reject` ends the session. |
| `POST /api/sessions/{id}/cancel` | Cancel the active task, release its review future and await provider cleanup. Safe to repeat. |
| `GET /api/sessions/{id}/report` | JSON with `markdown` for completed or partially completed sessions only. |
| `GET /api/sessions/{id}/download` | The same Markdown as a UTF-8 attachment. |

IDs are 32 lowercase hex characters. Clients should handle 401 (application access), 404 (missing/expired), 409 (state conflict), 413/422 (invalid request), 429 (start limit) and 503 (unconfigured providers or archive). Requests have a 16 KiB body limit. Only submit complete limit objects based on `/api/config`. The single-loop registry admits one active job and at most ten valid starts per minute. The engine still enforces each dispatch. Terminal archives are pruned oldest first within the dedicated server directory; only marked web directories are eligible. Restarting loses in-memory sessions and review futures, even with a persistent filesystem.

## Browser checkpoint

The React workspace uses the HTTP contract above. Run `uv run --offline --locked python -m backend --demo` in the repository root, then `cd frontend`, `npm ci` and `npm run dev -- --host 127.0.0.1` in another terminal. Open the Vite URL. Its development proxy preserves the original loopback Host and Origin. Only the local demo launcher can bootstrap a process-lifetime demo-only credential. Normal service mode requires manually unlocking the workspace, even for simulated jobs.

The client polls state and incremental events at 650 ms intervals while active. Each poll finishes before the next starts. It stops polling at terminal states and offers manual retry after a connection error. A reload discards the token; after unlocking again the browser reconnects to an active session if the backend still has it. The three sample questions have curated illustrative responses. Other demo questions use generic fixtures, not a live answer. The exported report is the server's Markdown, fetched with an Authorization header and saved as a temporary browser Blob URL without credentials.

Use `npm run build` for type checking and a production bundle. Stop manually started servers, install the test browser once with `npx playwright install chromium`, then run `npm test` from `frontend/`. Browser tests launch their own loopback demo server and Vite on ports 8000 and 5173. Alternatively set `CHROME_PATH` to a compatible local Chromium executable. The tests cover the real approval lifecycle, mobile layout, reduced motion, Markdown safety, cancellation, timeout, partial reports, history and a downloaded cited report. Desktop and phone captures in [docs/images](images) show simulated data only.

## Production checkpoint

The non-root Docker service runs `python -m backend` with one Uvicorn process on `0.0.0.0:$PORT`. It mounts the Vite bundle only after API registration. Python, Node, npm, npx, built assets and a lockfile-installed `firecrawl-mcp` are present in the final image. The image uses the executable selected by the trusted server environment, not a browser-supplied command. Build context is allowlisted. No credentials are needed at build time.

`frontend/docker-smoke.mjs` verifies startup of the real MCP server with networking disabled and checks discovery of the two required tool names. It then launches a separate local application container using an ephemeral test token, a non-default port and custom archive directory. Chromium unlocks the workspace, completes simulated research, downloads Markdown and checks that reloading clears access. Tests never query live services. See [Docker and Render instructions](../README.md#docker-one-web-service) for setup and limitations. Passing the local smoke test is not evidence of a Render deployment.

## Optional scope decision

Structured terminal summaries are implemented in `research/telemetry.py` and tested in `tests/test_telemetry.py`. Parallel researchers are deferred: the current executor relies on ordered admission, cache updates and one MCP client. Parallelizing it without atomic reservations could consume another task's answer allowance. `execute_batch` remains the extension point; see the [architecture guide](architecture.md#extension-guide).
