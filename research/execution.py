"""Sequential task executor. A batch is the future bounded-worker boundary."""

from functools import partial
from time import monotonic

from .contracts import Task
from .providers import research_question
from .runtime import Runtime, Stop, error_code


async def execute_batch(runtime: Runtime, send, questions: list[str]):
    session = runtime.session
    for question in questions:
        if len(session.tasks) >= runtime.limits.total_tasks:
            raise Stop("task_limit")
        # Evidence requires at least a tool turn and a final answer.
        runtime.check(models=2, tools=1)
        task = Task(f"t{len(session.tasks) + 1}", question)
        session.tasks.append(task)
        await execute_task(runtime, send, task)


async def execute_task(runtime: Runtime, send, task: Task):
    started = monotonic()
    runtime.event("task", "started", task_id=task.id, round=runtime.session.rounds)
    chat = partial(runtime.chat, "researcher", task_id=task.id)
    dispatch = partial(runtime.tool, send, task_id=task.id)
    try:
        task.finding = await research_question(
            chat, dispatch, runtime.limits.agent_steps, task.question
        )
    except (Stop, ValueError, TypeError, KeyError) as exc:
        task.error = error_code(exc)
        runtime.event("task", "failed", task_id=task.id, error=task.error, started=started)
        if task.error in {"model_limit", "tool_limit", "time_limit", "authentication"}:
            raise Stop(task.error) from None
    else:
        runtime.event("task", "completed", task_id=task.id, started=started)
