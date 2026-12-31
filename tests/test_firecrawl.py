import unittest
from unittest.mock import AsyncMock

from mcp import McpError
from mcp.types import CallToolResult, ErrorData, TextContent

from research.firecrawl import SCHEMAS, fetch, request
from research.providers import Call, Reply, research_question

URL = "https://example.org/study"
SEARCH = "firecrawl_search"
SCRAPE = "firecrawl_scrape"


class FirecrawlTests(unittest.IsolatedAsyncioTestCase):
    async def test_narrow_schema_and_exact_mcp_arguments(self):
        session = AsyncMock()
        session.call_tool.return_value = CallToolResult(
            content=[TextContent(type="text", text=URL)]
        )
        for name, args, expected in [
            (SEARCH, {"query": "  science "}, {"query": "science", "limit": 5}),
            (SCRAPE, {"url": URL}, {"url": URL, "formats": ["markdown"]}),
        ]:
            schema = next(t["function"] for t in SCHEMAS if t["function"]["name"] == name)
            self.assertEqual(set(schema["parameters"]["properties"]), set(args))
            self.assertFalse(schema["parameters"]["additionalProperties"])
            self.assertIn(URL, await fetch(session, name, request(name, args)))
            session.call_tool.assert_awaited_with(name, expected)

    async def test_bad_args_never_dispatched(self):
        send = AsyncMock()
        for name, args in [
            (SEARCH, {"query": "x", "categories": ["research", "developer"]}),
            (SEARCH, {"query": "x", "limit": 500}),
            (SEARCH, {"query": " "}),
            (SEARCH, {"query": 12}),
            (SCRAPE, {"url": "file:///tmp/x"}),
            (SCRAPE, {"url": "https://user:password@example.org"}),
            ("firecrawl_crawl", {"url": URL}),
        ]:
            chat = AsyncMock(return_value=Reply(calls=[Call(name, args, "id")]))
            with self.assertRaises(ValueError):
                await research_question(chat, send, 5, "topic")
            chat.assert_awaited_once()
        send.assert_not_called()

    async def test_failures_are_not_evidence(self):
        session = AsyncMock()
        for response in [
            CallToolResult(content=[], isError=True),
            CallToolResult(content=[], structuredContent={"success": False}),
            CallToolResult(content=[TextContent(type="text", text='{"success":false}')]),
            CallToolResult(content=[]),
        ]:
            session.call_tool.return_value = response
            with self.assertRaises(RuntimeError):
                await fetch(session, SEARCH, {"query": "x"})

    async def test_mcp_validation_error_ends_turn_loop(self):
        chat = AsyncMock(return_value=Reply(calls=[Call(SEARCH, {"query": "x"}, "id")]))
        session = AsyncMock()
        session.call_tool.side_effect = McpError(ErrorData(code=-32602, message="categories"))
        with self.assertRaises(McpError):
            await research_question(chat, lambda n, a: fetch(session, n, a), 5, "q")
        chat.assert_awaited_once()
        session.call_tool.assert_awaited_once()

    async def test_structured_server_error_codes_are_safe_and_actionable(self):
        from research.runtime import error_code

        session = AsyncMock()
        for status, expected in [
            (401, "authentication"),
            (429, "rate_limited"),
            (503, "connection"),
        ]:
            session.call_tool.return_value = CallToolResult(
                content=[],
                isError=True,
                structuredContent={
                    "success": False,
                    "error": {"status": status, "message": "private"},
                },
            )
            with self.assertRaises(RuntimeError) as raised:
                await fetch(session, SEARCH, {"query": "science"})
            self.assertEqual(error_code(raised.exception), expected)
            self.assertNotIn("private", str(raised.exception))
