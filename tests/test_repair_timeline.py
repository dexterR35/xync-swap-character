import unittest

from repair_timeline import mask_graph, mask_token, recipe, render_graph, visible_segments
from workflow import validate_settings


class RepairTests(unittest.TestCase):
    def setUp(self):
        self.base = {
            "name": "Swap_00001_.mp4",
            "mask_key": "a" * 64,
            "source": {"name": "source.mp4"},
            "settings": validate_settings({"clip_start": 10, "clip_end": 20}),
            "result": {"frames": 240},
        }
        self.data = {
            "start": 24,
            "end": 48,
            "people": [
                {
                    "reference": "a.png",
                    "keys": [{"frame": 36, "positive": [[0.4, 0.5]], "negative": [[0.7, 0.5]]}],
                },
                {"role": "protect", "keys": [{"frame": 24, "positive": [[0.7, 0.5]]}]},
            ],
        }

    def parse(self):
        return recipe(self.data, self.base, lambda name: None, False)

    def test_correct_source_time_local_keys_and_one_reference(self):
        spec = self.parse()
        graph = mask_graph(self.base, spec, "a" * 64)
        self.assertEqual(graph["slice"]["inputs"]["start_time"], 11)
        self.assertEqual(graph["slice"]["inputs"]["duration"], 1)
        import json

        self.assertEqual(json.loads(graph["track_0"]["inputs"]["keys"])[0]["frame"], 12)
        self.assertEqual(graph["repair_masks"]["inputs"]["mask1"], ["track_1", 0])
        graph = render_graph(self.base, spec, "a" * 64, 0, "f" * 32)
        self.assertEqual(graph["reference"]["inputs"]["image"], "a.png")
        self.assertEqual(graph["window"]["inputs"]["mask"], ["repair_mask", 0])
        self.assertNotIn("track", graph)

    def test_out_exclusive_and_exclude_requires_seed(self):
        self.data["people"][0]["keys"][0]["frame"] = 48
        with self.assertRaises(ValueError):
            self.parse()
        self.data["people"][0]["keys"][0].update(frame=36, positive=[])
        with self.assertRaises(ValueError):
            self.parse()
        self.data["people"][0]["keys"][0]["strokes"] = [
            {"include": True, "radius": 0.02, "path": [[0.3, 0.4]]}
        ]
        self.assertEqual(len(self.parse()["people"]), 2)

    def test_partial_overlaps_later_edit_wins_and_context_is_exact(self):
        edits = [(1, 8, "A"), (3, 5, "B")]
        self.assertEqual(
            visible_segments("base", 10, edits),
            [["base", 0, 1], ["A", 0, 2], ["B", 0, 2], ["A", 4, 3], ["base", 8, 2]],
        )
        self.assertEqual(visible_segments("base", 10, edits, 4, 7), [["B", 1, 1], ["A", 4, 2]])

    def test_original_mask_requires_available_asset(self):
        self.data["people"][0].update(use_original=True, keys=[])
        with self.assertRaises(ValueError):
            self.parse()
        spec = recipe(self.data, self.base, lambda name: None, True)
        self.assertTrue(spec["people"][0]["use_original"])

    def test_prompts_and_reference_slots_are_per_person_and_reuse_masks(self):
        first, second = self.data["people"]
        second.update(role="replace", reference="other.png", prompt="Use the blue jacket.")
        initial = self.parse()
        first.update(extra_references=["side.png", "back.png"], prompt="Match <Picture 2>.")
        checked = []
        spec = recipe(self.data, self.base, checked.append, False)
        self.assertEqual(checked, ["a.png", "side.png", "back.png", "other.png"])
        self.assertEqual(mask_token(self.base, spec), mask_token(self.base, initial))
        for i, refs in enumerate([checked[:3], checked[3:]]):
            graph = render_graph(self.base, spec, "a" * 64, i, "b" * 32)
            inputs = graph["reference_conditioning"]["inputs"]
            links = [link[0] for key, link in inputs.items() if key.startswith("ref_images.")]
            self.assertEqual([graph[node]["inputs"]["image"] for node in links], refs)
            self.assertEqual(inputs["prompt"], spec["people"][i]["prompt"])

    def test_each_frame_can_have_an_independent_mask_without_sam(self):
        self.base["result"]["frames"] = 300
        stroke = dict(include=True, radius=0.1, path=[[0.4, 0.4]])
        person = dict(role="remove", frame_only=True, keys=[dict(frame=i, strokes=[stroke]) for i in range(300)])
        spec = recipe(dict(start=0, end=300, people=[person]), self.base, self.fail, False)
        graph = mask_graph(self.base, spec, "a" * 64)
        self.assertNotIn("sam", graph)
        self.assertNotIn("model", graph["track_0"]["inputs"])
        self.assertEqual(graph["track_0"]["inputs"]["mode"], "individual frames")
