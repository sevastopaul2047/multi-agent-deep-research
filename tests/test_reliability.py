"""Offline regressions for the four-turn, three-tool canopy session."""

import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

from research.contracts import Call, Reply
from research.pipeline import run_session
from research.runtime import Limits

TOPIC = "How do cities measure urban tree canopy?"
A = "https://city.example.org/assessment"
B = "https://city.example.org/method"
LIVE = dict(
    initial_tasks=1,
    total_tasks=1,
    additional_rounds=0,
    agent_steps=4,
    model_calls=8,
    tool_calls=3,
    seconds=420,
    call_timeout=90,
)
PLAN = Reply("Search municipal canopy assessments and review published methods.")
SPLIT = Reply(json.dumps({"tasks": [TOPIC]}))
SEARCH = Reply(calls=[Call("firecrawl_search", {"query": "canopy"}, "first")])
SCRAPE_A = Reply(calls=[Call("firecrawl_scrape", {"url": A}, "second")])
SCRAPE_B = Reply(calls=[Call("firecrawl_scrape", {"url": B}, "third")])
EXTRA = Reply(calls=[Call("firecrawl_search", {"query": "more cities"}, "fourth")])
FINDING = Reply(json.dumps({"summary": "City uses aerial imagery.", "sources": [A]}))
REPORT = Reply("The city uses aerial imagery [1].")
OBSERVATIONS = [
    json.dumps(
        {
            "data": {
                "web": [{"url": A, "description": "City measures canopy from imagery."}, {"url": B}]
            }
        }
    ),
    json.dumps(
        {
            "markdown": "Aerial imagery is classified into canopy and other land.",
            "metadata": {"sourceURL": A},
        }
    ),
    json.dumps(
        {
            "data": {
                "markdown": "The city checks classifications against field observations.",
                "url": B,
            }
        }
    ),
]


class ReliabilityTests(unittest.IsolatedAsyncioTestCase):
    async def simulate(self, responses, observations=OBSERVATIONS, **overrides):
        self.events = []
        self.model = AsyncMock(side_effect=responses)
        self.send = AsyncMock(side_effect=observations)
        self.approve = AsyncMock(side_effect=lambda plan: plan)

        @asynccontextmanager
        async def tools():
            yield self.send

        result = await run_session(
            TOPIC,
            self.model,
            tools,
            self.approve,
            limits=Limits(**(LIVE | overrides)),
            emit=self.events.append,
        )
        self.turns = [c.args for c in self.model.await_args_list if c.args[0] == "researcher"]
        return result

    async def test_live_sequence_fourth_tool_request_recovered_without_dispatch(self):
        result = await self.simulate([PLAN, SPLIT, SEARCH, SCRAPE_A, SCRAPE_B, EXTRA, REPORT])
        self.assertEqual(result.status, "partial")
        self.assertIn("Partial report", result.report)
        self.assertEqual((result.model_calls, result.tool_calls), (7, 3))
        self.assertEqual(
            [c.args[0] for c in self.send.await_args_list],
            ["firecrawl_search", "firecrawl_scrape", "firecrawl_scrape"],
        )
        self.assertEqual(len(self.turns), 4)
        self.assertIsNone(self.turns[-1][2])
        self.assertTrue(all(t[2] for t in self.turns[:-1]))
        self.assertEqual(self.model.await_args.args[0], "synthesis")
        synthesis = self.model.await_args.args[1][0]["content"]
        self.assertIn("Aerial imagery is classified", synthesis)
        self.assertIn("checks classifications", synthesis)
        self.assertNotIn("more cities", synthesis)
        self.assertIn(A, result.report)
        self.assertTrue(any(e["status"] == "recovered" for e in self.events))

    async def test_live_sequence_final_answer_sees_all_observations_but_no_tools(self):
        result = await self.simulate([PLAN, SPLIT, SEARCH, SCRAPE_A, SCRAPE_B, FINDING, REPORT])
        self.assertEqual(result.status, "complete")
        self.assertEqual((result.model_calls, result.tool_calls), (7, 3))
        role, messages, schemas = self.turns[-1]
        self.assertIsNone(schemas)
        self.assertEqual([m["content"] for m in messages if m["role"] == "tool"], OBSERVATIONS)
        self.assertIn("final", messages[0]["content"].lower())
        self.assertIn("0", messages[0]["content"])
        self.assertNotIn(B, result.report)

    async def test_independent_step_tool_model_limits_force_the_answer_turn(self):
        for settings in [{"agent_steps": 2}, {"tool_calls": 1}, {"model_calls": 5}]:
            with self.subTest(**settings):
                result = await self.simulate([PLAN, SPLIT, SEARCH, FINDING, REPORT], **settings)
                self.assertIsNone(self.turns[-1][2])
                self.assertEqual(
                    (result.status, result.model_calls, result.tool_calls), ("complete", 5, 1)
                )

    async def test_recovery_must_not_pair_unrelated_urls_or_invent_text(self):
        for response in [
            A,
            json.dumps({"url": A, "title": "Only a title"}),
            json.dumps({"web": [{"url": A}, {"description": "unlinked"}]}),
            json.dumps({"url": "file:///tmp/private", "markdown": "not web evidence"}),
        ]:
            result = await self.simulate([PLAN, SPLIT, SEARCH, EXTRA], [response], tool_calls=1)
            self.assertIsNone(result.report)
            self.assertEqual(result.model_calls, 4)
            self.assertNotIn("synthesis", [c.args[0] for c in self.model.await_args_list])

    async def test_recovered_report_still_rejects_invented_citation(self):
        result = await self.simulate(
            [PLAN, SPLIT, SEARCH, EXTRA, Reply("Invented [99]")], tool_calls=1
        )
        self.assertEqual(result.reason, "invalid_citations")
        self.assertIsNone(result.report)

    async def test_forced_turn_cannot_cite_a_url_absent_from_results(self):
        invalid = Reply(
            json.dumps({"summary": "invented", "sources": ["https://unseen.example.org/"]})
        )
        result = await self.simulate([PLAN, SPLIT, SEARCH, invalid], tool_calls=1)
        self.assertIsNone(result.report)
        self.assertIsNone(result.tasks[0].finding)

    async def test_slow_second_tool_preserves_first_observation(self):
        async def slow(name, payload):
            if name == "firecrawl_search":
                return OBSERVATIONS[0]
            await asyncio.Event().wait()

        async with asyncio.timeout(2):
            result = await self.simulate(
                [PLAN, SPLIT, SEARCH, SCRAPE_A, FINDING, REPORT], slow, seconds=0.4
            )
        self.assertEqual(result.status, "partial")
        self.assertIn(A, result.report)
        self.assertEqual(self.send.await_count, 2)
