"""Run with python -m unittest discover -s tests -v. No provider or model required."""

import asyncio
import json
import multiprocessing
import shutil
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path
from unittest.mock import patch

import httpx

import app as api
from tests.fake_worker import fake_worker

HEADERS = {"X-Workbench-Request": "1"}


class JobTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(
            api, JOBS_DIR=root / "jobs", SETTINGS_FILE=root / "settings.json",
            DESKTOP_TOKEN=b"", jobs={}, tasks={}, worker_main=fake_worker,
        ))
        self.client = await self.enterAsyncContext(httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api.app), base_url="http://127.0.0.1",
        ))
        self.lifespan = await self.enterAsyncContext(AsyncExitStack())
        await self.restart()

    async def restart(self):
        async with asyncio.timeout(8):
            await self.lifespan.aclose()
            await self.lifespan.enter_async_context(api.app.router.lifespan_context(api.app))

    async def submit(self, name, **options):
        response = await self.client.post(
            "/api/jobs", headers=HEADERS,
            data={"source": "upload", "mode": "free", **options},
            files={"pdf": (f"{name}.pdf", api.SAMPLE_PDF.read_bytes(), "application/pdf")},
        )
        self.assertEqual(response.status_code, 202, response.text)
        job = response.json()
        self.assertEqual(job["pageCount"], 1)
        return job["id"]

    async def wait_for(self, job_id, state, *, progress=None):
        async with asyncio.timeout(12):
            while True:
                response = await self.client.get(f"/api/jobs/{job_id}")
                self.assertEqual(response.status_code, 200, response.text)
                job = response.json()
                if job["state"] == state and (progress is None or job["progress"] == progress):
                    return job
                self.assertIn(job["state"], ("queued", "running"), job)
                await asyncio.sleep(0.05)

    async def cancel(self, job_id, expected="cancelled"):
        async with asyncio.timeout(8):
            response = await self.client.post(f"/api/jobs/{job_id}/cancel", headers=HEADERS)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["state"], expected)

    def assert_worker_stopped(self, job_id):
        pid = int((api.JOBS_DIR / job_id / "worker.pid").read_text(encoding="ascii"))
        self.assertNotIn(pid, [child.pid for child in multiprocessing.active_children()])

    async def test_cancel_stalled_translation_releases_next_job(self):
        first = await self.submit("hang")
        await self.wait_for(first, "running", progress=42)
        second = await self.submit("下一篇")
        await self.wait_for(second, "queued")
        unauthorized = await self.client.post(f"/api/jobs/{first}/cancel")
        self.assertEqual(unauthorized.status_code, 400)
        await asyncio.gather(self.cancel(first), self.cancel(first))
        await self.cancel(first)
        await self.wait_for(second, "done", progress=100)
        self.assert_worker_stopped(first)
        await self.cancel(second, expected="done")
        self.assertEqual((await self.client.get(f"/api/jobs/{first}/translated")).status_code, 404)
        self.assertEqual((await self.client.get(f"/api/jobs/{first}/original")).content, api.SAMPLE_PDF.read_bytes())
        await self.restart()
        history = (await self.client.get("/api/history")).json()
        self.assertEqual({job["id"]: job["state"] for job in history}, {first: "cancelled", second: "done"})

    async def test_cancel_queued_job_does_not_start_it_or_interrupt_running_job(self):
        running = await self.submit("hang")
        await self.wait_for(running, "running", progress=42)
        queued = await self.submit("skip")
        await self.cancel(queued)
        await self.wait_for(running, "running", progress=42)
        await self.cancel(running)
        await self.wait_for(await self.submit("next"), "done")
        await self.wait_for(queued, "cancelled")
        self.assertFalse((api.JOBS_DIR / queued / "worker.pid").exists())

    async def test_repeated_identical_progress_cannot_extend_cloud_timeout(self):
        with patch.object(api, "CLOUD_IDLE_SECONDS", 4.0):
            first = await self.submit("repeat")
            await self.wait_for(first, "running", progress=42)
            second = await self.submit("after_timeout")
            failed = await self.wait_for(first, "error")
            self.assertIn("超时", failed["message"])
            await self.wait_for(second, "done")
            self.assert_worker_stopped(first)

    async def test_shutdown_stops_worker_and_interrupts_the_queue(self):
        running = await self.submit("hang")
        await self.wait_for(running, "running", progress=42)
        queued = await self.submit("queued")
        await self.restart()
        self.assert_worker_stopped(running)
        await self.wait_for(running, "interrupted")
        await self.wait_for(queued, "interrupted")
        self.assertFalse((api.JOBS_DIR / queued / "worker.pid").exists())
        await self.wait_for(await self.submit("reopened"), "done")

    async def test_worker_failures_do_not_publish_partial_results_or_block_queue(self):
        for scenario in ("crash", "error", "missing", "unchanged"):
            with self.subTest(scenario=scenario):
                failed = await self.wait_for(await self.submit(scenario), "error")
                self.assertNotIn("translated", failed)
                self.assertNotIn("dual", failed)
                if scenario == "error":
                    self.assertIn("限流", failed["message"])
                if scenario == "unchanged":
                    self.assertIn("未生成可见的中文译文", failed["message"])
        await self.wait_for(await self.submit("recovered"), "done")

    async def test_relay_error_ends_job_even_if_engine_never_returns(self):
        first = await self.submit("relay_failed")
        second = await self.submit("next")
        failed = await self.wait_for(first, "error")
        self.assertIn("限流", failed["message"])
        self.assert_worker_stopped(first)
        await self.wait_for(second, "done")

    async def test_attachments_and_inline_reader_after_restart(self):
        job_id = await self.submit("论文")
        await self.wait_for(job_id, "done")
        await self.restart()
        for base in ("/api/sample", f"/api/jobs/{job_id}"):
            for kind in ("translated", "dual"):
                response = await self.client.get(f"{base}/{kind}?download=1")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["content-type"], "application/pdf")
                self.assertTrue(response.headers["content-disposition"].startswith("attachment"))
                self.assertEqual(response.content, api.SAMPLE_FILES[kind].read_bytes())
            inline = await self.client.get(f"{base}/translated")
            self.assertTrue(inline.headers["content-disposition"].startswith("inline"))
        record = api.JOBS_DIR / job_id / "record.json"
        (record.parent / json.loads(record.read_text(encoding="utf-8"))["outputs"]["dual"]).unlink()
        broken = await self.wait_for(job_id, "error")
        self.assertNotIn("translated", broken)

    async def test_abandoned_records_are_recoverable_as_originals(self):
        for state, job_id in (("running", "a" * 32), ("queued", "b" * 32)):
            directory = api.JOBS_DIR / job_id
            directory.mkdir(parents=True)
            shutil.copyfile(api.SAMPLE_PDF, directory / "source.pdf")
            api.Job(job_id, "older.pdf", directory, 1, "free", state=state).save()
            job = await self.wait_for(job_id, "interrupted")
            original = await self.client.get(job["original"])
            self.assertEqual(original.content, api.SAMPLE_PDF.read_bytes())

    async def test_invalid_pdf_does_not_enter_queue(self):
        response = await self.client.post(
            "/api/jobs", headers=HEADERS, data={"source": "upload", "mode": "free"},
            files={"pdf": ("broken.pdf", b"not a PDF", "application/pdf")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual((await self.client.get("/api/history")).json(), [])

    async def test_custom_key_is_not_persisted_or_returned(self):
        key = "synthetic-test-key"
        settings = {"mode": "custom", "base_url": "https://example.invalid/v1", "model": "test"}
        saved = await self.client.put("/api/settings", headers=HEADERS, json={**settings, "api_key": key})
        self.assertEqual(saved.status_code, 200)
        job_id = await self.submit("custom", api_key=key, **settings)
        job = await self.wait_for(job_id, "done")
        self.assertNotIn(key, json.dumps(job))
        self.assertNotIn(key, (await self.client.get("/api/history")).text)
        for file in (api.SETTINGS_FILE, api.JOBS_DIR / job_id / "record.json"):
            self.assertNotIn(key, file.read_text(encoding="utf-8"))
