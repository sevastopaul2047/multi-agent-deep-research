"""Local artifact sink. No topic, question or model output in filenames or events."""

import json
from pathlib import Path
from uuid import uuid4


class SessionFiles:
    def __init__(self, root: Path):
        self.id = uuid4().hex
        self.directory = root / self.id
        self.directory.mkdir(mode=0o700, parents=True)
        self.log = self.directory / "events.jsonl"
        self.report = self.directory / "report.md"

    def record(self, event: dict):
        with self.log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event, allow_nan=False) + "\n")

    def save(self, report: str, output: Path):
        # Persist the session copy first, even if the requested export fails.
        self.report.write_text(report, encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report, encoding="utf-8")
