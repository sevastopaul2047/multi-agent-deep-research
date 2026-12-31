"""One dispatch boundary for accounting, timeout, retry and telemetry."""

import asyncio
import json
from collections.abc import MutableMapping
from dataclasses import dataclass
from datetime import UTC, datetime
from time import monotonic

import httpx
from mcp import McpError
from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, PositiveInt

from .contracts import Reply, RoutedModel, Session
from .telemetry import SessionEvents


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)
    initial_tasks: PositiveInt = 3
    total_tasks: PositiveInt = 6
    additional_rounds: int = Field(default=2, ge=0)
    agent_steps: PositiveInt = 5
    model_calls: PositiveInt = 40
    tool_calls: PositiveInt = 20
    seconds: PositiveFloat = 600.0
    call_timeout: PositiveFloat = 45.0


@dataclass(frozen=True)
class Budget:
    """A prompt snapshot, never an authorization to dispatch."""

    models: int  # excludes the protected synthesis call
    tools: int
    seconds: float  # excludes the synthesis window
    steps: int
    tasks: int
    rounds: int
    answer_window: float

    def describe(self) -> str:
        return (
            f"Remaining budget before synthesis: {self.models} model calls, "
            f"{self.tools} web tool calls, {self.seconds:.1f} seconds of work; "
            f"{self.tasks} unstarted tasks, {self.rounds} additional rounds. "
            f"Each researcher has at most {self.steps} turns including its final answer."
        )

    def tool_turns(self, turns_left: int) -> int:
        if self.seconds <= self.answer_window:
            return 0
        return max(0, min(self.tools, turns_left - 1, self.models - 1))


class Stop(Exception):
    """A controlled stop with a safe, application-defined reason."""


def error_code(exc: Exception) -> str:
    if isinstance(exc, Stop):
        return str(exc)
    if isinstance(exc, BaseExceptionGroup):
        return error_code(exc.exceptions[0])
    status = getattr(getattr(exc, "response", exc), "status_code", None)
    if isinstance(exc, McpError):
        status = exc.error.code
    if status in (401, 403):
        return "authentication"
    if status in (400, 404, 422, -32602, -32601):
        return "invalid_request"
    if status == 429:
        return "rate_limited"
    if status == 408 or isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if status in (500, 502, 503, 504) or isinstance(exc, (ConnectionError, httpx.NetworkError)):
        return "connection"
    if isinstance(exc, ValueError):
        return "invalid_data"
    if isinstance(exc, FileNotFoundError):
        return "missing_executable"
    return "provider_error"


class Runtime:
    def __init__(
        self, session: Session, limits: Limits, model, emit, cache: MutableMapping[str, str] | None
    ):
        self.session = session
        self.limits = limits
        self.cache = {} if cache is None else cache
        self.model = model
        self.emit = SessionEvents(emit)
        self.started = monotonic()
        self.deadline = self.started + limits.seconds
        self.work_deadline = self.deadline - min(limits.call_timeout, limits.seconds / 4)

        self.answer_window = min(limits.call_timeout, (self.work_deadline - self.started) / 4)

    def budget(self) -> Budget:
        limits, session = self.limits, self.session
        return Budget(
            max(0, limits.model_calls - session.model_calls - 1),
            limits.tool_calls - session.tool_calls,
            max(0, self.work_deadline - monotonic()),
            limits.agent_steps,
            limits.total_tasks - len(session.tasks),
            limits.additional_rounds - session.rounds,
            self.answer_window,
        )

    def event(self, stage, status, *, task_id=None, started=None, **fields):
        duration = monotonic() - (started if started is not None else self.started)
        fields.setdefault("model_calls", self.session.model_calls)
        fields.setdefault("tool_calls", self.session.tool_calls)
        self.emit(
            dict(
                time=datetime.now(UTC).isoformat(),
                session_id=self.session.id,
                task_id=task_id,
                stage=stage,
                status=status,
                duration_ms=round(duration * 1000, 2),
                **fields,
            )
        )

    def remaining(self, final=False):
        seconds = (self.deadline if final else self.work_deadline) - monotonic()
        if seconds <= 0:
            raise Stop("time_limit")
        return seconds

    def check(self, *, models=0, tools=0, final=False):
        self.remaining(final)
        reserve = 0 if final else 1
        if self.session.model_calls + models + reserve > self.limits.model_calls:
            raise Stop("model_limit")
        if self.session.tool_calls + tools > self.limits.tool_calls:
            raise Stop("tool_limit")

    async def invoke(
        self,
        stage,
        operation,
        *,
        task_id=None,
        tool=False,
        keep_answer=False,
        model_name=None,
        alternate=None,
    ):
        final = stage == "synthesis"
        kind = "tool" if tool else "model"
        required = int(not tool) + int(keep_answer)

        def available():
            self.check(models=required, tools=int(tool), final=final)
            window = self.remaining(final) - (self.answer_window if keep_answer else 0)
            if window <= 0:
                self.session.reason = "time_limit"
                raise Stop("time_limit")
            return window

        for attempt in (1, 2):
            window = available()
            can_retry = (
                self.session.model_calls + required + int(not final) < self.limits.model_calls
            )
            # On a tight deadline, leave time for an explicitly selected alternate.
            if alternate and attempt == 1 and can_retry and window > 1:
                window = (window - 0.25) / 2
            timeout = min(window, self.limits.call_timeout)
            if attempt == 2 and alternate:
                model_name, operation = alternate
                self.event(stage, "fallback", task_id=task_id, model=model_name)
            if tool:
                self.session.tool_calls += 1
            else:
                self.session.model_calls += 1
            started = monotonic()
            fields = {"task_id": task_id, "kind": kind, "attempt": attempt, "started": started}
            if model_name:
                fields.update(model=model_name, timeout_seconds=round(timeout, 2))
            self.event(stage, "started", **fields)
            try:
                async with asyncio.timeout(timeout):
                    value = await operation()
            except Exception as exc:
                code = error_code(exc)
                retry = attempt == 1 and code in {"timeout", "rate_limited", "connection"}
                self.event(stage, "error", error=code, **fields)
                if not retry:
                    raise Stop(code) from None
                delay = min(0.25, available())
                self.event(stage, "retry", error=code, **fields)
                await asyncio.sleep(delay)
                continue
            if isinstance(value, Reply):
                fields.update(
                    input_tokens=value.input_tokens,
                    output_tokens=value.output_tokens,
                    model=value.model,
                    max_tokens=value.max_tokens,
                )
                if value.finish_reason in ("length", "max_tokens") or value.reasoning_only:
                    code = (
                        "output_limit"
                        if value.finish_reason in ("length", "max_tokens")
                        else "reasoning_only"
                    )
                    self.event(stage, "error", error=code, **fields)
                    raise Stop(code)
            self.event(stage, "completed", **fields)
            return value

    async def tool(self, send, name, payload, task_id):
        # Only validated, canonical wire arguments reach this boundary.
        key = json.dumps([name, payload], sort_keys=True)
        self.remaining()
        if key in self.cache:
            self.event(name, "cache_hit", task_id=task_id)
            return self.cache[key]
        result = await self.invoke(
            name, lambda: send(name, payload), task_id=task_id, tool=True, keep_answer=True
        )
        if not isinstance(result, str) or not result.strip():
            raise Stop("empty_tool_result")
        self.cache[key] = result
        return result

    async def chat(self, role, messages, tools=None, task_id=None) -> Reply:
        if role == "researcher" and tools is None:
            self.event(role, "final_turn", task_id=task_id)
        alternate = None
        model_name = None
        if isinstance(self.model, RoutedModel):
            model_name = self.model.targets[role]
            if role in self.model.fallbacks:
                alternate = (
                    self.model.fallbacks[role],
                    lambda: self.model.alternate(role, messages, tools),
                )
        return await self.invoke(
            role,
            lambda: self.model(role, messages, tools),
            task_id=task_id,
            keep_answer=role == "researcher" and tools is not None,
            model_name=model_name,
            alternate=alternate,
        )

    async def text(self, role, prompt) -> str:
        answer = await self.chat(role, [{"role": "user", "content": prompt}])
        if answer.calls or not answer.text.strip():
            raise Stop("empty_response")
        return answer.text.strip()
