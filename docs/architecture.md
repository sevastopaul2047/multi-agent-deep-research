# Architecture and extension guide

The application has one research lifecycle, `await research.pipeline.run_session(...)`. It does not read stdin, environment variables or files. A caller supplies the model, tool context, approval callback and optional event sink. `research.__main__` wires those ports to the CLI. `backend.app` and `backend.sessions` wire them to HTTP. Async I/O provides cancellable waits, **not concurrent researchers**.

```mermaid
flowchart TB
    CLI[CLI or FastAPI] -->|inject review and adapters| Core[Session lifecycle]
    Core --> Planning[Plan, split and decision prompts]
    Core --> Executor[Sequential batch executor]
    Core --> Report[Evidence numbering and citation checks]
    Core --> Runtime[Runtime: deadlines, attempts and events]
    Executor --> Agent[Researcher conversation]
    Agent --> Runtime
    Runtime -->|role and messages| Model[HF router or injected model]
    Runtime --> Cache{Validated request cached?}
    Cache -->|Miss| MCP[Firecrawl via MCP stdio]
    Cache -->|Hit| Agent
    MCP -->|Success| Agent
    Runtime -->|event dictionaries| Sink[JSONL or injected sink]
    Core -->|Session result| CLI
    CLI --> Files[Session archive and export]
```

## Code map

| Module | Owns | Does not own |
| --- | --- | --- |
| [`contracts.py`](../research/contracts.py) | `Tasks`, `Decision`, `Finding`, chat messages, task/session state, callback signatures | Provider or filesystem access |
| [`planning.py`](../research/planning.py) | Planner, split and coordinator prompts; follow-up deduplication | Calling a model or admitting work |
| [`pipeline.py`](../research/pipeline.py) | Approval boundary, initial split, batch transitions, decision validation, completion status | Terminal interaction or vendor configuration |
| [`execution.py`](../research/execution.py) | Ordered task admission, task IDs, per-task success/failure | Choosing the research direction |
| [`providers.py`](../research/providers.py) | HF role routing, output caps, visible model replies and bounded researcher conversation | Global resource policy |
| [`evidence.py`](../research/evidence.py) | Check observed source URLs and extract attributed passages from successful structured results | Deciding whether a claim is true |
| [`firecrawl.py`](../research/firecrawl.py) | Model-visible schemas, canonical payloads, MCP lifecycle, result/error decoding | Deciding what to research |
| [`runtime.py`](../research/runtime.py) | `Limits`, attempt accounting, time windows, retry classification, cache and event emission | File format or CLI presentation |
| [`report.py`](../research/report.py) | Numbered evidence, synthesis prompt, citation verification, bibliography and partial marker | Agent execution |
| [`output.py`](../research/output.py) | UUID archive, JSONL sink and report copies | Model input and research decisions |
| [`__main__.py`](../research/__main__.py) | Parse settings, collect consent, wire adapters, present results and exit codes | Coordinator policy |

## Core API

`run_session(topic, model, tools, approve, *, limits, emit, session_id, cache, batch)` has four required arguments. The keyword-only arguments have defaults. Here is a runnable example with no network, credentials or disk writes. Run it from the repository root after `uv sync --locked --python 3.12`:

```sh
uv run --offline --locked python - <<'PY'
import asyncio
from contextlib import asynccontextmanager
from research.contracts import Call, Reply
from research.pipeline import run_session

async def approve(plan):
    return plan  # A UI could return edited text or None.

@asynccontextmanager
async def tools():
    async def send(name, payload):
        assert name == 'firecrawl_search' and payload == {'query': 'canopy', 'limit': 5}
        return '{"url":"https://example.org/study"}'
    yield send

async def model(role, messages, schemas):
    if role == 'researcher' and messages[-1]['role'] != 'tool':
        return Reply(calls=[Call('firecrawl_search', {'query': 'canopy'}, 'c1')])
    return Reply({
        'planner': 'Check a municipal measurement study.',
        'splitter': '{"tasks":["How was canopy measured?"]}',
        'researcher': '{"summary":"Fixture uses imagery.","sources":["https://example.org/study"]}',
        'coordinator': '{"action":"finish","tasks":[]}',
        'synthesis': 'The simulated study used imagery [1].',
    }[role])

result = asyncio.run(run_session('Canopy measurements', model, tools, approve))
assert result.status == 'complete' and result.model_calls == 6 and result.tool_calls == 1
print(result.report)
PY
```

- **Model:** async `(role, messages, schemas) -> Reply`. Chat messages are dictionaries. Only tool-enabled researcher turns receive schemas. `None` means tools are disabled. Return text or one `Call` with a name, argument object or JSON string, and call ID. Usage fields are optional. Do not hide client retries inside an adapter.
- **Tools:** a zero-argument factory for an async context manager yielding async `send(name, payload) -> str`. It opens once per approved, admitted session. Return successful observations only; raise on failure. Keep cancellation and context exit bounded. The runtime, not the backend, owns per-session cache lookup and dispatch accounting.
- **Review:** async `(draft: str) -> str | None`. Return the original text, replacement text, or `None` to reject. Blank edits are invalid. The CLI uses a separate terminal reader so input cannot block the event loop's review timeout.
- **Events:** `emit(event: dict) -> None` is a synchronous callback, a no-op by default. Keep it fast. `SessionFiles.record` appends UTF-8 JSONL. `session_id` defaults to a fresh UUID; the CLI supplies its archive ID.
- **State:** a `Session` contains the topic, approved plan, ordered tasks, number of additional rounds, call counters, status, reason and optional Markdown report. Each task contains its question, session-local ID (`t1`, `t2`, …) and a `Finding` or safe error code. `Task.recovered` holds independently validated excerpts, not a fabricated successful finding. The CLI archives logs and final reports, not a resumable copy of in-memory state.

## Control flow and invariants

1. Start the monotonic timer before planning. Require a nonempty plan and explicit review result. Reject before decomposition or tool startup. Validate the split with Pydantic and permit one **new corrected generation** for invalid split JSON, never repeated transport retries for bad input.
2. Admit at most `min(initial_tasks, total_tasks)` questions. Initialize one MCP connection after validation. A question requires room for two researcher calls and one outbound tool attempt in addition to the synthesis reserve. Each fresh researcher has isolated messages and observations; only validated tool responses are reusable across tasks.
3. Validate query/URL arguments, reject extra keys, add fixed options and serialize `[tool_name, payload]` with sorted keys as the cache key. A cache hit consumes a researcher turn but no outbound tool attempt. Never cache an exception, error envelope or empty response.
4. Reserve one model call and `min(call_timeout, seconds / 4)` seconds for synthesis. Count each dispatched attempt **before** invoking the adapter. Each logical call gets at most two attempts, with a 250 ms delay before retrying timeouts, connection errors, HTTP 408/429 or 500/502/503/504. The delay and second attempt still compete for the remaining budget. Internal service-side activity is not measured.
5. Reject findings without a nonempty summary and at least one HTTP(S) source. Every submitted URL must match the researcher's successful observations, ignoring a trailing slash. A failed task remains in the task list. Authentication or exhausted global budgets stop collection; isolated failures can leave capacity for other questions.
6. With evidence and adaptive mode enabled, the coordinator sees every completed finding and failed question. It must return exactly `action` and `tasks`: `finish` requires an empty list; `more` requires nonempty questions. It may assess the last batch even when no more work can be admitted. Python checks round and total ceilings, deduplicates within the proposal and against **all** attempted questions, and clips to remaining capacity before dispatch. Normalization uses Unicode NFKC, case folding, whitespace collapse and trailing punctuation removal. A duplicate-only proposal stops the loop rather than asking again.
7. If a task fails, the decision is invalid, or a requested expansion is blocked, synthesize a marked partial report when at least one validated finding or independently recoverable excerpt exists and synthesis succeeds. Never use a failed model answer as evidence. Missing/unknown numeric citations fail closed. Only referenced URLs are appended; a source shared across tasks keeps the same number. Cancellation is logged and propagated, not turned into an invented answer.

### Answer reservation and evidence recovery

`Runtime.budget()` snapshots unused model attempts **excluding synthesis**, available web requests, remaining working seconds, task slots, rounds and turn limits. Planning subtracts the planner and splitter calls; splitting and coordination subtract their own call. Each prospective question needs at least one web request and two model calls. `bounded_plan` checks length, action prefixes and common non-web commitments. An unrealistic draft is replaced locally, not retried. This is a presentation guard, not semantic verification: only the tool allowlist and runtime authorize actions, including after a human edit.

For each researcher iteration, the maximum remaining tool turns is the nonnegative minimum of:

- remaining agent turns minus one answer turn;
- available pre-synthesis model attempts minus one answer attempt;
- remaining outbound web calls.

During tool-enabled research, the runtime additionally protects `min(call_timeout, initial_work_seconds / 4)` of the pre-synthesis time window for an answer. A retry must pass the same checks as an initial attempt. When no tool turn fits, the HF request omits `tools`; the full successful observation history and an explicit request for JSON remain. A previous tool request cannot authorize a new dispatch. No extra fallback model call is added outside the step limit.

```mermaid
flowchart TD
    B[Recompute budget] --> T{Room for tool and answer?}
    T -->|Yes| A[Ask researcher with two tool schemas]
    A -->|Tool request| D[Validate and check remaining calls]
    D -->|Success| K[Keep observation locally]
    K --> B
    T -->|No| F[Ask for JSON without tools]
    F -->|Answer| V[Validate finding and observed sources]
    A -->|Answer| V
    F -->|Extra tool or malformed output| E[Extract attributed excerpts only]
    D -->|Budget stop| E
    V -->|Valid| S[Synthesis with numbered sources]
    E -->|Usable evidence| S
    E -->|No usable evidence elsewhere| N[No report]
    S --> C{Citations valid?}
    C -->|Yes| R[Partial if excerpts or gaps]
    C -->|No| N
```

`execute_task` retains successful observations outside the conversation loop until validation finishes. On a bounded interruption, an unwanted final tool request or malformed final JSON, `recover_excerpts` recognizes JSON objects, arrays and `data` / `web` envelopes. It requires `url`, `metadata.sourceURL` or `metadata.url` in the same record as nonempty `markdown`, `text`, `description` or `snippet`. It reuses the observed-URL check, rejects credentialed URLs and keeps at most 1,600 characters per source, preferring page text to search snippets. Unstructured text without a reliable association, titles alone and errors do not qualify. A model citing an unobserved URL fails validation; its summary is never rescued.

The synthesis prompt distinguishes `unreviewed_web_excerpt` from a researcher `summary`. Each receives source IDs from the same global URL table. The final citation gate is unchanged and every report using excerpts is explicitly partial. Timeouts and external cancellation are cooperative; user cancellation still propagates without synthesis.

### Provider response handling

`output_limits` resolves the shared `HF_MAX_TOKENS` default, then each `HF_<ROLE>_MAX_TOKENS`, then the optional CLI ceiling. `hf_model` passes the resulting `max_tokens` on every generation. Adapters should map only visible content and tool calls into `Reply`. Separate reasoning metadata is discarded; inline reasoning is removed before validation. Reasoning without visible content or a tool call is `reasoning_only`. Length-truncated responses are `output_limit`. Neither is retried as a network failure. Usage, when available, is recorded even for these rejected responses.

### Session events

A completed model call can look like the following illustrative JSONL line (not a live observation):

```json
{"time":"2026-12-31T12:00:00+00:00","session_id":"example","task_id":"t1","stage":"researcher","status":"completed","duration_ms":104.2,"kind":"model","attempt":1,"model":"org/model:novita","input_tokens":120,"output_tokens":35}
```

The CLI forwards events to both `SessionFiles.record` and the flushed stderr progress renderer. `model_calls` and `tool_calls` are cumulative attempted dispatches. `final_turn` signals a researcher request with no tools, and `recovered` counts separately attributed excerpts. Correlate events by session and task, not task ID alone. Call and task durations measure that operation; session and transition durations measure elapsed session time. A completed model call means a response arrived, **not** that its content passed downstream validation. Use task and terminal session statuses for outcomes. Unknown usage is `null`, not a measured zero. Avoid sending raw request payloads, credentials or exception text to the sink.

## Extension guide

These are integration points, **not implemented services**.

| Deferred capability | Where it fits | Constraint to preserve |
| --- | --- | --- |
| Bounded parallel agents | Replace the `batch` callable with a bounded scheduler around `execute_task`. | Make admission, budget reservation, cache fills and event ordering safe for concurrent access first. Retain stable source and task order. |
| Distributed workers, queues and multi-user operation | Persist session/task contracts behind a job owner and coordinate admissions there. | Add tenant isolation, idempotent task IDs and shared cancellation; never share credentials or caches across users. |
| Persistent cache | Supply a session-scoped `MutableMapping[str, str]` via `cache=` or adapt `Runtime.tool` for async storage. | Namespace by tenant, tool version and policy; expire stale evidence. Keep failures out. |
| OpenTelemetry or LangSmith | Translate `emit` dictionaries into spans and counters in an external sink. | Preserve the safe field set, correlate IDs and track dropped events. |
| Cost estimates | Join observed token and tool events with versioned price tables and provider invoices. | Distinguish missing usage, estimates and actual charges. Calls are not monetary guarantees. |
| Quality evaluation and benchmarks | Replay approved fixtures against alternate `model` callables and score `Session.tasks` and reports separately. | Assess claim support independently of syntactic URL and citation checks. |
| Generative UI | Build optional views from validated session structures, not model-generated executable markup. | Keep safe rendering and approval boundaries. |
| Multi-instance hosting | Replace process-local session state and admission control before scaling the packaged service. | Keep global limits, coordinated cancellation and authenticated ownership. |

## Web integration boundary (v2)

See the [web specification](web-v2.md). FastAPI supplies an async approval future, server-validated limits, a session sink and either live or explicitly simulated adapters to the same `run_session` call. The registry, not the engine, owns HTTP access control, cancellation and retention. React polls that registry. The production image uses one Uvicorn process serving both the API and compiled static files; increasing the worker count requires shared state and admission control first.

### Session summaries

`research.telemetry.SessionEvents` is a per-session callback around the injected sink, not a tracing service. It folds events into `summary` on the terminal `session` event, including for unsuccessful runs. The browser reads it from the ordinary event cursor and exposes a **Session summary** under Activity. No provider calls, extra endpoints or raw payloads are involved.

- `stage_ms` sums completed or errored attempts for each role/tool. `approval` measures waiting for review, including a timeout. These figures exclude startup, backoff, cancelled in-flight requests and other overhead; they need not sum to the elapsed wall time.
- `task_outcomes` maps session-local IDs to status and safe error code, including `recovered` when excerpts were salvaged. The session event's top-level `error` carries the overall stop reason.
- `input_tokens` and `output_tokens` are sums **only where reported**. Missing totals are `null`; `usage_samples` shows how many responses reported at least one count. The demo does not invent token usage.
- `cache_hits` counts successful cache reads. `cache_misses` counts initial dispatches on uncached requests, including failures; a retry is not another miss. `retries` counts retry events. A future tracing adapter can consume the same sanitized dictionaries.
