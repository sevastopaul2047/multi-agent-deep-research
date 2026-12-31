"""A local stdio peer for the integration test. No network or credentials."""

from mcp.server.fastmcp import FastMCP

server = FastMCP("offline-research-fixture")
URL = "https://example.org/study"


@server.tool()
def firecrawl_search(query: str, limit: int):
    assert query == "science" and limit == 5
    return {"web": [{"url": URL}]}


@server.tool()
def firecrawl_scrape(url: str, formats: list[str]):
    assert url == URL and formats == ["markdown"]
    return {"url": URL, "markdown": "Evidence"}


if __name__ == "__main__":
    server.run(transport="stdio")
