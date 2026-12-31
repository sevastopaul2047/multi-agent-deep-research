"""Validate researcher sources and recover attributed text, never model guesses."""

import json
import re
from collections.abc import Iterator

from .contracts import Finding, parse_json


def verified_finding(answer, observations: list[str]) -> Finding:
    finding = parse_json(Finding, answer)
    observed = {
        match.rstrip("/")
        for match in re.findall(r"""https?://[^\s"'<>]+""", "\n".join(observations))
    }
    for url in finding.sources:
        if str(url).rstrip("/") not in observed:
            raise ValueError("Researcher cited a URL absent from tool results")
    return finding


def records(data) -> Iterator[dict]:
    """Only descend through known Firecrawl envelopes, never across sibling fields."""
    if isinstance(data, dict):
        if "data" in data:
            data = data["data"]
        if isinstance(data, dict) and "web" in data:
            data = data["web"]
    for item in data if isinstance(data, list) else [data]:
        if isinstance(item, dict) and not item.get("error") and item.get("success") is not False:
            yield item


def recover_excerpts(observations: list[str]) -> list[Finding]:
    """Keep one bounded verbatim passage per source, preferring page text to snippets."""
    by_url = {}
    for observation in observations:
        try:
            data = json.loads(observation)
        except (ValueError, RecursionError):
            continue  # No reliable source-to-text association in unstructured strings.
        for item in records(data):
            metadata = item.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            url = item.get("url") or metadata.get("sourceURL") or metadata.get("url")
            if not isinstance(url, str):
                continue
            for field in ("markdown", "text", "description", "snippet"):
                text = item.get(field)
                if not isinstance(text, str) or not text.strip():
                    continue
                try:
                    excerpt = verified_finding(
                        {"summary": text.strip()[:1600], "sources": [url]}, [observation]
                    )
                except ValueError:
                    break
                source = excerpt.sources[0]
                if source.username or source.password:
                    break
                key = str(source).rstrip("/")
                if key not in by_url or field in ("markdown", "text"):
                    by_url[key] = excerpt
                break
    return list(by_url.values())


def source_details(observations, findings):
    """Join only same-record metadata to already validated URLs. Ignore model metadata."""
    allowed = {str(u).rstrip("/"): u for f in findings for u in f.sources}
    details = {}
    for raw in observations:
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError):
            continue
        for item in records(data):
            meta = item.get("metadata")
            fields = {**(meta if isinstance(meta, dict) else {}), **item}
            url = fields.get("url") or fields.get("sourceURL")
            if not isinstance(url, str) or url.rstrip("/") not in allowed:
                continue
            source = allowed[url.rstrip("/")]
            entry = details.setdefault(str(source), {})
            for key, aliases in {
                "title": ["title", "og:title"],
                "publisher": ["publisher", "journal", "og:site_name"],
                "published": [
                    "publishedDate",
                    "publicationDate",
                    "publishedTime",
                    "article:published_time",
                ],
            }.items():
                for alias in aliases:
                    value = fields.get(alias)
                    if (
                        isinstance(value, str)
                        and value.strip()
                        and len(value) <= 220
                        and not re.search(r"[<>]|https?://", value, re.I)
                    ):
                        entry.setdefault(key, " ".join(value.split()))
                        break
            if fields.get("peerReviewed") is True:
                entry["status"] = "Peer reviewed (source metadata)"
            if fields.get("isPreprint") is True or fields.get("publicationType") == "preprint":
                entry["preprint"] = True
    for source in allowed.values():
        entry = details.setdefault(str(source), {})
        if entry.pop("preprint", False) or re.search(
            r"(^|\.)(arxiv|biorxiv|medrxiv)\.org$", source.host
        ):
            entry["status"] = "Preprint repository version; peer review not confirmed"
    return details
