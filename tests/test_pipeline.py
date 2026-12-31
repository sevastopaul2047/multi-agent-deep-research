import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

from mcp import McpError
from mcp.types import ErrorData

from research.pipeline import run_session
from research.providers import Call, Reply
from research.runtime import Limits

URL = "https://example.org/study"
PLAN = Reply("Review primary sources")
FINISH = Reply('{"action":"finish","tasks":[]}')
REPORT = Reply("Supported [1]")


def split(*tasks):
    return Reply(json.dumps({"tasks": tasks}))


def more(*tasks):
    return Reply(json.dumps({"action": "more", "tasks": tasks}))


def study(query="science", summary="sample"):
    return [
        Reply(calls=[Call("firecrawl_search", {"query": query}, "c1")]),
        Reply(json.dumps({"summary": summary, "sources": [URL]})),
    ]


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def session(self, responses, *, approval="Review primary sources", send=None, **limits):
        self.model = AsyncMock(side_effect=responses)
        self.approve = AsyncMock(return_value=approval)
        self.send = send or AsyncMock(return_value=URL)
        self.opened = False

        @asynccontextmanager
        async def tools():
            self.opened = True
            yield self.send

        self.events = []
        return await run_session(
            "topic",
            self.model,
            tools,
            self.approve,
            limits=Limits(**limits),
            emit=self.events.append,
        )

    def roles(self):
        return [c.args[0] for c in self.model.await_args_list]

    async def test_edit_follow_up_and_preserve_earlier_evidence(self):
        result = await self.session(
            [
                PLAN,
                split("A?"),
                *study(summary="first"),
                more(" a ", "B", " b? "),
                *study("other", "second"),
                FINISH,
                REPORT,
            ],
            approval="Revised scope",
        )
        self.assertEqual(result.status, "complete")
        self.assertEqual(result.rounds, 1)
        self.assertEqual([t.question for t in result.tasks], ["A?", "B"])
        self.approve.assert_awaited_once_with(PLAN.text)
        self.assertEqual(
            self.roles(),
            [
                "planner",
                "splitter",
                "researcher",
                "researcher",
                "coordinator",
                "researcher",
                "researcher",
                "coordinator",
                "synthesis",
            ],
        )
        prompts = [c.args[1][0]["content"] for c in self.model.await_args_list]
        self.assertIn("Revised scope", prompts[1])
        self.assertIn("first", prompts[4])
        self.assertIn("first", prompts[-1])
        self.assertIn("second", prompts[-1])
        self.assertEqual(result.report.count(URL), 1)

    async def test_rejection_never_opens_mcp(self):
        result = await self.session([PLAN], approval=None)
        self.assertEqual(result.status, "rejected")
        self.assertIsNone(result.report)
        self.assertFalse(self.opened)
        self.assertEqual(self.roles(), ["planner"])

    async def test_invalid_plan_or_edit_fails_closed(self):
        for plan, edit in [(Reply("  "), "ok"), (PLAN, " ")]:
            result = await self.session([plan], approval=edit)
            self.assertEqual(result.status, "failed")
            self.assertFalse(self.opened)

    async def test_initial_cap_and_one_split_format_correction(self):
        result = await self.session(
            [PLAN, Reply("bad"), split("a", "b"), *study(), REPORT],
            initial_tasks=1,
            additional_rounds=0,
        )
        self.assertEqual(len(result.tasks), 1)
        self.assertEqual(self.roles().count("splitter"), 2)
        self.assertNotIn("coordinator", self.roles())
        self.assertIn(URL, result.report)

    async def test_duplicate_only_or_invalid_coordinator_cannot_loop(self):
        for decision in [
            more("  A? "),
            more(),
            Reply('{"action":"finish","tasks":["x"]}'),
            Reply('{"action":"more","tasks":[" "]}'),
            Reply("bad"),
        ]:
            result = await self.session([PLAN, split("a"), *study(), decision, REPORT])
            self.assertEqual(result.status, "partial")
            self.assertEqual(len(result.tasks), 1)
            self.assertIn("Partial report", result.report)
            self.assertEqual(self.roles().count("coordinator"), 1)

    async def test_total_and_round_limits(self):
        for settings in [{"total_tasks": 2}, {"additional_rounds": 1}]:
            result = await self.session(
                [
                    PLAN,
                    split("a"),
                    *study(),
                    more("b"),
                    *study("b"),
                    more("c"),
                    REPORT,
                ],
                **settings,
            )
            self.assertEqual(len(result.tasks), 2)
            self.assertEqual(result.status, "partial")
            self.assertEqual(self.roles()[-1], "synthesis")

    async def test_model_reserve_and_tool_cap(self):
        for settings in [{"model_calls": 5}, {"tool_calls": 1}]:
            result = await self.session([PLAN, split("a", "b"), *study(), REPORT], **settings)
            self.assertEqual(result.status, "partial")
            self.assertEqual(
                self.roles(), ["planner", "splitter", "researcher", "researcher", "synthesis"]
            )
            self.send.assert_awaited_once()

    async def test_exhausted_steps_no_fallback_and_no_unsourced_report(self):
        result = await self.session([PLAN, split("a"), study()[0]], agent_steps=1)
        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.report)
        self.assertTrue(result.tasks[0].error)
        self.assertEqual(self.roles().count("researcher"), 1)

    async def test_transient_retry_counts_and_permanent_error_does_not_retry(self):
        send = AsyncMock(
            side_effect=[ConnectionError(), URL, McpError(ErrorData(code=-32602, message="bad"))]
        )
        result = await self.session(
            [TimeoutError(), PLAN, split("a", "b"), *study(), study("b")[0], FINISH, REPORT],
            send=send,
        )
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.tasks[1].error, "invalid_request")
        self.assertEqual(send.await_count, 3)
        self.assertEqual(self.roles().count("planner"), 2)
        self.assertIn(URL, result.report)
        self.assertEqual(sum(e["status"] == "retry" for e in self.events), 2)

    async def test_tool_retry_cannot_overrun_budget(self):
        result = await self.session(
            [PLAN, split("a"), study()[0]], send=AsyncMock(side_effect=TimeoutError()), tool_calls=1
        )
        self.send.assert_awaited_once()
        self.assertEqual(result.status, "failed")

    async def test_auth_failure_stops_more_research(self):
        send = AsyncMock(side_effect=McpError(ErrorData(code=401, message="secret")))
        result = await self.session([PLAN, split("a", "b"), study()[0]], send=send)
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.tasks[0].error, "authentication")
        self.send.assert_awaited_once()
        self.assertNotIn("secret", str(self.events))

    async def test_overall_timeout_preserves_synthesis_window(self):
        async def blocked(*args):
            await asyncio.Event().wait()

        send = AsyncMock(side_effect=blocked)
        replies = iter([PLAN, split("a", "b"), *study(), study("b")[0], REPORT])

        async def fetch(name, payload):
            return URL if payload["query"] == "science" else await send()

        async with asyncio.timeout(2):
            result = await self.session(replies, send=fetch, seconds=0.2)
        self.assertEqual(result.status, "partial")
        self.assertIn(URL, result.report)
        self.assertEqual(self.roles()[-1], "synthesis")

    async def test_unknown_citation_rejected(self):
        result = await self.session([PLAN, split("a"), *study(), FINISH, Reply("fake [9]")])
        self.assertEqual(result.status, "failed")
        self.assertIsNone(result.report)
