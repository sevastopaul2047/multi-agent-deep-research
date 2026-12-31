"""Explicit, network-free fixtures. The real engine still plans, budgets and cites."""

import asyncio
import json
from contextlib import asynccontextmanager

from research.contracts import Call, Reply
from research.runtime import Limits

SAMPLES = {
    "How do cities measure urban tree canopy?": (
        "Mapping tree cover",
        "Cities can classify aerial imagery into tree canopy and other surfaces. Dividing the canopy area by the mapped land area gives a percentage.",
        "Checking the estimate",
        "Comparing a sample of mapped points with field observations helps identify classification errors. Imagery date and boundary choice affect comparisons.",
    ),
    "How do green roofs cool buildings?": (
        "Cooling mechanisms",
        "Plant cover shades the roof surface. Evaporation from soil and transpiration from leaves use energy that would otherwise heat the surface.",
        "Limits of the effect",
        "Cooling depends on moisture, plant cover and weather. Surface temperature and indoor energy demand are different measures.",
    ),
    "How do rain gardens reduce flooding?": (
        "Slowing runoff",
        "A shallow planted basin temporarily holds runoff from roofs or pavement. During this pause, water can soak into the soil.",
        "Capacity and overflow",
        "Soil permeability and available storage limit performance. Heavy storms may exceed the basin capacity, so safe overflow routes still matter.",
    ),
}
GENERIC = (
    "Finding relevant sources",
    "This simulated example illustrates how the researcher groups primary sources for a question. No actual search was performed.",
    "Checking evidence",
    "A second example illustrates checking publication dates and methods. This fixture makes no factual claim about the submitted topic.",
)


def demo_providers(topic: str, limits: Limits, delay: float = 0.65):
    sample = SAMPLES.get(topic, GENERIC)
    sections = (sample[:2], sample[2:])
    urls = ["https://example.org/demo/source-1", "https://example.org/demo/source-2"]
    round_index = 0

    @asynccontextmanager
    async def tools():
        async def send(name, payload):
            await asyncio.sleep(delay)
            url = urls[round_index]
            text = sections[round_index][1]
            if name == "firecrawl_search":
                return json.dumps({"web": [{"url": url, "description": text}]})
            return json.dumps({"url": url, "markdown": text})

        yield send

    async def model(role, messages, schemas):
        nonlocal round_index
        await asyncio.sleep(delay)
        if role == "planner":
            return Reply(
                f"Search public sources on {sample[0].lower()} and review the published methods and limitations."
            )
        if role == "splitter":
            return Reply(json.dumps({"tasks": [sample[0]]}))
        if role == "researcher":
            title, text = sections[round_index]
            url = urls[round_index]
            turns = sum(m["role"] == "tool" for m in messages)
            if schemas and turns == 0:
                return Reply(calls=[Call("firecrawl_search", {"query": title}, "search")])
            if schemas and turns == 1:
                return Reply(calls=[Call("firecrawl_scrape", {"url": url}, "read")])
            return Reply(json.dumps({"summary": text, "sources": [url]}))
        if role == "coordinator":
            if (
                not round_index
                and limits.total_tasks > 1
                and "up to 0 new" not in messages[0]["content"]
            ):
                round_index = 1
                return Reply(json.dumps({"action": "more", "tasks": [sample[2]]}))
            return Reply('{"action":"finish","tasks":[]}')
        # Build only from the numbered evidence supplied by the engine.
        evidence = json.loads(messages[0]["content"].split("\nEvidence: ", 1)[1].splitlines()[0])
        parts = ["> **Offline demo** · Simulated research and example sources. Not a live answer."]
        for item in evidence:
            text = item.get("summary") or item["unreviewed_web_excerpt"]
            parts.append(f"## {item['question']}\n\n{text} [{item['source_ids'][0]}]")
        return Reply("\n\n".join(parts))

    return model, tools
