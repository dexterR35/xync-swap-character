import importlib.util
from pathlib import Path
import unittest
import shutil
import tempfile

import av
import cv2
import numpy as np

from repair_timeline import mask_graph, recipe, render_graph
from workflow import validate_settings
from repair_timeline import composite
from server import media, probe_video

module = importlib.util.spec_from_file_location(
    "swap_matte", Path(__file__).resolve().parents[1] / "comfy_nodes/xync_swap_target/matte.py")
matte = importlib.util.module_from_spec(module)
module.loader.exec_module(matte)


class MaskBlendingTests(unittest.TestCase):
    def test_edit_region_and_feather_retain_hair_shoe_extensions(self):
        body = np.zeros((240, 240), dtype=bool)
        body[85:155, 110:130] = True
        authored, edit, alpha = matte.layer_regions(
            [body], [dict(role="replace", grow=4, edit_growth=64, feather=12)])[0]
        # A generated shoe extending 35 px past the source belongs to the H3 edit.
        self.assertFalse(authored[150, 164])
        self.assertTrue(edit[150, 164])
        self.assertEqual(alpha[150, 164], 255)
        self.assertTrue(np.any((alpha > 0) & (alpha < 255)))
        self.assertEqual(alpha[0, 0], 0)
        self.assertFalse(np.any((alpha[120, 130:].astype(int)[1:] -
                                 alpha[120, 130:].astype(int)[:-1]) > 0))

    def test_protected_target_and_absence_survive_growth_and_feather(self):
        person = np.zeros((120, 180), dtype=bool)
        person[20:100, 25:45] = True
        protected = np.zeros_like(person)
        protected[25:100, 65:85] = True
        layers = [dict(role="replace", grow=4, edit_growth=64, feather=12), dict(role="protect", grow=4)]
        regions = matte.layer_regions([person, protected], layers)
        blocked = regions[1][0]
        self.assertFalse(regions[0][1][blocked].any())
        self.assertFalse(regions[0][2][blocked].any())
        empty = matte.layer_regions([np.zeros_like(person)], layers[:1])[0]
        self.assertFalse(any(region.any() for region in empty))

    def test_corrected_tracks_transition_gradually_and_recover_one_lost_direction(self):
        left = np.zeros((70, 90), dtype=bool)
        right = left.copy()
        left[10:60, 20:40] = True
        right[10:60, 28:48] = True
        widths = []
        for weight in np.linspace(0, 1, 21):
            mask = matte.between_tracks(left, right, weight)
            widths.append(np.where(mask)[1].mean())
        self.assertTrue(np.all(np.diff(widths) >= 0))
        self.assertLessEqual(max(np.diff(widths)), 1)
        np.testing.assert_array_equal(matte.between_tracks(left, np.zeros_like(left), .8), left)

    def test_expanding_first_replacement_keeps_second_targets_core(self):
        first = np.zeros((90, 100), dtype=bool)
        second = first.copy()
        first[10:80, 20:40] = True
        second[10:80, 45:65] = True
        regions = matte.layer_regions([first, second], [
            dict(role="replace", grow=20, edit_growth=64, feather=12),
            dict(role="replace", grow=4, edit_growth=64, feather=12)])
        self.assertFalse(regions[0][0][second].any())
        self.assertTrue(regions[1][0][second].all())
        self.assertFalse(regions[0][1][second].any())
        self.assertFalse(regions[0][2][second].any())
        # A red exclusion click can protect a bystander without a separate node.
        single = matte.layer_regions([first], [
            dict(role="replace", grow=4, edit_growth=64, feather=12)], [second])[0]
        self.assertFalse(single[1][second].any())
        self.assertFalse(single[2][second].any())

    def test_motion_alignment_fills_one_frame_dropout_without_trailing_the_subject(self):
        rng = np.random.default_rng(42)
        first = rng.integers(0, 256, (128, 128), dtype=np.uint8)
        mask = np.zeros(first.shape, dtype=bool)
        mask[35:90, 30:65] = True
        def move(image, dx):
            return cv2.warpAffine(image, np.float32([[1, 0, dx], [0, 1, 0]]), (128, 128))
        middle = move(first, 3)
        last = move(first, 6)
        expected = move(mask.astype("uint8"), 3).astype(bool)
        result = matte.stable_frame(mask, np.zeros_like(mask), move(mask.astype("uint8"), 6).astype(bool),
                                    first, middle, last)
        self.assertGreater((result & expected).sum() / (result | expected).sum(), .95)

    def test_generation_and_compositing_use_distinct_regions_and_explicit_frames_stay_exact(self):
        base = dict(name="source", mask_key="base", source={"name": "drive.mp4"},
                    settings=validate_settings({}), result={"frames": 48})
        data = dict(start=0, end=48, people=[
            dict(reference="a.png", grow=4, keys=[dict(frame=0, positive=[[.5, .5]])]),
            dict(reference="b.png", target_type="object", subject="backpack",
                 keys=[dict(frame=0, positive=[[.8, .5]], negative=[[.2, .5]])]),
        ])
        import json
        spec = recipe(data, base, lambda name: None, False)
        masks = mask_graph(base, spec, "a" * 64)
        layers = json.loads(masks["repair_masks"]["inputs"]["layers"])
        self.assertEqual(masks["track_1"]["inputs"]["exclusion_conditioning"], ["exclusion_subject", 0])
        self.assertEqual(masks["repair_masks"]["inputs"]["exclusion1"], ["track_1", 1])
        self.assertEqual([layer["edit_growth"] for layer in layers], [64, 64])
        for index in range(2):
            graph = render_graph(base, spec, "a" * 64, index, "job")
            self.assertEqual(graph["repair_mask"]["inputs"]["kind"], "edit")
            self.assertEqual(graph["video"]["inputs"]["images"], ["finish", 0])
            if index == 0:
                self.assertIn("reference footwear", graph["reference_conditioning"]["inputs"]["prompt"])
            for node in graph.values():
                for value in node["inputs"].values():
                    if isinstance(value, list):
                        self.assertIn(value[0], graph)
        data["people"][0].update(frame_only=True, keys=[dict(frame=0, strokes=[
            dict(include=True, radius=.1, path=[[.5, .5]])])])
        spec = recipe(data, base, lambda name: None, False)
        layers = json.loads(mask_graph(base, spec, "a" * 64)["repair_masks"]["inputs"]["layers"])
        self.assertNotIn("feather", layers[0])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_encoded_soft_alpha_keeps_generated_extensions_and_blends_edges(self):
        body = np.zeros((128, 192), dtype=bool)
        body[30:100, 25:45] = True
        alpha = matte.layer_regions([body], [dict(role="replace", grow=4, edit_growth=32, feather=12)])[0][2]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, value in (("base", (255, 0, 0)), ("generated", (0, 0, 255))):
                image = np.full((128, 192, 3), value, dtype=np.uint8)
                cv2.imwrite(str(root / (name + ".png")), image)
                media("ffmpeg", ["-v", "error", "-loop", "1", "-i", str(root / (name + ".png")),
                                 "-t", "0.25", "-r", "24", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                 str(root / (name + ".mp4"))], 30)
            cv2.imwrite(str(root / "alpha.png"), alpha)
            mask = root / "alpha.mkv"
            media("ffmpeg", ["-v", "error", "-loop", "1", "-i", str(root / "alpha.png"),
                             "-t", "0.25", "-r", "24", "-c:v", "ffv1", "-pix_fmt", "gray", str(mask)], 30)
            output = root / "result.mp4"
            composite(media, root / "base.mp4", 0, 6, [(root / "generated.mp4", mask)], output)
            self.assertEqual(probe_video(output)["frames"], 6)
            with av.open(str(output)) as container:
                frame = next(container.decode(video=0)).to_ndarray(format="rgb24")
            # Generated extension 25 px outside the selected body remains red.
            self.assertGreater(frame[60, 69, 0], 220)
            # The outer edge smoothly mixes red generation and blue source.
            self.assertTrue(40 < frame[60, 97, 0] < 220)
            self.assertGreater(frame[60, 145, 2], 220)
