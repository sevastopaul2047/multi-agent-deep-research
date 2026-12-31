"""Single-loop HTTP session ownership. Research decisions stay inside research/."""

import asyncio
import re
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic

from fastapi import HTTPException

from research.contracts import Session
from research.execution import execute_batch
from research.output import SessionFiles
from research.pipeline import run_session
from research.runtime import Limits

TERMINAL = {"completed", "partially_completed", "rejected", "failed", "cancelled"}
STATES = {
    "complete": "completed",
    "partial": "partially_completed",
    "failed": "failed",
    "rejected": "rejected",
}
STAGES = {
    "splitter": "researching",
    "task": "researching",
    "coordinator": "reviewing_evidence",
    "synthesis": "synthesizing",
}


@dataclass
class Job:
    files: SessionFiles
    topic: str
    mode: str
    limits: Limits
    started: float = field(default_factory=monotonic)
    ended: float | None = None
    state: str = "planning"
    plan: str | None = None
    error: str | None = None
    result: Session | None = None
    events: list[dict] = field(default_factory=list)
    review: asyncio.Future | None = None
    task: asyncio.Task | None = None

    def emit(self, event):
        if event["status"] == "started" and event["stage"] in STAGES:
            self.state = STAGES[event["stage"]]
        self.events.append(event)
        self.files.record(event)

    async def approve(self, plan):
        self.plan = plan
        self.review = asyncio.get_running_loop().create_future()
        self.state = "awaiting_approval"
        return await self.review

    async def batch(self, runtime, send, questions):
        # The in-memory view includes questions. Never add them to persisted logs.
        self.result = runtime.session
        await execute_batch(runtime, send, questions)

    async def run(self, model, tools):
        try:
            self.result = await run_session(
                self.topic,
                model,
                tools,
                self.approve,
                limits=self.limits,
                emit=self.emit,
                session_id=self.files.id,
                batch=self.batch,
            )
            if self.result.report:
                self.files.report.write_text(self.result.report, encoding="utf-8")
            self.state = STATES[self.result.status]
            self.error = self.result.reason
        except asyncio.CancelledError:
            self.state = "cancelled"
            raise
        except Exception:
            # No upstream exception bodies, headers or credentials in the API.
            self.state, self.error = "failed", "session_error"
        finally:
            self.ended = monotonic()

    async def cancel(self):
        if self.task and not self.task.done():
            if not self.task.cancelling():
                self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            # Cancellation can arrive before the coroutine first executes.
            if self.ended is None:
                self.state, self.ended = "cancelled", monotonic()

    def view(self):
        last = self.events[-1] if self.events else {}
        tasks = []
        for t in self.result.tasks if self.result else []:
            status = (
                "completed"
                if t.finding
                else "recovered"
                if t.recovered
                else "failed"
                if t.error
                else "active"
            )
            if status == "active" and self.state in TERMINAL:
                status = self.state
            tasks.append({"id": t.id, "question": t.question, "status": status, "error": t.error})
        return {
            "id": self.files.id,
            "topic": self.topic,
            "mode": self.mode,
            "state": self.state,
            "plan": self.plan,
            "error": self.error,
            "tasks": tasks,
            "limits": self.limits.model_dump(),
            "elapsed": round((self.ended or monotonic()) - self.started, 2),
            "model_calls": last.get("model_calls", 0),
            "tool_calls": last.get("tool_calls", 0),
            "rounds": self.result.rounds if self.result else 0,
            "event_count": len(self.events),
        }


class Registry:
    def __init__(self, root: Path, keep: int):
        self.root = root
        self.keep = keep
        self.jobs: dict[str, Job] = {}
        self.starts = deque()
        # Bound the dedicated archive across restarts. Never prune CLI sessions
        # or unrelated directories. Only remove files owned by the web adapter.
        self.archives = deque(
            sorted(
                (
                    p
                    for p in root.glob("*")
                    if re.fullmatch("[0-9a-f]{32}", p.name)
                    and not p.is_symlink()
                    and (p / ".web-session").is_file()
                ),
                key=lambda p: p.stat().st_mtime,
            )
        )
        self.prune(keep)

    def prune(self, size):
        while len(self.archives) > size:
            folder = self.archives[0]
            if not folder.is_symlink():
                for name in ("events.jsonl", "report.md", ".web-session"):
                    (folder / name).unlink(missing_ok=True)
                if folder.exists() and not any(folder.iterdir()):
                    folder.rmdir()
            self.jobs.pop(folder.name, None)
            self.archives.popleft()

    def get(self, sid: str):
        if sid not in self.jobs:
            raise HTTPException(404, "Session not found or expired.")
        return self.jobs[sid]

    def start(self, spec, providers):
        # No await between admission and assignment: one event loop, one slot.
        if any(job.state not in TERMINAL for job in self.jobs.values()):
            raise HTTPException(409, "A session is already running.")
        now = monotonic()
        while self.starts and self.starts[0] < now - 60:
            self.starts.popleft()
        if len(self.starts) >= 10:
            raise HTTPException(429, "Too many starts. Wait a minute.")
        self.starts.append(now)
        try:
            self.prune(self.keep - 1)
            files = SessionFiles(self.root)
            (files.directory / ".web-session").touch()
            self.archives.append(files.directory)
        except OSError:
            raise HTTPException(503, "Session archive unavailable.") from None
        job = Job(files, spec.topic, spec.mode, spec.limits)
        self.jobs[files.id] = job
        job.task = asyncio.create_task(job.run(*providers), name=files.id)
        return job

    async def close(self):
        for job in list(self.jobs.values()):
            await job.cancel()
