"""The only Firecrawl operations a researcher may request."""

import asyncio
import json
import os
import shutil
from contextlib import asynccontextmanager
from datetime import timedelta
from functools import partial

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=1000)


class Scrape(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def no_userinfo(cls, url):
        if url.username or url.password:
            raise ValueError("URL credentials are not permitted")
        return url


TOOLS = {
    "firecrawl_search": (Search, "Search the web for relevant sources."),
    "firecrawl_scrape": (Scrape, "Read one HTTP(S) page as Markdown."),
}
SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": schema.model_json_schema(),
        },
    }
    for name, (schema, description) in TOOLS.items()
]


def request(name: str, args: dict) -> dict:
    if name not in TOOLS:
        raise ValueError("Unsupported research tool")
    schema, _ = TOOLS[name]
    validated = schema.model_validate(args).model_dump(mode="json")
    if name == "firecrawl_search":
        return {**validated, "limit": 5}
    return {**validated, "formats": ["markdown"]}


class FirecrawlError(RuntimeError):
    def __init__(self, status=None):
        super().__init__("Firecrawl returned a failure")
        self.status_code = status


async def fetch(session: ClientSession, name: str, payload: dict) -> str:
    result = await session.call_tool(name, payload)
    data = result.structuredContent
    text = "\n".join(block.text for block in result.content if block.type == "text").strip()
    if not data and text:
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            pass  # Plain Markdown is valid scrape output.
    envelope = data if isinstance(data, dict) else {}
    if result.isError or envelope.get("success") is False or envelope.get("error"):
        error = envelope.get("error")
        if isinstance(error, dict):
            if error.get("code") == "network_error":
                raise ConnectionError("Firecrawl connection failed")
            if error.get("code") == "timeout":
                raise TimeoutError("Firecrawl timed out")
            raise FirecrawlError(error.get("status"))
        raise FirecrawlError()
    if result.structuredContent:
        return json.dumps(result.structuredContent, ensure_ascii=False)
    if not text:
        raise RuntimeError("Firecrawl returned no readable content")
    return text


def server_parameters(api_key: str):
    # Production installs a locked server at image build time. Local CLI users
    # keep the original pinned npx path, including on Windows.
    installed = os.environ.get("FIRECRAWL_MCP_BIN")
    command = shutil.which(installed or "npx")
    if not command:
        raise FileNotFoundError("Install Node.js with npm and npx to use Firecrawl")
    return StdioServerParameters(
        command=command,
        args=[] if installed else ["-y", "firecrawl-mcp@3.47.0"],
        env={"FIRECRAWL_API_KEY": api_key},
    )


@asynccontextmanager
async def firecrawl(api_key: str, timeout: float = 45):
    server = server_parameters(api_key)
    # Never forward arbitrary server diagnostics (which can include credentials).
    with open(os.devnull, "w") as sink:
        async with (
            stdio_client(server, errlog=sink) as streams,
            ClientSession(*streams, read_timeout_seconds=timedelta(seconds=timeout)) as session,
        ):
            async with asyncio.timeout(timeout):
                await session.initialize()
                available = {tool.name for tool in (await session.list_tools()).tools}
                if not TOOLS.keys() <= available:
                    raise RuntimeError("Required Firecrawl tools not available")
            yield partial(fetch, session)
