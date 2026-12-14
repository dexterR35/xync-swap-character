import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from sequence_render import render


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class ExportTests(unittest.TestCase):
    def test_overlay_boundaries_audio_and_exact_24fps_clock(self):
        def media(tool, args, timeout):
            return subprocess.run([tool, *args], capture_output=True, check=True, timeout=timeout).stdout

        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            main, overlay = folder / "main.mp4", folder / "overlay.png"
            media(
                "ffmpeg",
                [
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=red:s=64x64:r=24:d=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=400:duration=1",
                    "-c:v",
                    "libx264",
                    "-c:a",
                    "aac",
                    str(main),
                ],
                30,
            )
            media(
                "ffmpeg",
                ["-v", "error", "-f", "lavfi", "-i", "color=lime:s=32x32", "-frames:v", "1", str(overlay)],
                30,
            )
            assets = {"main": {"audio": True, "path": main}, "top": {"still": True, "path": overlay}}
            clip = {"asset": "main", "in": 1, "frames": 7}
            spec = {
                "main": [clip, {**clip, "in": 9, "frames": 11}],
                "overlays": [
                    {
                        "asset": "top",
                        "in": 0,
                        "frames": 6,
                        "at": 5,
                        "track": 1,
                        "size": 50,
                        "x": 0,
                        "y": 0,
                        "opacity": 100,
                    }
                ],
            }
            out = folder / "export.mp4"
            render(media, spec, assets, 64, 64, out)
            streams = json.loads(
                media("ffprobe", ["-v", "error", "-show_streams", "-of", "json", str(out)], 30)
            )["streams"]
            video = next(s for s in streams if s["codec_type"] == "video")
            self.assertEqual((int(video["nb_frames"]), video["avg_frame_rate"]), (18, "24/1"))
            self.assertTrue(any(s["codec_type"] == "audio" for s in streams))
            pixels = media(
                "ffmpeg",
                [
                    "-v",
                    "error",
                    "-i",
                    str(out),
                    "-an",
                    "-pix_fmt",
                    "rgb24",
                    "-threads",
                    "1",
                    "-f",
                    "rawvideo",
                    "pipe:1",
                ],
                30,
            )
            for i in range(18):
                off = (i * 64 * 64 + 4 * 64 + 4) * 3
                r, g, _ = pixels[off : off + 3]
                self.assertEqual(g > r, 5 <= i < 11, f"Overlay boundary at frame {i}")
