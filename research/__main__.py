"""Local CLI: configuration, human review and presentation only."""

import argparse
import asyncio
import os
import sys
from concurrent.futures import Future
from functools import partial
from pathlib import Path
from threading import Thread

from dotenv import load_dotenv
from pydantic import ValidationError

from .firecrawl import firecrawl
from .output import SessionFiles
from .pipeline import run_session
from .providers import hf_model, model_targets, output_limits
from .runtime import Limits


def review(plan: str) -> str | None:
    try:
        while True:
            print(f"\nProposed plan:\n{plan}\n")
            choice = input("[a]pprove, [e]dit or [r]eject? ").strip().lower()
            if choice in ("a", "approve"):
                return plan
            if choice in ("r", "reject"):
                return None
            if choice in ("e", "edit"):
                print("Enter the replacement plan. Finish with a line containing only a period.")
                lines = []
                while (line := input()) != ".":
                    lines.append(line)
                replacement = "\n".join(lines).strip()
                if replacement:
                    plan = replacement
    except EOFError:
        return None


async def approve(plan):
    # A pending terminal read must not hold up asyncio.run shutdown on timeout.
    answer = Future()

    def read():
        if answer.set_running_or_notify_cancel():
            try:
                answer.set_result(review(plan))
            except Exception as exc:
                answer.set_exception(exc)

    Thread(target=read, daemon=True).start()
    return await asyncio.wrap_future(answer)


async def auto_approve(plan):
    return plan


def arguments(argv):
    parser = argparse.ArgumentParser(
        prog="python -m research",
        description="Research a topic and save a cited report.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("topic", type=str.strip)
    parser.add_argument(
        "--yes", action="store_true", help="Approve the initial plan without prompting"
    )
    parser.add_argument(
        "--output", type=Path, default=Path("research_result.md"), help="Report path"
    )
    parser.add_argument("--runs-dir", type=Path, default=Path("runs"), help="Session archive root")
    defaults = Limits()
    parser.add_argument(
        "--max-subtasks", type=int, default=defaults.initial_tasks, help="Initial questions"
    )
    parser.add_argument(
        "--max-total-subtasks", type=int, default=defaults.total_tasks, help="All questions"
    )
    parser.add_argument(
        "--max-rounds",
        type=int,
        default=defaults.additional_rounds,
        help="Additional batches (0 disables follow-ups)",
    )
    parser.add_argument(
        "--max-agent-steps", type=int, default=defaults.agent_steps, help="Turns per researcher"
    )
    parser.add_argument(
        "--max-model-calls", type=int, default=defaults.model_calls, help="Model attempts"
    )
    parser.add_argument(
        "--max-tool-calls", type=int, default=defaults.tool_calls, help="Firecrawl attempts"
    )
    parser.add_argument(
        "--max-seconds",
        type=float,
        default=defaults.seconds,
        help="Session time including approval",
    )
    parser.add_argument(
        "--call-timeout", type=float, default=defaults.call_timeout, help="Seconds per API attempt"
    )
    parser.add_argument(
        "--max-output-tokens",
        type=int,
        help="Upper bound on generated tokens per model request across roles",
    )
    args = parser.parse_args(argv)
    if not args.topic:
        parser.error("topic cannot be blank")
    try:
        limits = Limits(
            initial_tasks=args.max_subtasks,
            total_tasks=args.max_total_subtasks,
            additional_rounds=args.max_rounds,
            agent_steps=args.max_agent_steps,
            model_calls=args.max_model_calls,
            tool_calls=args.max_tool_calls,
            seconds=args.max_seconds,
            call_timeout=args.call_timeout,
        )
    except ValidationError as exc:
        parser.error(str(exc))
    load_dotenv(Path.cwd() / ".env")
    missing = [
        key
        for key in ("HF_TOKEN", "HF_MODEL_ID", "FIRECRAWL_API_KEY")
        if not os.getenv(key, "").strip()
    ]
    if missing:
        parser.error("Set " + ", ".join(missing))
    try:
        targets = model_targets(os.environ)
        backups = model_targets(os.environ, fallback=True)
        caps = output_limits(os.environ, args.max_output_tokens)
    except ValueError as exc:
        parser.error(str(exc))
    return args, limits, targets, caps, backups


HINTS = {
    "authentication": "Check the credentials and service permissions.",
    "missing_executable": "Install Node.js 22.18+ with npm and npx on PATH.",
    "invalid_request": "Check the selected model, tool support and request schema.",
    "no_evidence": "No task produced a source-validated finding. Review task errors.",
    "invalid_citations": "The report contained missing or unknown source numbers.",
    "timeout": "A request or plan review timed out.",
    "time_limit": "The session reached its time limit.",
    "empty_response": "The model returned no usable text.",
    "reasoning_only": "No final answer followed reasoning. Raise the role token limit or choose an instruct model.",
    "output_limit": "The response was truncated. Check the role token limit and --max-output-tokens.",
    "final_tool_request": "The model requested a tool instead of returning its final answer.",
}


def progress(event: dict, limits: Limits):
    """Render safe stage metadata immediately. Never print prompts or provider bodies."""
    stage, status = event["stage"], event["status"]
    task = event.get("task_id")
    label = f"{task} " if task else ""
    names = {
        "planner": "Planning web research",
        "splitter": "Splitting approved plan",
        "mcp": "Connecting to Firecrawl",
        "task": "Research task",
        "researcher": "Researcher",
        "coordinator": "Checking evidence gaps",
        "firecrawl_search": "Searching the web",
        "firecrawl_scrape": "Reading a page",
        "synthesis": "Writing cited report",
        "session": "Session",
    }
    if status == "fallback":
        message = f"{stage} switching to configured fallback: {event['model']}"
    elif status == "final_turn":
        message = "Final researcher turn (tools disabled)"
    elif status == "recovered":
        message = f"Recovered {event['excerpts']} source-linked excerpts"
    elif status == "adjusted":
        message = "Adjusted plan to the available web budget"
    elif stage == "decision":
        message = "Coordinator: " + ("request more research" if status == "more" else "finish")
    elif status in ("error", "failed", "stopped", "retry"):
        message = f"{stage} {status}: {event.get('error')}"
    elif status == "cache_hit":
        message = f"{stage}: cache hit"
    elif stage in names and status == "started":
        message = names[stage]
    elif stage == "task" and status == "completed":
        message = "Finding validated"
    elif stage == "session":
        message = f"Session {status} in {event['duration_ms'] / 1000:.1f}s"
    else:
        return
    counts = (
        f"models {event['model_calls']}/{limits.model_calls}, "
        f"tools {event['tool_calls']}/{limits.tool_calls}"
    )
    print(f"[{counts}] {label}{message}", file=sys.stderr, flush=True)


def main(argv=None):
    args, limits, targets, caps, backups = arguments(argv)
    model = hf_model(os.environ["HF_TOKEN"].strip(), targets, limits.call_timeout, caps, backups)
    tools = partial(firecrawl, os.environ["FIRECRAWL_API_KEY"].strip(), limits.call_timeout)
    try:
        files = SessionFiles(args.runs_dir)
        print(f"Session: {files.directory}", flush=True)

        def emit(event):
            files.record(event)
            progress(event, limits)

        result = asyncio.run(
            run_session(
                args.topic,
                model,
                tools,
                auto_approve if args.yes else approve,
                limits=limits,
                session_id=files.id,
                emit=emit,
            )
        )
        if result.status == "rejected":
            print("Plan rejected. No research tools used.")
            return 0
        if not result.report:
            hint = HINTS.get(result.reason, "Review the session events for the failing stage.")
            print(f"Research failed: {result.reason}. {hint}", file=sys.stderr)
            return 1
        files.save(result.report, args.output)
        print(f"Saved {result.status} report to {files.report} and {args.output}")
        return 0
    except OSError as exc:
        print(f"Unable to write session files or export: {exc.strerror}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Research interrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
