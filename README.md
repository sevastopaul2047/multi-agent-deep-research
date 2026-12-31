# Multi-agent deep research

A Python CLI that turns a question into a Markdown report with numbered citations.
This is an independent implementation inspired by Alejandro AO's
[Firecrawl + Smolagents tutorial](https://github.com/alejandro-ao/open-deep-research-w-firecrawl).

## Setup

Install uv and use Python 3.11–3.13. Live research also needs Node.js with npm
and npx on PATH. Run these commands from the repository root.

```sh
uv sync --locked --python 3.12
```

Copy `.env.example` to `.env` and fill in the settings. Existing environment
variables take precedence. The CLI loads the file before importing providers.

| Variable | Meaning |
| --- | --- |
| HF_TOKEN | Hugging Face token with Inference Providers access |
| HF_MODEL_ID | Model supporting chat and tool calling. The example is a starting point, availability varies. |
| HF_PROVIDER | Inference provider, defaults to auto |
| FIRECRAWL_API_KEY | Firecrawl API credential |

## Offline verification

After setup, run the tests without credentials, Node.js or network access.

```sh
uv run --offline --locked python -m unittest discover -s tests -v
uv run --offline --locked python -m research --help
```

## Live research

Live runs can incur inference and Firecrawl charges. They execute the npm
package `firecrawl-mcp` locally through `npx -y` and send research data to
external services. Only run with trusted packages and suitable input.

```sh
uv run python -m research "How do cities measure urban tree canopy?" --max-subtasks 3 --max-agent-steps 5 --output research_result.md
```

The example shows the defaults. Both limits must be positive integers.
The step limit applies per researcher. Allow room for search and a final
answer. A step can call multiple tools, and Smolagents can request a fallback
answer on exhaustion. These settings do not cap total calls or spending.
A successful run replaces the output file.

## Workflow

1. `research/pipeline.py` requests a plan, then a JSON object containing a
   `tasks` array. Pydantic rejects empty, duplicate or malformed questions.
   The coordinator retries invalid output once and takes the first N questions.
2. Python runs a fresh Smolagents ToolCallingAgent for each question in order.
   `research/providers.py` shares one Firecrawl MCP session, exposing search
   and scrape when available. Each researcher returns a summary and URLs.
3. The coordinator checks URLs against Firecrawl observations, deduplicates
   them, and supplies numbered evidence to the synthesis model. It rejects
   missing or unknown citation numbers and appends the cited sources.

Review the report before relying on it. URL matching can miss differently
formatted links and cannot establish whether a page supports a claim.
If a researcher fails validation the run stops without writing a partial report.
