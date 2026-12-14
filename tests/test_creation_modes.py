import unittest
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import server
from repair_timeline import render_graph
from workflow import build_workflow, validate_settings


class CreationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        state = server.create_app()[server.STATE]
        self.state = state
        state["engine"].status = AsyncMock(return_value={"creation_ready": {"motion": True}})
        app = web.Application()
        app[server.STATE] = state
        app.add_routes([web.post("/batches", server.submit), web.post("/jobs", server.submit)])
        self.client = TestClient(TestServer(app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

        def find(name, extensions):
            if name == "drive.mp4" and extensions == server.VIDEO_EXT:
                return {"name": name, "original_name": name, "width": 256, "height": 192, "duration": 2}
            if name in ("first.png", "next.png", "coat.png") and extensions == server.IMAGE_EXT:
                return {"name": name, "original_name": name}
            raise web.HTTPBadRequest(text="Missing input")

        self.enterContext(patch.object(server, "input_record", find))
        self.setup = dict(source="drive.mp4", reference="first.png", versions=3,
                          variant_references=["next.png"], seed=str(2**64 - 1), operation="motion",
                          reference_nodes=[{"name": "coat.png", "role": "Outfit"}])

    async def test_batch_versions_retain_settings_and_reference_ownership(self):
        response = await self.client.post("/batches", json=self.setup)
        self.assertEqual(response.status, 202)
        jobs = (await response.json())["items"]
        self.assertEqual([j["settings"]["seed"] for j in jobs], [str(2**64 - 1), "0", "1"])
        self.assertEqual([j["reference"]["name"] for j in jobs], ["first.png", "next.png", "first.png"])
        self.assertEqual([j["ahead"] for j in jobs], [0, 1, 2])
        self.assertEqual(len({j["batch"]["id"] for j in jobs}), 1)
        self.assertEqual(server.referenced_names(jobs[1]), {"drive.mp4", "next.png", "coat.png"})

    async def test_batch_rejects_all_versions_on_invalid_input_or_capacity(self):
        for update in ({"versions": 9}, {"variant_references": ["absent.png"]},
                       {"reference_nodes": [{"role": "invalid", "name": "coat.png"}]}):
            response = await self.client.post("/batches", json={**self.setup, **update})
            self.assertEqual(response.status, 400)
            self.assertFalse(self.state["queue"])
        self.state["queue"].extend(str(i) for i in range(18))
        response = await self.client.post("/batches", json=self.setup)
        self.assertEqual(response.status, 503)
        self.assertEqual(len(self.state["queue"]), 18)
        self.assertFalse(self.state["jobs"])

    def test_graph_paths_and_legacy_default(self):
        for operation in ("character", "object", "motion"):
            settings = validate_settings({"operation": operation, "clip_start": .25, "clip_end": 1})
            settings["reference_nodes"] = self.setup["reference_nodes"]
            graph = build_workflow("drive.mp4", "first.png", settings, 18)
            for node in graph.values():
                for value in node["inputs"].values():
                    if isinstance(value, list):
                        self.assertIn(value[0], graph)
            self.assertEqual(graph["reference_conditioning"]["inputs"]["ref_images.ref_image_1"], ["reference_1", 0])
            self.assertIn("<Picture 2>", graph["reference_conditioning"]["inputs"]["prompt"])
            self.assertEqual("adapter" in graph, operation == "character")
            self.assertEqual("sam" in graph, operation != "motion")
            self.assertEqual("object_composite" in graph, operation == "object")
        self.assertEqual(validate_settings({})["operation"], "character")

    def test_mask_editor_uses_each_nodes_model_and_references(self):
        source = {"source": {"name": "drive.mp4"}, "settings": validate_settings({"operation": "motion"})}
        source["settings"]["reference_nodes"] = self.setup["reference_nodes"]
        spec = {"start": 2, "end": 20, "people": [
            {"reference": "first.png"},
            {"reference": "next.png", "extra_references": ["coat.png"], "target_type": "object"},
        ]}
        person = render_graph(source, spec, "mask", 0, "job")
        obj = render_graph(source, spec, "mask", 1, "job")
        self.assertIn("adapter", person)
        self.assertNotIn("reference_1", person)
        self.assertNotIn("adapter", obj)
        self.assertNotIn("object_composite", obj)
        self.assertEqual(obj["video"]["inputs"]["images"], ["finish", 0])
        self.assertEqual(obj["repair_mask"]["inputs"]["kind"], "edit")
        self.assertEqual(obj["repair_mask"]["inputs"]["layer"], 1)
        self.assertIn("outfit reference", obj["reference_conditioning"]["inputs"]["prompt"])
