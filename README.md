# Multi-agent deep research

Turn a question into a reviewed research plan, investigate it with Firecrawl, and save a Markdown report with numbered sources. A coordinator can ask for more evidence after each batch. **Python, not the model, decides which work is allowed to run.**

This is an independent implementation inspired by Alejandro AO's [Firecrawl + Smolagents tutorial](https://github.com/alejandro-ao/open-deep-research-w-firecrawl).

| Status | What that means |
| --- | --- |
| Implemented and tested offline | Budget-aware web plans, human review, adaptive sequential research, tool-free final turns, excerpt recovery, role routing and token caps, progress, caching, logs and cited reports. |
| Not verified live | Paid inference, availability of any particular model/provider, `npx` startup of the real Firecrawl server, Firecrawl credentials, billing and live search/scrape results. |
| Deliberately deferred | Parallel or distributed workers, persistent caching, advanced tracing, monetary accounting, benchmarks, web UI/API and deployment. See the [extension guide](docs/architecture.md#extension-guide). |

[Requirements and acceptance tests](docs/requirements-v1.md) · [Core API and architecture](docs/architecture.md) · [Configuration template](.env.example)

## Start offline

Use [uv](https://docs.astral.sh/uv/) and Python 3.11–3.13. The commands below use Python 3.12. Dependency installation may need internet access. The tests do **not** need credentials, Node.js or access to research services.

```sh
git clone https://github.com/sevastopaul2047/multi-agent-deep-research.git
cd multi-agent-deep-research
uv sync --locked --python 3.12
uv run --offline --locked python -m unittest discover -s tests -v
uv run --offline --locked python -m research --help
```

The end-to-end test in `tests/test_session.py` drives the CLI with simulated HTTP responses through the installed Hugging Face client. It launches `tests/fixture_mcp.py` as a local Python subprocess and exchanges real MCP messages over stdio. It checks the report, follow-up loop, cache, usage and session files in a temporary directory. **It does not start the npm package or contact Firecrawl.** `uv --offline` governs dependency resolution; it does not make a normal research run offline.

### Replay the three-call failure without credentials

```sh
uv run --offline --locked python -m unittest discover -s tests -p "test_reliability.py" -v
```

The regression simulates one search and two scrapes. With four researcher turns, the fourth request has **no tools**. The tests cover a valid answer and a model that requests another tool anyway. Both successful replay paths use seven model requests (plan, split, four researcher turns, synthesis) and exactly three web requests. The second path produces a **partial** report from attributable page text, not a fourth outbound call. This is a deterministic fixture, not a claim about live provider behavior.

## Configure a live run

Live research requires Node.js **22.18.0 or newer**, npm and `npx` on `PATH`, a Hugging Face token with Inference Providers access, and a Firecrawl API key. From the repository root:

```sh
node --version
npm --version
npx --version
cp -n .env.example .env
```

Edit `.env` locally. Existing environment variables take precedence. Never commit `.env`, tokens, reports with sensitive content, or custom log directories.

| Setting | Purpose |
| --- | --- |
| `HF_TOKEN` | Shared Hugging Face access token. |
| `HF_MODEL_ID` | Default Hub chat model ID, without a provider suffix. The example is a starting point, not an availability guarantee. |
| `HF_PROVIDER` | Shared Hugging Face routing provider, default `auto`. |
| `FIRECRAWL_API_KEY` | Firecrawl credential passed to the local MCP process. |

Each role can override either setting independently: `HF_<ROLE>_MODEL_ID` and `HF_<ROLE>_PROVIDER`, where `<ROLE>` is `PLANNER`, `SPLITTER`, `COORDINATOR`, `RESEARCHER` or `SYNTHESIS`. Blank overrides inherit the shared value. Choose a researcher model/provider that supports chat tool calls. Splitter and coordinator models must reliably produce JSON.

```dotenv
# Example profile; confirm model access and tool support with the provider.
HF_MODEL_ID=Qwen/Qwen3-235B-A22B-Instruct-2507
HF_PROVIDER=deepinfra
HF_PLANNER_MODEL_ID=moonshotai/Kimi-K2.6
HF_COORDINATOR_MODEL_ID=moonshotai/Kimi-K2.6
# Splitter, researcher and synthesis inherit the Qwen model and provider.
HF_MAX_TOKENS=4096
HF_PLANNER_MAX_TOKENS=4096
HF_RESEARCHER_MAX_TOKENS=2048
```

The adapter uses [Hugging Face router suffixes](https://huggingface.co/docs/inference-providers/en/routing) for explicit providers. These are providers behind one HF account, not separate direct-vendor credentials. Other backends can implement the [model callable](docs/architecture.md#core-api).

### Output tokens and reasoning models

`HF_MAX_TOKENS` sets the default per-request output cap (4,096 if unset). Override any role with `HF_<ROLE>_MAX_TOKENS`. For example, `HF_COORDINATOR_MAX_TOKENS=6144` gives that role more room. `--max-output-tokens` places a ceiling over **all** role settings, including overrides. Values must be positive integers. These are requested generation limits, not input-context or spending limits.

Some providers consume the output allowance on reasoning before producing a visible answer. Separate reasoning fields and inline `<think>` / `<reasoning>` blocks are not used as answers. Truncated responses are rejected even if the visible text looks valid. Check the logged `model`, `max_tokens` and usage for the affected role. Existing shell variables override `.env`; a different logged route may indicate an old shell setting.

### First live check (user-run, may incur charges)

Start with one question, no follow-up batch and small call ceilings:

```sh
uv run --locked python -m research "How do cities measure urban tree canopy?" \
  --max-subtasks 1 --max-total-subtasks 1 --max-rounds 0 \
  --max-agent-steps 4 --max-model-calls 8 --max-tool-calls 3 \
  --max-seconds 420 --call-timeout 90 --output research_result.md
```

PowerShell equivalent, after setting `.env`:

```powershell
uv run --locked python -m research "How do cities measure urban tree canopy?" --max-subtasks 1 --max-total-subtasks 1 --max-rounds 0 --max-agent-steps 4 --max-model-calls 8 --max-tool-calls 3 --max-seconds 420 --call-timeout 90
```

1. Read the plan. Type `a` to approve, `e` to enter replacement text (end with a line containing only `.` and approve the revised plan), or `r` to reject. End-of-input rejects. **Planning already uses a model call**; rejection skips splitting, MCP startup and synthesis. Use `--yes` only for intentional unattended approval.
2. After approval and a valid split, the CLI launches `npx -y firecrawl-mcp@3.47.0`. This can download and execute third-party code. The topic, retrieved text and model-generated content can go to external services. Use trusted packages and suitable inputs.
3. Check the printed session directory, `events.jsonl` and the report. Open each source to confirm it supports the claims. A failed or rejected session does not replace a previous export.

For adaptive research, omit `--max-rounds 0` and allow more total questions than initial ones. For example:

```sh
uv run --locked python -m research "How do cities measure urban tree canopy?" \
  --max-subtasks 2 --max-total-subtasks 5 --max-rounds 2 \
  --output research_result.md
```

## How a session works

```mermaid
flowchart TD
    Q[Question] --> P[Planner: draft evidence plan]
    P --> H{Human review}
    H -->|Edit| H
    H -->|Reject| X[Stop without research]
    H -->|Approve| S[Splitter: validated questions]
    S --> B[Python: admit a bounded batch]
    B --> R[Research one question at a time]
    R --> E[Keep validated findings and record failures]
    E -->|Adaptive mode with evidence| C{Coordinator}
    C -->|More| G{New questions and capacity?}
    G -->|Yes| B
    G -->|No| Y[Synthesize available evidence]
    C -->|Finish| Y
    E -->|Fixed batch or interrupted with evidence| Y
    E -->|No evidence| F[No report]
    Y --> V{Valid citation IDs?}
    V -->|Yes| D[Archive complete or partial report]
    V -->|No| F
```

| Component | Responsibility |
| --- | --- |
| Planner and splitter | Budget a short public-web plan, then turn the **approved** text into ordered, distinct, nonempty questions. One corrected split is allowed for malformed JSON. |
| Researcher | Start a fresh conversation for each question. Search or scrape one tool at a time and return a summary with URLs observed by that researcher. |
| Coordinator | Review all findings and failed attempts. Return `{"action":"finish","tasks":[]}` or `{"action":"more","tasks":["New question?"]}`. Invalid decisions stop expansion. |
| Python executor and runtime | Validate requests, suppress duplicates, enforce budgets, retry transient errors, retain findings and record events. Failed attempts count toward limits. |
| Synthesis | Use validated findings or separately labeled source-linked excerpts, assign stable source IDs, check the report's numeric citations and append the cited URLs. |

The original synchronous `run` and `investigate` entry points remain for baseline callers. The CLI uses the async `run_session` API and **sequential** execution. An explicit turn loop replaces automatic agent fallbacks so the application can account for each request and stop on a failed tool call.

### Firecrawl boundary

The model sees only the two small schemas below, not the MCP server's full option set. Pydantic rejects unknown fields before dispatch. In particular, `categories: ["research", "developer"]` can no longer reach Firecrawl. The application adds fixed options, not arbitrary model-supplied settings.

| Tool | Model input | MCP arguments |
| --- | --- | --- |
| `firecrawl_search` | A trimmed, nonempty `query` up to 1,000 characters | `{"query":"urban canopy","limit":5}` |
| `firecrawl_scrape` | One HTTP(S) `url` without embedded credentials | `{"url":"https://example.org/study","formats":["markdown"]}` |

Validated requests share an in-memory cache within a session. Failed calls are not cached. JSON-RPC `-32602`, tool error envelopes and empty responses are failures, not evidence. See the [Firecrawl MCP documentation](https://github.com/firecrawl/firecrawl-mcp-server#available-tools) and [pinned package](https://www.npmjs.com/package/firecrawl-mcp/v/3.47.0).

## Limits and recovery

| CLI flag | Default | Enforcement |
| --- | ---: | --- |
| `--max-subtasks` | 3 | Initial questions, also capped by total capacity. |
| `--max-total-subtasks` | 6 | All admitted questions, including failed ones. |
| `--max-rounds` | 2 | Additional batches after the initial batch. Zero disables the coordinator. |
| `--max-agent-steps` | 5 | Researcher turns per question, including the final answer. Allow at least two for search and answer. |
| `--max-model-calls` | 40 | Model attempts across all five roles, including retries and split correction. |
| `--max-output-tokens` | Unset | Optional ceiling on per-role output tokens per model request. |
| `--max-tool-calls` | 20 | Outbound search/scrape attempts, including retries. Cache hits and MCP setup are not tool calls. |
| `--max-seconds` | 600 | Monotonic session deadline, including human review. |
| `--call-timeout` | 45 | Seconds per model or tool attempt and MCP startup, bounded by remaining time. |

All limits are positive except `--max-rounds`, which may be zero. Time values may be fractional. Python holds back **one model call** and **the smaller of the call timeout and 25% of session time** for synthesis. Before starting a task it requires capacity for two research calls and one external tool attempt, even if a future request might hit the cache. Timeouts are cooperative: cleanup, local writes and third-party work already accepted by a service can outlive cancellation.

The planner, splitter, coordinator and researcher receive remaining capacity, not just a task count. Plans target public web search and reading pages, not contacting people or carrying out fieldwork. An overlong or out-of-scope draft is replaced with a short web-only plan before review, without another model call. With a single question and three tool calls the fallback budgets one search and up to two page reads.

**The final researcher turn is separate from synthesis.** Python withholds tool schemas when another tool would leave no answer turn, model allowance, web calls or research time. The researcher still sees the successful observations. A tool request on that turn is never sent. If no usable answer arrives because of a limit, the pipeline can recover a verbatim passage from a successful structured result that pairs text with its own observed HTTP(S) URL. It does not turn titles, bare links, guessed URLs or failed requests into findings. A report using recovered text is always marked partial. See [recovery rules](docs/architecture.md#answer-reservation-and-evidence-recovery).

Timeouts, connection errors, rate limits and selected transient server failures get at most one retry after a short delay, subject to the same budgets. Authentication and invalid requests are not retried. A task failure does not erase earlier evidence. One validated finding or recoverable excerpt is enough to attempt a **Partial report** when tasks fail or expansion is interrupted. No usable evidence, failed synthesis, or missing/unknown citation IDs means no new report.

**These limits do not guarantee a monetary ceiling.** Providers may route or retry internally; tokens, pages, retries and Firecrawl operations can have different prices.

## Outputs and diagnosis

```text
runs/<session-id>/
  events.jsonl       # one structured event per line, including rejected/failed sessions
  report.md          # only on complete or partial success
research_result.md   # replaceable export; change with --output
```

The CLI prints stages and consumed attempt counts to stderr as work starts, including MCP startup, tool calls, retries, cache hits, the final answer turn and synthesis. For example, these are selected lines from the recovery path:

```text
[models 5/8, tools 3/3] t1 Final researcher turn (tools disabled)
[models 6/8, tools 3/3] t1 Recovered 2 source-linked excerpts
[models 7/8, tools 3/3] Writing cited report
```

Set `--runs-dir` to change the archive root. Events contain UTC time, session ID, task ID where applicable, stage, status, durations, attempts, safe error codes, configured model route and token counts when supplied. They omit prompts, raw tool results, exception bodies and credentials. The archive and default export are gitignored; protect custom paths yourself.

- **`authentication` / `invalid_request`**: check provider access, model/tool compatibility and credentials. Do not paste tokens into a bug report.
- **`missing_executable` / startup timeout**: check Node, npm, `npx`, network access and the pinned package. The first npm download may need a longer `--call-timeout`.
- **`no_evidence` / `invalid_data`**: inspect the task events. Check the researcher's JSON, tool support and source URLs; a guessed URL is not accepted.
- **`output_limit` / `reasoning_only`**: check the role and token cap. Increase it if appropriate, remove a lower CLI ceiling, or switch to an instruct model. The app never substitutes reasoning for a final answer.
- **`final_tool_request` / `invalid_final_response`**: the researcher could not finish cleanly. Look for `recovered` events and inspect the partial report if one was written.
- **`invalid_citations`**: synthesis did not cite a known source correctly. No unvalidated report is published.

A successfully written report, including a partial one, or deliberate rejection exits `0`. A failed session or write exits `1`, invalid CLI/configuration exits `2`, and keyboard interruption exits `130` during a run.

## Limits of the evidence

URL matching is textual and can miss equivalent links. A URL appearing in a tool result does **not** prove the page is trustworthy, was read in full, or supports a specific claim. Citation checks do not verify every sentence. Questions are deduplicated by normalized text, not meaning. Retrieved pages are untrusted; prompts instruct models to ignore embedded commands but do not guarantee resistance to misleading content. Large pages can exceed model context windows. Review reports before relying on them.
