import io
import json
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import httpx

from research.__main__ import progress
from research.contracts import Session
from research.providers import hf_model, output_limits
from research.runtime import Limits, Runtime, Stop


class ResponseTests(unittest.IsolatedAsyncioTestCase):
    async def attempt(self, message, *, finish="stop", role="planner"):
        self.requests = []
        self.events = []

        async def simulate(client, request, **kwargs):
            self.requests.append(json.loads(request.content))
            return httpx.Response(
                200,
                request=request,
                json={
                    "id": "test",
                    "created": 1,
                    "model": "fixture",
                    "system_fingerprint": "",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": finish,
                            "message": {"role": "assistant", **message},
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 30, "total_tokens": 41},
                },
            )

        model = hf_model("hf_" + "dummy", {role: "org/model:deepinfra"}, 90, {role: 1234})
        rt = Runtime(Session("id", "question"), Limits(), model, self.events.append, None)
        with patch.object(httpx.AsyncClient, "send", simulate):
            return await rt.chat(role, [{"role": "user", "content": "Answer."}])

    async def test_max_tokens_and_no_reasoning_in_final_text(self):
        for content in [
            "<think>private</think>\nAnswer",
            "<reasoning>private</reasoning>Answer",
            "Answer",
        ]:
            response = await self.attempt(
                {"reasoning": "private", "content": content}, role="researcher"
            )
            self.assertEqual(response.text, "Answer")
            self.assertEqual(self.requests[0]["max_tokens"], 1234)
            self.assertNotIn("tools", self.requests[0])
            self.assertNotIn("private", str(self.events))

    async def test_reasoning_only_and_truncation_fail_closed(self):
        for message, finish, code in [
            ({"content": None, "reasoning": "private"}, "stop", "reasoning_only"),
            ({"content": "<think>private"}, "stop", "reasoning_only"),
            ({"content": "incomplete [1]"}, "length", "output_limit"),
        ]:
            with self.assertRaisesRegex(Stop, code):
                await self.attempt(message, finish=finish)
            self.assertEqual(len(self.requests), 1)
            self.assertNotIn("private", str(self.events))
            self.assertTrue(any(e.get("output_tokens") == 30 for e in self.events))

    async def test_reasoning_with_tool_call_preserves_only_tool(self):
        message = {
            "content": None,
            "reasoning": "private",
            "tool_calls": [
                {
                    "id": "id",
                    "type": "function",
                    "function": {"name": "firecrawl_search", "arguments": '{"query":"city"}'},
                }
            ],
        }
        response = await self.attempt(message, finish="tool_calls")
        self.assertEqual(response.calls[0].name, "firecrawl_search")
        self.assertEqual(response.text, "")

    def test_token_defaults_override_and_cli_ceiling(self):
        env = {
            "HF_MAX_TOKENS": "2500",
            "HF_PLANNER_MAX_TOKENS": "3500",
            "HF_RESEARCHER_MAX_TOKENS": "1200",
        }
        self.assertEqual(output_limits(env)["planner"], 3500)
        self.assertEqual(output_limits(env)["splitter"], 2500)
        self.assertEqual(output_limits(env, 2000)["planner"], 2000)
        self.assertEqual(output_limits(env, 2000)["researcher"], 1200)
        for value in ["-1", "0", "secret"]:
            with self.assertRaises(ValueError) as exc:
                output_limits({"HF_PLANNER_MAX_TOKENS": value})
            self.assertNotIn("secret", str(exc.exception))

    def test_cli_progress_is_immediate_and_excludes_payloads(self):
        limits = Limits(tool_calls=3)
        with redirect_stderr(io.StringIO()) as stream:
            for stage, status in [
                ("planner", "started"),
                ("mcp", "started"),
                ("firecrawl_scrape", "started"),
                ("researcher", "final_turn"),
                ("task", "recovered"),
                ("synthesis", "started"),
            ]:
                before = stream.tell()
                progress(
                    {
                        "stage": stage,
                        "status": status,
                        "task_id": "t1",
                        "model_calls": 5,
                        "tool_calls": 2,
                        "excerpts": 2,
                        "payload": "private",
                    },
                    limits,
                )
                self.assertGreater(stream.tell(), before)
            text = stream.getvalue().lower()
            self.assertIn("2/3", text)
            self.assertIn("final", text)
            self.assertNotIn("private", text)
