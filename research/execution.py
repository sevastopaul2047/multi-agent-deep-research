"""Sequential task executor. A batch is the future bounded-worker boundary."""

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
        started = monotonic()
        runtime.event("task", "started", task_id=task.id, round=session.rounds)

        async def chat(messages, schemas):
            return await runtime.chat("researcher", messages, schemas, task.id)

        async def dispatch(name, payload):
            return await runtime.invoke(
                name, lambda: send(name, payload), task_id=task.id, tool=True
            )

        try:
            task.finding = await research_question(
                chat, dispatch, runtime.limits.agent_steps, question
            )
        except Exception as exc:
            task.error = error_code(exc)
            runtime.event("task", "failed", task_id=task.id, error=task.error, started=started)
            if task.error in {"model_limit", "tool_limit", "time_limit", "authentication"}:
                raise Stop(task.error) from None
        else:
            runtime.event("task", "completed", task_id=task.id, started=started)
