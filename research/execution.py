"""Sequential task executor. A batch is the future bounded-worker boundary."""

import asyncio
from functools import partial
from time import monotonic

from .contracts import Task
from .evidence import recover_excerpts, source_details
from .providers import research_question
from .runtime import Runtime, Stop, error_code


async def execute_batch(runtime: Runtime, send, questions: list[str]):
    session = runtime.session
    for question in questions:
        if len(session.tasks) >= runtime.limits.total_tasks:
            raise Stop("task_limit")
        # Evidence requires at least a tool turn and a final answer.
        if runtime.remaining() <= runtime.answer_window:
            raise Stop("time_limit")
        runtime.check(models=2, tools=1)
        task = Task(f"t{len(session.tasks) + 1}", question)
        session.tasks.append(task)
        await execute_task(runtime, send, task)


async def execute_task(runtime: Runtime, send, task: Task):
    started = monotonic()
    runtime.event("task", "started", task_id=task.id, round=runtime.session.rounds)
    chat = partial(runtime.chat, "researcher", task_id=task.id)
    dispatch = partial(runtime.tool, send, task_id=task.id)
    observations = []
    try:
        task.finding = await research_question(
            chat,
            dispatch,
            runtime.limits.agent_steps,
            task.question,
            prior_hosts=sorted(
                {
                    url.host
                    for prior in runtime.session.tasks
                    if prior.finding
                    for url in prior.finding.sources
                }
            )[:12],
            budget=runtime.budget,
            observations=observations,
        )
    except (Stop, ValueError, TypeError, KeyError, asyncio.CancelledError) as exc:
        cancelled = isinstance(exc, asyncio.CancelledError)
        code = "time_limit" if cancelled else error_code(exc)
        if code in {
            "time_limit",
            "tool_limit",
            "model_limit",
            "step_limit",
            "final_tool_request",
            "invalid_final_response",
            "timeout",
            "output_limit",
            "reasoning_only",
        }:
            task.recovered = recover_excerpts(observations)
            if task.recovered:
                runtime.event(
                    "task",
                    "recovered",
                    task_id=task.id,
                    error=code,
                    excerpts=len(task.recovered),
                    started=started,
                )
        if cancelled:
            raise
        task.error = code
        if not task.recovered:
            runtime.event("task", "failed", task_id=task.id, error=task.error, started=started)
        if task.error in {"model_limit", "tool_limit", "time_limit", "authentication"}:
            raise Stop(task.error) from None
    else:
        runtime.event("task", "completed", task_id=task.id, started=started)
    finally:
        findings = [task.finding] if task.finding else task.recovered
        if findings:
            for url, fields in source_details(observations, findings).items():
                runtime.session.metadata.setdefault(url, {}).update(fields)
