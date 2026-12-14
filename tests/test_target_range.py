import unittest

from workflow import build_workflow, estimate, validate_settings


class TargetRangeTests(unittest.TestCase):
    source = {"width": 512, "height": 288, "duration": 30}

    def test_middle_excerpt_is_identical_in_preview_and_render(self):
        settings = validate_settings(dict(clip_start=10, clip_end=20, selection="point",
                                          anchor_frame=120, point_x=.78, point_y=.43))
        frames = estimate(self.source, settings)["frames"]
        self.assertEqual(frames, 240)
        preview = build_workflow("source.mp4", None, settings, frames, mask_only=True)
        render = build_workflow("source.mp4", "person.png", settings, frames)
        for key in ("slice", "prepare", "first_frame", "detect", "track", "expand_mask"):
            self.assertEqual(render[key], preview[key])
        self.assertEqual(render["slice"]["inputs"]["start_time"], 10)
        self.assertEqual(render["slice"]["inputs"]["duration"], 10)
        self.assertEqual(render["first_frame"]["inputs"]["batch_index"], 120)
        self.assertEqual(render["subject"]["inputs"]["text"], "person:16")
        self.assertEqual(render["finish"]["inputs"]["source_audio"], ["prepare", 1])

    def test_clip_boundaries_and_last_selectable_frame(self):
        for point in (0, 239):
            settings = validate_settings(dict(clip_start=20, selection="point", anchor_frame=point, point_x=0, point_y=1))
            self.assertEqual(estimate(self.source, settings)["frames"], 240)
        for case in (dict(clip_start=20, clip_end=19), dict(clip_end=31), dict(clip_start=30),
                     dict(clip_start=10, clip_end=10.01), dict(selection="point", point_x=0, point_y=0)):
            with self.subTest(case=case), self.assertRaises(ValueError):
                estimate(self.source, validate_settings(case))
        settings["anchor_frame"] = 240
        with self.assertRaises(ValueError):
            estimate(self.source, settings)

    def test_old_length_and_automatic_selection(self):
        settings = validate_settings(dict(duration_seconds=10))
        frames = estimate(self.source, settings)["frames"]
        self.assertEqual(frames, 240)
        graph = build_workflow("source.mp4", None, settings, frames, mask_only=True)
        self.assertNotIn("slice", graph)
        self.assertEqual(graph["prepare"]["inputs"]["duration_seconds"], 10)
        self.assertEqual(graph["select"]["class_type"], "H3RelaySelectMask")
        self.assertEqual(graph["first_frame"]["inputs"]["batch_index"], 0)
