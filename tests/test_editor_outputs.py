import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import repairs
import server
import source_studio
from repair_timeline import mask_token, recipe
from sequence_editor import SequenceEditor
from workflow import validate_settings


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class OutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_original_of_silent_source_matches_swap_audio_layout(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(source_studio, "INPUT", root))
        source = root / "silent.mp4"
        server.media("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "color=blue:s=64x64:r=24:d=1",
                                "-c:v", "libx264", str(source)], 30)
        meta = server.probe_video(source)
        self.assertFalse(meta["has_audio"])
        base = dict(source=dict(name=source.name, **meta), settings={}, result=dict(meta, has_audio=True))
        editor = server.create_app()[server.STATE]["sequence_editor"]
        video = await editor.ensure_original(base, root)
        original = server.probe_video(video)
        self.assertTrue(original["has_audio"])
        self.assertEqual(original["frames"], 24)

    async def test_generated_range_is_applied_and_can_be_reused_or_undone(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        out = root / "output"
        out.mkdir()
        for module, key, folder in [(server, "OUTPUT", out), (repairs, "OUTPUT", out),
                                    (repairs, "PROJECTS", root / "projects"), (repairs, "MASKS", root / "masks"),
                                    (source_studio, "SOURCES", root / "sources")]:
            self.enterContext(patch.object(module, key, folder))
        name = "Source_" + uuid.uuid4().hex + ".mp4"
        source = source_studio.path_for(name)
        source.parent.mkdir(parents=True)
        server.media("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=24:d=2",
                                "-f", "lavfi", "-i", "sine=duration=2", "-c:v", "libx264",
                                "-c:a", "aac", str(source)], 30)
        base = dict(name=name, created=1, source_project=True, source={"name": name, "original_name": "Test"},
                    result=server.probe_video(source), settings=validate_settings({}), mask_key=name)
        repairs.atomic_json(source.with_name("base.json"), base)
        studio = server.create_app()[server.STATE]["repairs"]
        editor = SequenceEditor(studio, server.video_poster, server.remove_input)
        app = web.Application()
        app.add_routes(studio.routes() + editor.routes())
        async with TestClient(TestServer(app)) as client:
            data = dict(start=12, end=36, people=[dict(role="remove", keys=[dict(frame=12, positive=[[.5, .5]])])])
            spec = recipe(data, base, self.fail, False)
            matte = repairs.MASKS / mask_token(base, spec)
            matte.mkdir(parents=True)
            server.media("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "color=black:s=64x64:r=24:d=1",
                                    "-vf", "drawbox=x=20:y=20:w=10:h=10:c=white:t=fill,format=gray",
                                    "-c:v", "ffv1", str(matte / "mask0.mkv")], 30)
            (matte / "ready").write_text("24")
            job = dict(action="generate", state="running", id=uuid.uuid4().hex, spec=spec, revision=0, base=name)
            await studio.run(None, job)
            self.assertEqual(job["state"], "complete")
            record = job["output"]
            self.assertEqual(record["kind"], "Clip")
            self.assertEqual(server.probe_video(out / record["name"])["frames"], 24)
            prefix = "/sequences/" + name
            seq = await (await client.get(prefix)).json()
            take = "take-" + job["id"]
            self.assertEqual(seq["spec"]["main"], [
                {"asset": "edited", "in": 0, "frames": 12},
                {"asset": take, "in": 0, "frames": 24},
                {"asset": "edited", "in": 36, "frames": 12},
            ])
            self.assertEqual(seq["assets"][take]["frames"], 24)
            self.assertEqual((await client.get(seq["assets"][take]["url"])).status, 200)
            seq["spec"]["main"].append({"asset": take, "in": 0, "frames": 24})
            self.assertEqual(seq["edits"], [{"start": 12, "end": 36}])
            saved = await client.post(prefix + "/save", json=dict(version=0, revision=1, **seq["spec"]))
            self.assertEqual(saved.status, 200)
            rendered = await (await client.post(prefix + "/render", json=dict(version=1, revision=1))).json()
            self.assertEqual((await client.get(rendered["output"])).status, 200)
            repair = "/repairs/" + name
            accepted = await (await client.get(repair)).json()
            self.assertEqual(accepted["revision"], 1)
            self.assertIsNone(accepted["candidate"])
            self.assertEqual(accepted["edits"][0]["id"], job["id"])
            self.assertEqual(server.probe_video(repairs.project_folder(base) / accepted["timeline"])["frames"], 48)
            undone = await (await client.post(repair + "/undo", json=dict(revision=1))).json()
            self.assertFalse(undone["edits"])
            self.assertEqual((await client.get(repair + "/take/" + job["id"] + "/patch")).status, 200)
            counts = {r["kind"]: server.probe_video(out / r["name"])["frames"] for r in server.library_records()}
            self.assertEqual(counts, {"Clip": 24, "Sequence": 72})
            # A range editor can send the short clip directly to its parent's media bin.
            parent = "Source_" + uuid.uuid4().hex + ".mp4"
            parent_file = source_studio.path_for(parent)
            parent_file.parent.mkdir(parents=True)
            shutil.copyfile(source, parent_file)
            repairs.atomic_json(parent_file.with_name("base.json"), {**base, "name": parent})
            pbase, pfolder, pproject, pstate = editor.load(parent)
            link = {"name": parent, "start": 5, "end": 48, "cut": editor.render_key(pproject, pstate["spec"])}
            repairs.atomic_json(source.with_name("base.json"), {**base, "parent_edit": link})
            imported = await client.post("/sequences/" + parent + "/import-clip",
                                         json=dict(version=0, revision=0, child=name, clip=job["id"]))
            self.assertEqual(imported.status, 200)
            asset = (await imported.json())["assets"][take]
            self.assertEqual(asset["frames"], 24)
            self.assertEqual((await client.get(asset["url"])).status, 200)
            # The worker must place even if the client's polling tab is closed.
            second = dict(job, id=uuid.uuid4().hex, revision=2, state="running")
            await studio.run(None, second)
            self.assertEqual(second["placed_sequence"], parent)
            parent_url = "/sequences/" + parent
            parent_seq = await (await client.get(parent_url)).json()
            layer, = parent_seq["spec"]["overlays"]
            self.assertEqual((layer["at"], layer["frames"], layer["in"], layer["asset"]),
                             (17, 24, 0, "take-" + second["id"]))
            self.assertEqual(parent_seq["spec"]["main"], pstate["spec"]["main"])
            replacement = dict(second, id=uuid.uuid4().hex, revision=3, state="running")
            await studio.run(None, replacement)
            parent_seq = await (await client.get(parent_url)).json()
            layer, = parent_seq["spec"]["overlays"]
            self.assertEqual(layer["asset"], "take-" + replacement["id"])
            # A recut breaks the frozen range's alignment.
            parent_seq["spec"]["main"][0]["frames"] -= 1
            changed = await client.post(parent_url + "/save", json=dict(version=parent_seq["version"],
                                        revision=parent_seq["revision"], **parent_seq["spec"]))
            self.assertEqual(changed.status, 200)
            stale = dict(job, id=uuid.uuid4().hex, revision=4, state="running")
            await studio.run(None, stale)
            self.assertIn("parent sequence changed", stale["placement_message"])
            self.assertEqual((await (await client.get(parent_url)).json())["spec"], parent_seq["spec"])
