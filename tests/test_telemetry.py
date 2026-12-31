import asyncio
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

from research.contracts import Call, Reply
from research.pipeline import run_session
from research.runtime import Limits


class TelemetryTests(unittest.IsolatedAsyncioTestCase):
    async def test_summary_counts_actual_attempts_and_unknown_usage(self):
        events = []
        search = Reply(calls=[Call("firecrawl_search", {"query": "private"}, "id")])
        finding = Reply(
            '{"summary":"private","sources":["https://example.org/study"]}',
            input_tokens=11,
            output_tokens=4,
        )
        model = AsyncMock(
            side_effect=[
                Reply("Review sources"),
                Reply('{"tasks":["a","b","c"]}'),
                search,
                finding,
                search,
                finding,
                ValueError("private"),
                Reply("Result [1]"),
            ]
        )
        send = AsyncMock(side_effect=[ConnectionError("private"), "https://example.org/study"])

        @asynccontextmanager
        async def tools():
            yield send

        result = await run_session(
            "private",
            model,
            tools,
            AsyncMock(return_value="Review sources"),
            limits=Limits(additional_rounds=0),
            emit=events.append,
        )
        self.assertEqual(result.status, "partial")
        summary = events[-1]["summary"]
        self.assertEqual(summary["retries"], 1)
        self.assertEqual(summary["cache_hits"], 1)
        self.assertEqual(summary["cache_misses"], 1)
        self.assertEqual(summary["task_outcomes"]["t1"]["status"], "completed")
        self.assertEqual(summary["task_outcomes"]["t3"]["error"], "invalid_data")
        self.assertEqual(summary["usage_samples"], 2)
        self.assertEqual((summary["input_tokens"], summary["output_tokens"]), (22, 8))
        self.assertEqual(
            set(summary["stage_ms"]),
            {"planner", "splitter", "researcher", "firecrawl_search", "approval", "synthesis"},
        )
        self.assertNotIn("private", str(events))

    async def test_cancelled_approval_has_duration_not_fake_token_counts(self):
        events = []
        with self.assertRaises(asyncio.CancelledError):
            await run_session(
                "q",
                AsyncMock(return_value=Reply("Review sources")),
                None,
                AsyncMock(side_effect=asyncio.CancelledError()),
                emit=events.append,
            )
        self.assertEqual(events[-1]["status"], "cancelled")
        self.assertIsNone(events[-1]["summary"]["input_tokens"])
        self.assertIsNone(events[-1]["summary"]["output_tokens"])
        self.assertIn("approval", events[-1]["summary"]["stage_ms"])
