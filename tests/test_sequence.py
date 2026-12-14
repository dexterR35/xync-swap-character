import unittest

from repair_timeline import mask_graph, recipe, render_graph
from sequence_render import validate
from workflow import validate_settings


class StudioTests(unittest.TestCase):
    def test_two_references_and_independent_masks_before_first_generation(self):
        base = dict(
            name="Source_first.mp4",
            source={"name": "source.mp4"},
            result={"frames": 48},
            settings=validate_settings({}),
            mask_key="base",
        )
        key = {"frame": 0, "positive": [[0.35, 0.5]]}
        subjects = [
            {"reference": "a.png", "keys": [key]},
            {"reference": "b.png", "subject": "man in blue", "keys": [key]},
        ]
        checked = []
        spec = recipe({"start": 0, "end": 48, "people": subjects}, base, checked.append, False)
        self.assertEqual(checked, ["a.png", "b.png"])
        masks = mask_graph(base, spec, "a" * 64)
        self.assertEqual(masks["subject_1"]["inputs"]["text"], "man in blue:16")
        for i, ref in enumerate(checked):
            g = render_graph(base, spec, "a" * 64, i, "b" * 32)
            self.assertEqual(g["reference"]["inputs"]["image"], ref)
            self.assertEqual(g["repair_mask"]["inputs"]["layer"], i)

    def test_saved_person_mask_is_range_checked_and_uses_its_own_layer(self):
        base = dict(
            name="Source_first.mp4",
            source={"name": "source.mp4"},
            result={"frames": 48},
            settings=validate_settings({}),
            mask_key="base",
        )
        previous = dict(start=10, end=31, token="d" * 64, spec={"people": [{}, {}]})
        data = dict(
            start=15,
            end=22,
            people=[dict(role="remove", prior_mask={"token": "d" * 64, "layer": 1, "start": 99})],
        )
        parsed = recipe(data, base, self.fail, False, edits=[previous])
        track = mask_graph(base, parsed, "e" * 64)["track_0"]["inputs"]
        self.assertEqual((track["prior"], track["offset"], track["prior_layer"]), ("d" * 64, 5, 1))
        data["end"] = 32
        with self.assertRaises(ValueError):
            recipe(data, base, self.fail, False, edits=[previous])

    def test_removal_and_mask_preview_require_no_reference(self):
        base = {"result": {"frames": 12}}
        spec = dict(
            start=0, end=12, people=[dict(role="remove", keys=[dict(frame=1, positive=[[0.5, 0.4]])])]
        )
        self.assertIsNone(recipe(spec, base, self.fail, False)["people"][0]["reference"])
        spec["people"][0]["role"] = "replace"
        with self.assertRaises(ValueError):
            recipe(spec, base, self.fail, False)
        self.assertIsNone(recipe(spec, base, self.fail, False, require_refs=False)["people"][0]["reference"])

    def test_sequence_rejects_overlaps_and_out_of_bounds_asset_trims(self):
        asset = {"a": {"frames": 48}}
        clip = {"asset": "a", "in": 0, "frames": 24}
        overlay = {**clip, "at": 0, "track": 1, "x": 90, "y": 50, "size": 45, "opacity": 70}
        self.assertEqual(
            len(
                validate({"main": [clip], "overlays": [overlay, {**overlay, "track": 2}]}, asset)["overlays"]
            ),
            2,
        )
        for data in (
            {"main": [clip], "overlays": [overlay, overlay]},
            {"main": [{**clip, "in": 40}], "overlays": []},
            {"main": [clip], "overlays": [{**overlay, "at": 1}]},
        ):
            with self.assertRaises(ValueError):
                validate(data, asset)
