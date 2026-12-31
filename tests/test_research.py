import json
import unittest
from unittest.mock import Mock

from smolagents import ChatMessage, Model, tool
from smolagents.models import ChatMessageToolCall, ChatMessageToolCallFunction

from research.pipeline import Finding, Tasks, parse_json, run
from research.providers import investigate

URL = "https://example.org/study"


@tool
def firecrawl_search(query: str) -> str:
    """Search offline.

    Args:
        query: Search terms.
    """
    return json.dumps({"url": URL, "text": "sample"})


class OfflineModel(Model):
    def generate(self, messages, **kwargs):
        return next(self.messages)


def call(name, **args):
    function = ChatMessageToolCallFunction(name=name, arguments=args)
    return ChatMessage(role="assistant", tool_calls=[
        ChatMessageToolCall(function=function, id=name, type="function")
    ])


class ResearchTests(unittest.TestCase):
    def test_agent(self):
        model = OfflineModel()
        model.messages = iter([
            call("firecrawl_search", query="topic"),
            call("final_answer", answer=json.dumps(dict(summary="sample", sources=[URL]))),
        ])
        result = investigate(model, [firecrawl_search], 2, "topic")
        self.assertEqual(result.summary, "sample")

    def test_invalid_tasks(self):
        for tasks in [[], [" "], ["A", "a"], [1], "a"]:
            with self.assertRaises(ValueError):
                parse_json(Tasks, {"tasks": tasks})

    def test_retry_limit_and_deduplication(self):
        generate = Mock(side_effect=["plan", "bad", '```json\n{"tasks":["a","b","c"]}\n```',
                                     "Finding [1]"])
        research = Mock(return_value=Finding(summary="sample", sources=[URL]))
        report = run("topic", generate, research, 2)
        self.assertEqual([c.args[0] for c in research.call_args_list], ["a", "b"])
        self.assertEqual(report.count(URL), 1)

    def test_invalid_citations(self):
        for report in ["unsourced", "wrong [2]"]:
            generate = Mock(side_effect=["plan", '{"tasks":["a"]}', report])
            with self.assertRaisesRegex(ValueError, "citations"):
                run("topic", generate, lambda q: Finding(summary="x", sources=[URL]), 1)


    def test_unobserved_source(self):
        model = OfflineModel()
        model.messages = iter([
            call("firecrawl_search", query="topic"),
            call("final_answer", answer=json.dumps(dict(summary="x", sources=[URL[:-1]]))),
        ])
        with self.assertRaisesRegex(ValueError, "absent"):
            investigate(model, [firecrawl_search], 2, "topic")
