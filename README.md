# Fieldnotes · Multi-agent deep research

Ask a question, edit the research plan, watch the source checks and download a cited Markdown report. Fieldnotes offers a React workspace and a Python CLI backed by **one research engine**. A coordinator can request additional evidence, but Python decides which calls fit the remaining budget.

[Run the offline demo](#run-the-offline-demo) · [Configure live research](#configure-live-research) · [Test](#testing) · [Deploy on Render](#prepare-a-render-web-service) · [HTTP API](docs/web-v2.md#http-contract) · [Engine reference](docs/engine.md)

![Fieldnotes research question screen, in explicitly simulated offline mode](docs/images/workspace.png)

| Status | Scope |
| --- | --- |
| Implemented and verified offline | Human review, bounded adaptive research, evidence recovery, CLI, authenticated API, responsive UI, simulated demo and cited download. Local Docker build, non-default port, same-origin browser workflow and MCP tool discovery with networking disabled. |
| Not verified by the full-stack tests | Live model availability and output quality, provider charges, actual Firecrawl searches/scrapes, Windows execution of the new web components, or a hosted Render deployment. |
| Deliberately out of scope | Concurrent researchers, multiple users or server processes, distributed state, precise cost accounting, automated quality scoring, generative UI and external tracing platforms. |

## Run the offline demo

Install [uv](https://docs.astral.sh/uv/) and [Node.js](https://nodejs.org/) with npm. Use Python 3.11–3.13 and Node 22.18+ in the 22.x line or a compatible newer LTS. The container uses Python 3.12 and Node 22.24. The first dependency installation needs network access. **No application token or provider keys are required for this local demo.**

```sh
git clone https://github.com/sevastopaul2047/multi-agent-deep-research.git
cd multi-agent-deep-research
uv sync --locked --python 3.12
cd frontend
npm ci
npm run build
cd ..
uv run --offline --locked python -m backend --demo
```

Open **[http://127.0.0.1:8000](http://127.0.0.1:8000)**. The commands also work in PowerShell. Building the frontend before starting the backend lets FastAPI serve the compiled application directly.

1. Select one of the three example questions, or keep the urban tree canopy question. Expand **Research limits** to change the budget.
2. Choose **Start research**. Inspect the plan, optionally edit and save it, then approve or reject it. Approval time counts toward the deadline.
3. Watch the tasks, source lookups, elapsed time, follow-up decisions and real call counters. You can cancel during planning, review or research. Open **Session summary** under Activity after the run for stage durations, cache hits, retries and reported token totals.
4. Download **Markdown** from the report. Open **History** to revisit other sessions while the server is running.

The demo uses deterministic model and tool adapters, not a second workflow. The examples use illustrative text and `example.org` links; custom questions produce a generic walkthrough, **not real research**. Editing a demo plan exercises the review interface but does not create new fixture content. The demo-only launcher binds to loopback, ignores live credentials, supplies a temporary demo credential to the same-origin UI and uses a temporary archive. Do not expose this launcher through a public proxy. For shared hosting, use the authenticated service below.

| Review | Research |
| --- | --- |
| ![Review and edit a simulated plan](docs/images/review.png) | ![Research tasks, actual counters and follow-up activity in the demo](docs/images/research.png) |

[View the mobile layout](docs/images/mobile.png) · [View the completed example report](docs/images/report.png)

## Architecture and workflow

```mermaid
flowchart LR
    Browser[React workspace] -->|Bearer HTTPS and polling| API[FastAPI]
    API --> Jobs[One active session]
    Jobs --> Engine[Python run_session]
    CLI[Python CLI] --> Engine
    Engine --> P[Planner]
    P --> H{Review plan}
    H -->|Reject| End[Stop]
    H -->|Approve or edit| S[Splitter]
    S --> R[Sequential researchers]
    R --> W[Search and scrape]
    W --> E[Validated evidence]
    E --> C{Coordinator}
    C -->|Feasible gaps| R
    C -->|Finish or stop at limits| F[Synthesis and citation check]
    F --> Out[Markdown and session events]
    Out --> API
```

| Role | Responsibility |
| --- | --- |
| Planner | Propose a short public-web plan based on the available tools and budget. |
| Splitter | Turn the approved scope into validated, distinct research questions. |
| Researcher | Search and read public pages, then submit evidence with observed source URLs. Each question has its own conversation. |
| Coordinator | Evaluate accumulated findings and failed attempts. Request new questions or finish; duplicate and over-budget work is blocked. |
| Synthesis | Write from numbered evidence. Python rejects missing or unknown citation IDs and appends the cited URLs. |

The default web budget is **1 initial question, 3 total, 1 follow-up round, 4 turns per researcher, 16 model calls, 8 web calls, 420 seconds overall and 90 seconds per request**. The API enforces ceilings separately from the browser. The CLI has its own [documented defaults](docs/engine.md#limits-and-recovery).

- **Bounded completion:** the engine protects a tool-free researcher answer and a separate synthesis call. If the last turn requests another tool anyway, Python refuses the dispatch. Only attributable text from successful observations can be recovered. Such reports are marked partial; no usable evidence or invalid citations means no report.
- **Restricted tools:** the agent can supply a search query or one HTTP(S) URL, not arbitrary MCP options. Successful identical requests are cached in memory for that session. Transient errors get at most one retry within the same budget.
- **Responsive review:** FastAPI owns a background asyncio task and an approval future. The browser polls snapshots and new events, not fabricated completion percentages. The archive stores Markdown and safe JSONL events, not a resumable worker.
- **Safe presentation:** report and plan Markdown skip raw HTML and remote images. Only HTTP(S) links can open in a new tab. Fonts and illustrations ship locally. Motion respects the operating system's reduced-motion setting.

See the [engine requirements](docs/requirements-v1.md), [web specification and endpoint contract](docs/web-v2.md) and [architecture guide](docs/architecture.md) for the control flow and extension points.

## Configure live research

The CLI and server read `.env` in the repository root. Existing shell variables win. Copy `.env.example` to `.env` if you do not already have one (`cp -n .env.example .env` or `Copy-Item .env.example .env` in PowerShell on a fresh checkout). Never commit `.env`, put secrets in `VITE_` variables or send provider keys to the browser.

| Variable | Purpose |
| --- | --- |
| `APP_ACCESS_TOKEN` | Required for normal web mode, even when using simulated providers. Set a unique random value of at least 24 non-whitespace ASCII characters, preferably 32 random bytes encoded as hex. Not needed by the CLI or loopback demo. |
| `HF_TOKEN`, `HF_MODEL_ID`, `HF_PROVIDER` | HF Inference Providers access, default Hub model and provider (`auto` by default). The researcher must support tool calling. |
| `FIRECRAWL_API_KEY` | Server-side Firecrawl credential. Local live runs use pinned `npx`; the container runs a preinstalled server. |
| `HF_<ROLE>_MODEL_ID`, `HF_<ROLE>_PROVIDER` | Independent overrides for `PLANNER`, `SPLITTER`, `COORDINATOR`, `RESEARCHER` and `SYNTHESIS`. Blank values inherit defaults. |
| `HF_MAX_TOKENS`, `HF_<ROLE>_MAX_TOKENS` | Per-generation output allowance (default 4,096), including reasoning where the provider counts it. Truncated or reasoning-only answers are not published. |
| `WEB_ARCHIVE_DIR`, `WEB_SESSION_RETENTION` | Dedicated web archive path (default `runs/web`) and session count (default 12, range 1–50). Use a writable path. |
| `HOST`, `PORT` | Local defaults `127.0.0.1:8000`. The image binds `0.0.0.0` on `PORT`; Render supplies `PORT`. |

See the [Kimi/Qwen configuration example](docs/engine.md#configure-a-live-run). Verify model and provider availability yourself. Structured responses are checked locally with Pydantic rather than assuming a particular provider supports strict server-side schemas. Routing through HF does not guarantee that a model supports the selected provider or tools.

### Authenticated browser service

After building the UI, set `APP_ACCESS_TOKEN` in `.env` and start one process:

```sh
uv run --locked python -m backend
```

Unlock the page with the **application token**, never an HF or Firecrawl key. It is sent in an Authorization header, kept in browser memory only, and cleared by locking or reloading. Normal mode starts with **Offline demo** selected. Select **Live research** explicitly to use configured providers. Missing settings disable live runs; a live error never triggers simulated research. The unlock token is shared access to every retained session, not a user account. Use HTTPS outside localhost.

### CLI

```sh
uv run --offline --locked python -m research --help
```

The following is a **live, potentially billable** test. Planning alone can incur a charge. Local live research needs `npx` and executes `firecrawl-mcp@3.47.0` after approval.

```sh
uv run --locked python -m research "How do cities measure urban tree canopy?" --max-subtasks 1 --max-total-subtasks 1 --max-rounds 0 --max-agent-steps 4 --max-model-calls 8 --max-tool-calls 3 --max-seconds 420 --call-timeout 90
```

The CLI writes `runs/<id>/events.jsonl`, `report.md` when available, and a replaceable `research_result.md` export. Use `--runs-dir`, `--output` and `--max-output-tokens` as needed. The `uv --offline` flag controls dependency resolution only; it does not block application network calls. See [CLI and troubleshooting](docs/engine.md).

## Local development

Use two terminals to get Vite hot reload. The development proxy forwards `/api` and `/health` to port 8000 without changing the browser's Host. Start from the repository root after installing the locked dependencies:

```sh
# Terminal 1
uv run --offline --locked python -m backend --demo
```

```sh
# Terminal 2
cd frontend
npm run dev -- --host 127.0.0.1
```

Open the displayed Vite URL, usually `http://127.0.0.1:5173`. Keep Vite on loopback. For production, `npm run build` type-checks the app and emits `frontend/dist`; restart FastAPI after the first build. No Vite server or cross-origin configuration is needed in production.

## Testing

From the repository root, after setup:

```sh
uv run --offline --locked python -m unittest discover -s tests -v
uv run --offline --locked python -m unittest discover -s tests -p "test_reliability.py" -v
```

The Python suite covers session summaries, engine regressions, approval, cancellation, retries, timeouts, tool validation, secret handling, concurrency rejection, retention and authenticated downloads. It includes simulated HF HTTP responses and a Python MCP subprocess over stdio. No provider credentials are required.

Stop local servers on ports 8000 and 5173 before starting these browser tests:

```sh
cd frontend
npm ci
npm run typecheck
npm run build
npx playwright install chromium
npm test
cd ..
```

The browser install is a one-time download. If Chrome is already available, set `CHROME_PATH` to its executable and skip the install. Playwright starts its own demo backend and Vite. It checks keyboard input, mobile layout, Markdown safety, review edits, history, cancellation, timeout, partial reports and a cited download. The tested environment was Linux with Python 3.11/3.12 for the engine and API, Node 22 and Chromium for the UI. Windows users should run the same checks locally.

## Docker: one web service

The [Dockerfile](Dockerfile) uses pinned Python and Node base manifests, `uv.lock`, the frontend npm lock and a [separate MCP runtime lock](deploy/mcp/package-lock.json). It builds the UI, installs the MCP package ahead of time and runs FastAPI as a non-root user. The Python CLI remains available in the image. No provider or application secret belongs in the build context.

```sh
docker build -t research-web:local .
# Optional automated smoke test; requires frontend dependencies and a test browser.
cd frontend
npm run test:docker
cd ..
```

The smoke test first initializes the installed MCP server and checks the two tool names **with container networking disabled**. It does not call a tool. It then starts a disposable service on a random local port with a temporary application token, exercises the compiled UI through login, demo review and download, checks the archive and stops the container.

To use the service yourself, set `APP_ACCESS_TOKEN` in a private `.env` and run:

```sh
docker run --rm --env-file .env -p 127.0.0.1:8000:8000 research-web:local
```

Open `http://127.0.0.1:8000` and use the application token from that file. The image already sets `HOST=0.0.0.0`, `PORT=8000` and the installed MCP binary. Avoid overriding them accidentally. `GET /health` checks process readiness without calling external services. To keep files beyond the container lifetime, mount a directory writable by UID 10001 at `/app/runs`; the session registry is still in memory.

## Prepare a Render web service

The repository contains [render.yaml](render.yaml) for **one Docker web service**. This is preparation, not a deployed instance. No Render account or paid resource is required for local testing.

1. When ready to publish, connect your fork or repository as a Blueprint in Render. Review the selected region, instance type and costs **before** applying. The supplied blueprint requests the free plan and disables automatic deploys. Alternatively choose a Docker web service using the root `Dockerfile` and `/health`.
2. Set `APP_ACCESS_TOKEN` as a secret in Render. Start with demo access only. Add `HF_TOKEN`, `FIRECRAWL_API_KEY`, `HF_MODEL_ID` and provider/role settings through Render's environment controls only when you want live work. Never pass secrets as Docker build arguments.
3. Keep one instance and the default single Uvicorn process. Do not override the platform `PORT`. Verify `/health`, then unlock the HTTPS URL and test an offline demo, plan review and download before any live requests.
4. Download reports promptly. Render's [free service limits](https://render.com/docs/free) include idle spin-down, cold starts, usage limits and an ephemeral filesystem. Restarts or deployments lose in-memory state and may erase archives. Free services do not support persistent disks.

## Limitations and extension points

- This is a **single-user** demonstration. One active job is allowed, including while waiting for approval. Closing the tab does not cancel it. Reopen History or cancel explicitly. Session retrieval after restart is not implemented.
- Timeouts are cooperative; remote work already accepted by a provider may still finish or be charged. Call and token limits do **not** guarantee a monetary ceiling.
- URL presence and numeric citations do **not** prove factual accuracy. Inspect the linked sources. Untrusted pages can be misleading, long pages can exceed context limits, and question deduplication is textual rather than semantic.
- Sequential execution is intentional. Bounded parallelism would require atomic admission, cache coordination, cancellation-safe MCP ownership and stable source ordering. See the [extension guide](docs/architecture.md#extension-guide) for worker, persistence, tracing, cost and evaluation boundaries.

## Attribution

Independent implementation inspired by Alejandro AO's [Firecrawl + Smolagents tutorial](https://github.com/alejandro-ao/open-deep-research-w-firecrawl). Fieldnotes uses DM Sans, Newsreader and Lucide; their license notices are included in [frontend/public/licenses](frontend/public/licenses).
