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

    async def test_proportional_web_plan_and_remaining_budgets(self):
        for draft in [
            "Contact city officials by phone, conduct surveys and file FOIA requests.",
            "Search 50 cities over 11 weeks. " * 50,
        ]:
            result = await self.simulate(
                [Reply(draft), SPLIT, SEARCH, SCRAPE_A, SCRAPE_B, FINDING, REPORT]
            )
            self.assertEqual(result.status, "complete")
            self.assertLess(len(result.plan.split()), 65)
            self.assertIn("search", result.plan.lower())
            self.assertIn("2", result.plan)
            self.assertNotIn("phone", result.plan)
            self.assertNotIn("weeks", result.plan)
            self.approve.assert_awaited_once_with(result.plan)
            for call in self.model.await_args_list[:2]:
                content = call.args[1][0]["content"]
                self.assertIn("3 web tool calls", content)
                self.assertIn("public web", content)
                self.assertIn("1 initial", content)
            for left, turn in zip([3, 2, 1, 0], self.turns, strict=True):
                self.assertIn(f"{left} more tool calls", turn[1][0]["content"])

    async def test_coordinator_sees_consumption_and_remaining_capacity(self):
        result = await self.simulate(
            [PLAN, SPLIT, SEARCH, FINDING, Reply('{"action":"finish","tasks":[]}'), REPORT],
            total_tasks=3,
            additional_rounds=1,
        )
        self.assertEqual(result.status, "complete")
        decision = self.model.await_args_list[-2].args[1][0]["content"]
        self.assertIn("2 web tool calls", decision)
        self.assertIn("3 model calls", decision)
        self.assertIn("up to 1 new", decision)
        self.assertIn("public web", decision)

    async def test_retry_cannot_take_last_researcher_call(self):
        result = await self.simulate(
            [PLAN, SPLIT, SEARCH, TimeoutError(), FINDING, REPORT], model_calls=6
        )
        self.assertIsNone(self.turns[-1][2])
        self.assertEqual(result.model_calls, 6)
        self.assertIn(A, result.report)

    async def test_malformed_or_truncated_final_output_never_becomes_evidence(self):
        for bad in [
            Reply("guessed answer"),
            Reply("guessed answer", finish_reason="length"),
            Reply("<think>guessed answer</think>"),
        ]:
            result = await self.simulate([PLAN, SPLIT, SEARCH, bad, REPORT], tool_calls=1)
            self.assertEqual(result.status, "partial")
            self.assertIsNone(result.tasks[0].finding)
            self.assertNotIn("guessed answer", self.model.await_args.args[1][0]["content"])
            self.assertIn(A, result.report)

    async def test_recovered_excerpts_cannot_bypass_synthesis_token_limit(self):
        result = await self.simulate(
            [PLAN, SPLIT, SEARCH, EXTRA, Reply("truncated [1]", finish_reason="length")],
            tool_calls=1,
        )
        self.assertEqual(result.reason, "output_limit")
        self.assertIsNone(result.report)


class CLIReplay(unittest.TestCase):
    def test_canopy_command_profile_and_tool_free_final_request(self):
        # Exercise the real CLI and HF request serialization without contacting a service.
        import io
        import os
        from contextlib import redirect_stderr, redirect_stdout
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch

        import httpx

        from research.__main__ import main

        model_id = "Qwen/Qwen3-235B-A22B-Instruct-2507"
        env = {
            "HF_TOKEN": "hf_" + "offline",
            "FIRECRAWL_API_KEY": "fixture",
            "HF_MODEL_ID": model_id,
            "HF_PROVIDER": "deepinfra",
            "HF_PLANNER_MODEL_ID": "moonshotai/Kimi-K2.6",
            "HF_COORDINATOR_MODEL_ID": "moonshotai/Kimi-K2.6",
            "HF_SPLITTER_MODEL_ID": model_id,
            "HF_RESEARCHER_MODEL_ID": model_id,
            "HF_SYNTHESIS_MODEL_ID": model_id,
            "HF_PLANNER_MAX_TOKENS": "3072",
        }
        requests = []
        replies = iter(
            [
                Reply("Interview city officials over 11 weeks."),
                SPLIT,
                SEARCH,
                SCRAPE_A,
                SCRAPE_B,
                EXTRA,
                REPORT,
            ]
        )

        async def http(client, request, **kwargs):
            requests.append(json.loads(request.content))
            reply = next(replies)
            message = {
                "role": "assistant",
                "content": reply.text or None,
                "reasoning": "private scratch",
            }
            if reply.calls:
                call = reply.calls[0]
                message["tool_calls"] = [
                    {
                        "type": "function",
                        "id": call.id,
                        "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
                    }
                ]
            return httpx.Response(
                200,
                request=request,
                json={
                    "id": "fixture",
                    "created": 1,
                    "model": "fixture",
                    "system_fingerprint": "",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "tool_calls" if reply.calls else "stop",
                            "message": message,
                        }
                    ],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3},
                },
            )

        send = AsyncMock(side_effect=OBSERVATIONS)

        @asynccontextmanager
        async def tools(*args):
            yield send

        with (
            TemporaryDirectory() as directory,
            patch.dict(
                os.environ,
                {**{k: v for k, v in os.environ.items() if not k.startswith("HF_")}, **env},
                clear=True,
            ),
            patch("research.__main__.load_dotenv"),
            patch("research.__main__.firecrawl", tools),
            patch.object(httpx.AsyncClient, "send", http),
            patch("builtins.input", return_value="a"),
            redirect_stdout(io.StringIO()) as stdout,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            root = Path(directory)
            report = root / "export.md"
            rc = main(
                [
                    TOPIC,
                    "--max-subtasks",
                    "1",
                    "--max-total-subtasks",
                    "1",
                    "--max-rounds",
                    "0",
                    "--max-agent-steps",
                    "4",
                    "--max-model-calls",
                    "8",
                    "--max-tool-calls",
                    "3",
                    "--max-seconds",
                    "420",
                    "--call-timeout",
                    "90",
                    "--runs-dir",
                    str(root / "runs"),
                    "--output",
                    str(report),
                ]
            )
            self.assertEqual(rc, 0, stderr.getvalue())
            self.assertEqual(requests[0]["model"], "moonshotai/Kimi-K2.6:deepinfra")
            self.assertEqual(requests[0]["max_tokens"], 3072)
            self.assertEqual(requests[5]["model"], model_id + ":deepinfra")
            self.assertEqual(len(requests), 7)
            self.assertTrue(all("tools" in req for req in requests[2:5]))
            self.assertNotIn("tools", requests[5])
            self.assertNotIn("tools", requests[6])
            self.assertEqual(send.await_count, 3)
            self.assertIn("Partial report", report.read_text(encoding="utf-8"))
            log = next((root / "runs").glob("*/events.jsonl")).read_text(encoding="utf-8")
            self.assertIn("tools 3/3", stderr.getvalue())
            self.assertIn("Final researcher turn", stderr.getvalue())
            self.assertIn("Recovered", stderr.getvalue())
            self.assertNotIn("11 weeks", stdout.getvalue())
            self.assertNotIn("private scratch", stdout.getvalue() + stderr.getvalue() + log)
            self.assertEqual(json.loads(log.splitlines()[-1])["status"], "partial")
