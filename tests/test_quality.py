import json
import unittest
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

from research.contracts import Call, Finding, Reply
from research.evidence import source_details
from research.pipeline import run_session
from research.planning import distinct_questions, review_plan, valid_edit
from research.report import cited_report
from research.runtime import Budget, Limits


class Quality(unittest.IsolatedAsyncioTestCase):
    def test_preserve_scope(self):
        b = Budget(7, 3, 300, 4, 1, 0, 60)
        text = "Evaluate published surveys and interviews comparing 3 cities over 2 months."
        self.assertTrue(valid_edit(text, Limits()))
        self.assertEqual(review_plan(text, "cities", b, 1), (text, None))
        plan = json.dumps(
            dict(
                scope="Mercury the planet",
                alternatives=["Mercury the element"],
                steps=[dict(tool="search", goal="NASA observations")] * 4,
            )
        )
        rendered, why = review_plan(plan, "Mercury", b, 1)
        self.assertIn("element", rendered)
        self.assertEqual(rendered.count("NASA"), 3)
        self.assertTrue(why)
        self.assertNotIn("NASA", review_plan(plan.replace("search", "email"), "Mercury", b, 1)[0])

    def test_distinct(self):
        self.assertEqual(
            distinct_questions(
                ["What methods measure urban canopy?"],
                ["Which techniques measure urban canopy?", "How do cities measure canopy costs?"],
            ),
            ["How do cities measure canopy costs?"],
        )

    def test_observed_metadata_only(self):
        a = "https://arxiv.org/abs/1234"
        b = "https://journal.example/study"
        data = [
            dict(url=a, title="Paper [A]", peerReviewed=True),
            dict(
                url=b, metadata=dict(publisher="Journal", publishedDate="2026", peerReviewed=True)
            ),
            dict(url="https://other.org", title="unrelated"),
        ]
        meta = source_details([json.dumps(data)], [Finding(summary="x", sources=[a, b])])
        report = cited_report("Evidence [1] [2]", {a: 1, b: 2}, metadata=meta)
        for label in ["Preprint repository", "Journal", "2026", "Peer reviewed", "Paper"]:
            self.assertIn(label, report)
        self.assertNotIn("unrelated", str(meta))

    async def test_limited_finish_without_extra_search(self):
        url = "https://example.org/study"
        send = AsyncMock(return_value=url)

        @asynccontextmanager
        async def tools():
            yield send

        model = AsyncMock(
            side_effect=[
                Reply("Focus on cities"),
                Reply('{"tasks":["measurement"]}'),
                Reply(calls=[Call("firecrawl_search", {"query": "methods"}, "a")]),
                Reply(json.dumps(dict(summary="x", sources=[url]))),
                Reply(
                    '{"action":"finish","tasks":[],"coverage":"limited","gaps":["Missing rural data"]}'
                ),
                Reply("x [1]"),
            ]
        )
        result = await run_session("q", model, tools, AsyncMock(return_value="Focus on cities"))
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.coverage, "limited")
        self.assertIn("Missing rural data", model.await_args.args[1][0]["content"])
        send.assert_awaited_once()
