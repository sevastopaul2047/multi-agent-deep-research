"""Validated model outputs and provider-independent session data."""

import re
import unicodedata
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    HttpUrl,
    StringConstraints,
    field_validator,
    model_validator,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def question_key(question: str) -> str:
    normalized = unicodedata.normalize("NFKC", question).casefold()
    return " ".join(normalized.split()).rstrip(" ?!.")


class Tasks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tasks: list[Text] = Field(min_length=1)

    @field_validator("tasks")
    @classmethod
    def distinct_questions(cls, tasks):
        keys = {question_key(q) for q in tasks}
        if "" in keys or len(keys) != len(tasks):
            raise ValueError("Expected distinct, nonempty research questions")
        return tasks


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["finish", "more"]
    tasks: list[Text]
    coverage: Literal["sufficient", "limited", "unassessed"] = "unassessed"
    gaps: list[Text] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def consistent(self):
        if (self.action == "more") != bool(self.tasks):
            raise ValueError("Only more decisions may contain questions")
        return self


class Finding(BaseModel):
    summary: Text
    sources: list[HttpUrl] = Field(min_length=1)


def parse_json(schema, value):
    if isinstance(value, str):
        value = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", value.strip())
        return schema.model_validate_json(value)
    return schema.model_validate(value)


@dataclass
class Call:
    name: str
    arguments: dict | str
    id: str


@dataclass
class Reply:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    input_tokens: int | None = None
    output_tokens: int | None = None
    model: str | None = None
    max_tokens: int | None = None
    finish_reason: str | None = None
    reasoning_only: bool = False

    def __post_init__(self):
        # Some chat providers put private reasoning inline rather than in a
        # separate field. Never treat it as a plan, evidence or report text.
        text = self.text or ""
        if re.search(r"</?(?:think|reasoning)\b", text, re.I):
            text = re.split(r"</(?:think|reasoning)\s*>", text, flags=re.I)[-1]
            text = re.split(r"<(?:think|reasoning)\b", text, flags=re.I)[0].strip()
            self.reasoning_only = not text and not self.calls
        self.text = text


Model = Callable[[str, list[dict], list[dict] | None], Awaitable[Reply]]


@dataclass
class RoutedModel:
    primary: Model
    alternate: Model
    targets: dict[str, str]
    fallbacks: dict[str, str]

    async def __call__(self, role, messages, tools):
        return await self.primary(role, messages, tools)


Send = Callable[[str, dict], Awaitable[str]]
Tools = Callable[[], AbstractAsyncContextManager[Send]]
Approve = Callable[[str], Awaitable[str | None]]


@dataclass
class Task:
    id: str
    question: str
    finding: Finding | None = None
    error: str | None = None
    recovered: list[Finding] = field(default_factory=list)


@dataclass
class Session:
    id: str
    topic: str
    plan: str = ""
    tasks: list[Task] = field(default_factory=list)
    rounds: int = 0
    status: str = "running"
    reason: str | None = None
    report: str | None = None
    model_calls: int = 0
    tool_calls: int = 0
    coverage: str = "unassessed"
    gaps: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)
