import asyncio
import json
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import web

import engine
import repairs
import server
import source_studio
from workflow import validate_settings


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(server, "OUTPUT", self.folder))
        self.state = server.create_app()[server.STATE]
        self.engine = self.state["engine"]

    async def test_source_list_skips_missing_media_and_unreadable_projects(self):
        self.enterContext(patch.object(source_studio, "SOURCES", self.folder))
        studio = self.state["repairs"]
        for i in range(4):
            name = "Source_" + str(i) * 32 + ".mp4"
            path = source_studio.path_for(name)
            path.parent.mkdir()
            if i != 1:
                path.touch()
            manifest = path.with_name("base.json")
            base = dict(name=name, created=i, source_project=True, source={"name": "a.mp4", "original_name": "A"},
                        result={"frames": 48}, settings={}, mask_key=name)
            repairs.atomic_json(manifest, base if i != 2 else {})
            if i == 3:
                manifest.write_text("{", encoding="utf-8")
        response = await studio.list_sources(None)
        self.assertEqual(json.loads(response.text), [
            {"name": "Source_" + "0" * 32 + ".mp4", "title": "A", "created": 0}
        ])
        with self.assertRaises(web.HTTPNotFound):
            studio.read(name)
        # A partial listing must never authorize cleanup of potentially shared uploads.
        with self.assertRaises(json.JSONDecodeError):
            list(source_studio.records())

    async def test_frozen_edits_cannot_land_on_a_reused_swap_filename(self):
        self.enterContext(patch.object(repairs, "PROJECTS", self.folder / "projects"))
        editor = self.state["sequence_editor"]
        base = dict(name="Swap_00001_.mp4", created=3, mask_key="new", source={"name": "new.mp4"},
                    result={"frames": 48, "has_audio": False}, settings={})
        path = self.folder / base["name"]
        path.touch()
        server.save_json(path.with_suffix(".json"), base)
        _, _, project, state = editor.load(base["name"])
        parent = dict(name=base["name"], start=0, end=48, cut=editor.render_key(project, state["spec"]))
        child = dict(base, name="Source_" + "e" * 32 + ".mp4", created=2, source_project=True)
        for link in (parent, dict(parent, created=1)):
            child["parent_edit"] = link
            with self.assertRaises(web.HTTPConflict):
                await editor.place_generated(child, self.folder, dict(start=0, end=24), "a" * 32)
            self.assertNotIn("parent_edit", editor.studio.public(child, project)["base"])
        self.assertEqual(editor.load(base["name"])[3]["spec"]["overlays"], [])

    async def test_engine_status_requests_share_one_inflight_check(self):
        self.engine._read_status = AsyncMock(return_value={"ready": True})
        results = await asyncio.gather(self.engine.status(), self.engine.status())
        self.assertEqual(results, [{"ready": True}] * 2)
        self.engine._read_status.assert_awaited_once()
        await self.engine.status()
        self.assertEqual(self.engine._read_status.await_count, 2)

    def test_out_of_memory_error_with_only_exception_type(self):
        history = {"status": {"messages": [["execution_error", {"exception_type": "torch.cuda.OutOfMemoryError"}]]}}
        self.assertIn("480", server.error_message(history, "person"))
        self.assertIn("Window frames", engine.execution_errors(history)[0])

    def test_interrupted_editor_export_and_reused_project_name(self):
        source = self.folder / "render.mp4"
        source.write_bytes(b"first render")
        base = dict(name="Swap_00001_.mp4", created=1, source={"name": "a.mp4"}, settings={}, result={})
        with patch.object(server, "video_poster", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                server.publish_editor_output(source, "Sequence", base, "key", 24)
        self.assertEqual(list(self.folder.glob("Swap_*")), [])
        with patch.object(server, "video_poster"):
            first = server.publish_editor_output(source, "Sequence", base, "key", 24)
            source.unlink()
            source.write_bytes(b"second render")
            second = server.publish_editor_output(source, "Sequence", dict(base, created=2), "key", 24)
        self.assertNotEqual(first["name"], second["name"])
        self.assertEqual((self.folder / first["name"]).read_bytes(), b"first render")
        self.assertEqual((self.folder / second["name"]).read_bytes(), b"second render")

    async def test_deleted_project_does_not_link_to_reused_filename(self):
        base = dict(name="Swap_00001_.mp4", created=1, source={"name": "a.mp4"}, settings={}, result={})
        clip = dict(base, kind="Clip", name="Swap_Clip_" + "a" * 32 + ".mp4",
                    project=base["name"], created=2)
        for record in (base, clip):
            path = self.folder / record["name"]
            path.touch()
            server.save_json(path.with_suffix(".json"), record)

        async def available():
            response = await server.library(SimpleNamespace(query={}))
            items = json.loads(response.text)["items"]
            return next(item["project_available"] for item in items if item.get("kind"))

        self.assertTrue(await available())
        original = self.folder / base["name"]
        original.unlink()
        self.assertFalse(await available())
        original.touch()
        server.save_json(original.with_suffix(".json"), dict(base, created=3))
        self.assertFalse(await available())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    async def test_worker_discards_cancelled_and_incomplete_videos_and_continues(self):
        work = self.folder / "swap_work"
        work.mkdir()
        video = self.folder / "sample.mp4"
        server.media("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=24:d=1",
                                "-c:v", "libx264", str(video)], 30)
        jobs = self.state["jobs"]
        for digit in "123":
            key = digit * 32
            jobs[key] = dict(id=key, state="queued", kind="swap", created=time.time(),
                             source={"name": "source.mp4"}, reference={"name": "ref.png"},
                             mask_key="m", settings=validate_settings({"operation": "motion"}),
                             estimate={"frames": 24})
            self.state["queue"].append(key)

        async def execute(graph, job, on_event):
            prefix = graph["save"]["inputs"]["filename_prefix"]
            target = self.folder / (prefix + "_00001_.mp4")
            shutil.copyfile(video, target)
            if job["id"].startswith("1"):
                job["state"] = "cancelling"
            expected = 48 if job["id"].startswith("2") else 24
            return {"status": {"completed": True}, "outputs": {
                "save": {"images": [{"type": "output", "filename": target.name, "subfolder": target.parent.name}]},
                "finish": {"h3_relay_report": [json.dumps({"delivered_frames": expected})]},
            }}

        self.engine.execute = execute
        self.state["wake"].set()
        with self.assertLogs(server.LOG, "ERROR") as errors:
            worker = asyncio.create_task(server.work(self.state))
            try:
                async with asyncio.timeout(15):
                    while self.state["wake"].is_set():
                        await asyncio.sleep(.02)
            finally:
                worker.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await worker
        self.assertIn("incomplete", errors.output[0])
        self.assertEqual([job["state"] for job in jobs.values()], ["cancelled", "failed", "complete"])
        self.assertEqual(list(work.iterdir()), [])
        self.assertEqual([r["name"] for r in server.library_records()], ["Swap_00001_.mp4"])
        self.assertEqual(server.probe_video(self.folder / "Swap_00001_.mp4")["frames"], 24)
