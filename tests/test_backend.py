"""API tests: real run_session, in-process HTTP, simulated providers only."""

import asyncio
import json
import secrets
import unittest
from contextlib import asynccontextmanager
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

import httpx

from backend.app import create_app
from backend.demo import SAMPLES, demo_providers
from research.contracts import Reply

TOPIC = next(iter(SAMPLES))


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.token = secrets.token_urlsafe(32)
        self.env = {
            "APP_ACCESS_TOKEN": self.token,
            "WEB_ARCHIVE_DIR": self.directory.name,
            "WEB_SESSION_RETENTION": "2",
        }
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self.client = self.make_client()

    def make_client(self, *, providers=None, local_demo=False):
        app = create_app(
            env=self.env,
            local_demo=local_demo,
            demo_factory=providers or partial(demo_providers, delay=0.002),
        )
        self.registry = app.state.registry
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://127.0.0.1:8000",
            headers=self.headers,
            trust_env=False,
        )
        self.addAsyncCleanup(client.aclose)
        self.addAsyncCleanup(self.registry.close)
        return client

    async def start(self, **changes):
        payload = {"mode": "demo", "topic": TOPIC, **changes}
        response = await self.client.post("/api/sessions", json=payload)
        self.assertEqual(response.status_code, 202, response.text)
        self.path = "/api/sessions/" + response.json()["id"]
        return response.json()

    async def wait_for(self, state):
        async with asyncio.timeout(3):
            while True:
                response = await self.client.get(self.path)
                self.assertEqual(response.status_code, 200)
                data = response.json()
                if data["state"] == state:
                    return data
                if data["state"] in (
                    "failed",
                    "completed",
                    "partially_completed",
                    "cancelled",
                    "rejected",
                ):
                    self.fail(data)
                await asyncio.sleep(0.005)

    async def decide(self, action, **extra):
        return await self.client.post(self.path + "/plan", json={"action": action, **extra})

    async def test_complete_demo_edit_approve_events_report_and_download(self):
        self.assertEqual((await self.start())["state"], "planning")
        review = await self.wait_for("awaiting_approval")
        self.assertTrue(review["plan"])
        invalid = await self.decide("edit", plan="Conduct interviews over five weeks")
        self.assertEqual(invalid.status_code, 422)
        edited = "Read published city reports and compare canopy definitions."
        self.assertEqual((await self.decide("edit", plan=edited)).json()["plan"], edited)
        self.assertEqual((await self.decide("approve")).status_code, 200)
        self.assertEqual((await self.decide("approve")).status_code, 409)
        status = await self.wait_for("completed")
        self.assertEqual(status["plan"], edited)
        self.assertEqual(len(status["tasks"]), 2)
        self.assertEqual(status["rounds"], 1)
        self.assertEqual(status["tool_calls"], 4)
        events = (await self.client.get(self.path + "/events")).json()
        self.assertEqual(events["next"], status["event_count"])
        self.assertEqual({e["session_id"] for e in events["events"]}, {status["id"]})
        self.assertIn("coordinator", [e["stage"] for e in events["events"]])
        delta = (
            await self.client.get(self.path + "/events", params={"after": events["next"] - 1})
        ).json()
        self.assertEqual([e["status"] for e in delta["events"]], ["complete"])
        report = (await self.client.get(self.path + "/report")).json()["markdown"]
        download = await self.client.get(self.path + "/download")
        self.assertIn("Offline demo", report)
        self.assertIn("## Sources", report)
        self.assertIn("attachment;", download.headers["content-disposition"])
        self.assertEqual(download.text, report)
        folder = self.root / status["id"]
        self.assertEqual((folder / "report.md").read_text(encoding="utf-8"), report)
        logs = (folder / "events.jsonl").read_text(encoding="utf-8")
        self.assertNotIn(edited, logs)
        self.assertNotIn(self.token, logs + report + json.dumps(events))

    async def test_reject_timeout_and_retention(self):
        await self.start()
        first = self.path
        await self.wait_for("awaiting_approval")
        self.assertEqual((await self.decide("reject")).status_code, 200)
        await self.wait_for("rejected")
        self.assertEqual((await self.client.get(self.path + "/report")).status_code, 409)
        await self.start(limits={"seconds": 0.15})
        failed = await self.wait_for("failed")
        self.assertEqual(failed["error"], "timeout")
        await self.start()
        self.assertEqual((await self.client.get(first)).status_code, 404)
        self.assertEqual(len(list(self.root.iterdir())), 2)
        self.assertEqual(len((await self.client.get("/api/sessions")).json()), 2)

    async def test_active_conflict_cancel_approval_and_release_slot(self):
        await self.start()
        await self.wait_for("awaiting_approval")
        conflict = await self.client.post(
            "/api/sessions", json={"topic": "different", "mode": "demo"}
        )
        self.assertEqual(conflict.status_code, 409)
        for _ in range(2):
            self.assertEqual(
                (await self.client.post(self.path + "/cancel")).json()["state"], "cancelled"
            )
        self.assertEqual((await self.decide("approve")).status_code, 409)
        await self.start()
        await self.registry.close()
        await self.wait_for("cancelled")

    async def test_cancellation_during_tool_releases_resources(self):
        opened, closed = asyncio.Event(), asyncio.Event()

        @asynccontextmanager
        async def tools():
            async def send(*args):
                opened.set()
                await asyncio.Event().wait()

            try:
                yield send
            finally:
                closed.set()

        def providers(topic, limits):
            return demo_providers(topic, limits, 0)[0], tools

        self.client = self.make_client(providers=providers)
        await self.start()
        await self.wait_for("awaiting_approval")
        await self.decide("approve")
        await asyncio.wait_for(opened.wait(), 2)
        self.assertEqual((await self.client.get("/health")).status_code, 200)
        self.assertEqual(
            (await self.client.post(self.path + "/cancel")).json()["state"], "cancelled"
        )
        self.assertTrue(closed.is_set())
        self.assertEqual((await self.client.get(self.path + "/download")).status_code, 409)

    async def test_partial_report_stays_marked(self):
        def providers(topic, limits):
            model, tools = demo_providers(topic, limits, 0)

            async def partial_model(role, messages, schemas):
                if role == "coordinator":
                    return Reply("not a valid decision")
                return await model(role, messages, schemas)

            return partial_model, tools

        self.client = self.make_client(providers=providers)
        await self.start()
        await self.wait_for("awaiting_approval")
        await self.decide("approve")
        await self.wait_for("partially_completed")
        self.assertIn("Partial report", (await self.client.get(self.path + "/download")).text)

    async def test_no_live_fallback_and_strict_limits(self):
        for changes in [
            {"limits": {"tool_calls": 9999}},
            {"limits": {"agent_steps": 1}},
            {"limits": {"seconds": -1}},
            {"limits": {"initial_tasks": True}},
            {"limits": {"initial_tasks": 4, "total_tasks": 1}},
            {"limits": {"foo": "secret"}},
            {"topic": "  "},
            {"topic": "x" * 501},
            {"provider": "secret"},
            {"mode": "fake"},
        ]:
            response = await self.client.post(
                "/api/sessions", json={"topic": TOPIC, "mode": "demo", **changes}
            )
            self.assertEqual(response.status_code, 422)
            self.assertNotIn("secret", response.text)
        self.assertEqual(
            (await self.client.post("/api/sessions", content="x" * 17000)).status_code, 413
        )
        self.assertEqual((await self.client.get("/api/sessions/not-an-id")).status_code, 422)
        self.assertEqual(
            (
                await self.client.post("/api/sessions", json={"topic": TOPIC, "mode": "live"})
            ).status_code,
            503,
        )
        self.assertFalse(self.registry.jobs)

    async def test_access_and_secret_boundaries(self):
        with self.assertRaises(RuntimeError):
            create_app(env={})
        private = secrets.token_urlsafe(32)
        self.env.update(HF_TOKEN=private, FIRECRAWL_API_KEY=private, HF_MODEL_ID="org/model")
        self.client = self.make_client(
            providers=lambda topic, limits: (AsyncMock(side_effect=ValueError(private)), None)
        )
        await self.start()
        failed = await self.wait_for("failed")
        event_log = (await self.client.get(self.path + "/events")).text
        config = (await self.client.get("/api/config")).text
        self.assertNotIn(private, str(failed) + event_log + config)
        self.assertNotIn(self.token, config)
        self.client.headers.clear()
        self.assertEqual((await self.client.get("/health")).status_code, 200)
        for url, method in [
            ("/api/config", "GET"),
            ("/api/sessions", "GET"),
            ("/api/sessions", "POST"),
            (self.path, "GET"),
            (self.path + "/events", "GET"),
            (self.path + "/report", "GET"),
            (self.path + "/download", "GET"),
            (self.path + "/plan", "POST"),
            (self.path + "/cancel", "POST"),
        ]:
            self.assertEqual((await self.client.request(method, url)).status_code, 401)
        self.assertEqual((await self.client.post("/api/local-demo")).status_code, 404)

    async def test_local_demo_only_bootstrap(self):
        self.client = self.make_client(local_demo=True)
        self.assertEqual((await self.client.get("/api/config")).status_code, 401)
        self.assertEqual((await self.client.post("/api/local-demo")).status_code, 404)
        response = await self.client.post(
            "/api/local-demo", headers={"origin": "http://127.0.0.1:8000", "x-local-demo": "1"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotEqual(response.json()["token"], self.token)
        self.client.headers["Authorization"] = "Bearer " + response.json()["token"]
        self.assertFalse((await self.client.get("/api/config")).json()["live"])
        self.assertEqual(
            (
                await self.client.post("/api/sessions", json={"mode": "live", "topic": TOPIC})
            ).status_code,
            503,
        )

    async def test_simultaneous_starts_and_restart_archive_bound(self):
        responses = await asyncio.gather(
            *(
                self.client.post("/api/sessions", json={"mode": "demo", "topic": TOPIC})
                for _ in range(3)
            )
        )
        self.assertEqual(sorted(r.status_code for r in responses), [202, 409, 409])
        await self.registry.close()
        foreign = self.root / ("a" * 32)
        foreign.mkdir()
        (foreign / "report.md").write_text("not managed", encoding="utf-8")
        self.env["WEB_SESSION_RETENTION"] = "1"
        self.client = self.make_client()
        await self.start()
        self.assertEqual(len(list(self.root.glob("*/.web-session"))), 1)
        self.assertTrue((foreign / "report.md").exists())
