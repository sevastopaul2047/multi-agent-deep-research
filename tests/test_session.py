import io
import json
import os
import sys
import unittest
from contextlib import asynccontextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

import httpx
from mcp import StdioServerParameters

from research.__main__ import main, review
from research.contracts import Call, Reply
from research.pipeline import run_session
from research.providers import model_targets

URL = "https://example.org/study"
ENV = {
    "HF_TOKEN": "hf_" + "not-a-real-token",
    "FIRECRAWL_API_KEY": "offline-placeholder",
    "HF_MODEL_ID": "org/default",
    "HF_PROVIDER": "auto",
    "HF_RESEARCHER_MODEL_ID": "org/research",
    "HF_RESEARCHER_PROVIDER": "novita",
    "HF_SYNTHESIS_PROVIDER": "together",
}


class CacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_local_cache_normalizes_and_does_not_cache_errors(self):
        send = AsyncMock(side_effect=[ValueError("private response"), URL, URL] * 2)

        @asynccontextmanager
        async def tools():
            yield send

        def search(query):
            return Reply(calls=[Call("firecrawl_search", {"query": query}, "search")])

        scrape = Reply(calls=[Call("firecrawl_scrape", {"url": URL}, "scrape")])
        finding = Reply(json.dumps({"summary": "Evidence", "sources": [URL]}))
        ids = set()
        for _ in range(2):
            events = []
            model = AsyncMock(
                side_effect=[
                    Reply("plan"),
                    Reply('{"tasks":["a","b","c"]}'),
                    search("science"),
                    search("  science "),
                    scrape,
                    finding,
                    search("science"),
                    scrape,
                    finding,
                    Reply('{"action":"finish","tasks":[]}'),
                    Reply("Conclusion [1]"),
                ]
            )
            result = await run_session(
                "topic", model, tools, AsyncMock(return_value="plan"), emit=events.append
            )
            ids.add(result.id)
            self.assertEqual(result.status, "partial")
            self.assertEqual(result.tool_calls, 3)
            self.assertEqual(
                [e["stage"] for e in events if e["status"] == "cache_hit"],
                ["firecrawl_search", "firecrawl_scrape"],
            )
            self.assertEqual({e["session_id"] for e in events}, {result.id})
            self.assertNotIn("private response", str(events))
        self.assertEqual(len(ids), 2)
        self.assertEqual(send.await_count, 6)


class CLITests(unittest.TestCase):
    def test_review_choices_and_eof(self):
        with redirect_stdout(io.StringIO()):
            for actions, expected in [
                (["a"], "draft"),
                (["r"], None),
                ([EOFError], None),
                (["?", "e", "line 1", "line 2", ".", "a"], "line 1\nline 2"),
            ]:
                with patch("builtins.input", side_effect=actions):
                    self.assertEqual(review("draft"), expected)

    def test_inherited_and_overridden_routes(self):
        self.assertEqual(
            model_targets(
                {
                    **ENV,
                    "HF_PROVIDER": "groq",
                    "HF_SPLITTER_PROVIDER": "auto",
                    "HF_PLANNER_MODEL_ID": "org/plan",
                }
            ),
            {
                "planner": "org/plan:groq",
                "splitter": "org/default",
                "coordinator": "org/default:groq",
                "researcher": "org/research:novita",
                "synthesis": "org/default:together",
            },
        )

    def test_cli_real_sdks_fake_http_and_local_mcp(self):
        def call(name, args):
            return {
                "tool_calls": [
                    {
                        "id": "c",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args)},
                    }
                ]
            }

        finding = json.dumps({"summary": "sample", "sources": [URL]})
        answers = iter(
            [
                "draft",
                '{"tasks":["first"]}',
                call("firecrawl_search", {"query": "science"}),
                call("firecrawl_scrape", {"url": URL}),
                finding,
                '{"action":"more","tasks":["second"]}',
                call("firecrawl_search", {"query": "science"}),
                finding,
                '{"action":"finish","tasks":[]}',
                "Result [1]",
            ]
        )
        requests = []

        async def http(client, req, **kwargs):
            requests.append(json.loads(req.content))
            msg = next(answers)
            message = {"content": msg} if isinstance(msg, str) else msg
            return httpx.Response(
                200,
                request=req,
                json={
                    "id": "chat",
                    "created": 1,
                    "model": "fixture",
                    "system_fingerprint": "",
                    "choices": [
                        {
                            "index": 0,
                            "finish_reason": "stop",
                            "message": {"role": "assistant", **message},
                        }
                    ],
                    "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
                },
            )

        # Windows needs SYSTEMROOT for SSL initialization. Share only OS settings
        # with the MCP subprocess and keep the mock credentials in the CLI.
        system_keys = ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC", "TEMP", "TMP", "PATHEXT")
        system_env = {key: os.environ[key] for key in system_keys if key in os.environ}
        server = StdioServerParameters(
            command=sys.executable,
            args=[str(Path(__file__).resolve().with_name("fixture_mcp.py"))],
            env=system_env,
        )
        with (
            TemporaryDirectory() as directory,
            patch.dict(os.environ, {**system_env, **ENV}, clear=True),
            patch("research.__main__.load_dotenv"),
            patch.object(httpx.AsyncClient, "send", http),
            patch("research.firecrawl.server_parameters", return_value=server),
            redirect_stdout(io.StringIO()) as stdout,
            redirect_stderr(io.StringIO()) as stderr,
        ):
            root = Path(directory) / "runs"
            output = Path(directory) / "chosen" / "my.md"
            args = ["private question", "--yes", "--runs-dir", str(root), "--output", str(output)]
            rc = main(args)
            self.assertEqual(rc, 0, (stdout.getvalue(), stderr.getvalue()))
            (folder,) = root.iterdir()
            report = (folder / "report.md").read_text()
            self.assertEqual(report, output.read_text())
            self.assertIn(URL, report)
            self.assertNotIn("Partial report", report)
            self.assertEqual(len(requests), 10)
            self.assertEqual(requests[2]["model"], "org/research:novita")
            self.assertEqual(requests[-1]["model"], "org/default:together")
            self.assertEqual(requests[3]["messages"][-1]["tool_call_id"], "c")
            self.assertEqual(len(requests[2]["tools"]), 2)
            log = (folder / "events.jsonl").read_text()
            for value in (ENV["HF_TOKEN"], ENV["FIRECRAWL_API_KEY"], "private question", URL):
                self.assertNotIn(value, log + stdout.getvalue() + stderr.getvalue())
            events = list(map(json.loads, log.splitlines()))
            self.assertEqual({e["session_id"] for e in events}, {folder.name})
            self.assertTrue(all("duration_ms" in e for e in events))
            self.assertEqual(events[-1]["status"], "complete")
            self.assertEqual(events[-1]["model_calls"], 10)
            self.assertEqual(events[-1]["tool_calls"], 2)
            self.assertEqual(events[-1]["rounds"], 1)
            self.assertEqual(sum(e.get("input_tokens", 0) for e in events), 110)
            self.assertEqual(sum(e.get("output_tokens", 0) for e in events), 30)
            self.assertEqual({e["task_id"] for e in events if e["stage"] == "task"}, {"t1", "t2"})

            with patch(
                "research.__main__.hf_model",
                return_value=AsyncMock(side_effect=ValueError(ENV["HF_TOKEN"])),
            ):
                self.assertEqual(main(args), 1)
            self.assertEqual(output.read_text(), report)
            (other,) = set(root.iterdir()) - {folder}
            second_log = (other / "events.jsonl").read_text()
            self.assertEqual(json.loads(second_log.splitlines()[-1])["status"], "failed")
            self.assertFalse((other / "report.md").exists())
            self.assertNotIn(ENV["HF_TOKEN"], second_log + stderr.getvalue())
