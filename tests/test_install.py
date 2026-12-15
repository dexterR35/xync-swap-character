import hashlib
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import modelhub
from workflow import ROOT


class InstallTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("powershell.exe"), "Windows PowerShell required")
    def test_fresh_install_can_budget_large_models(self):
        # Exercise the actual installer in an empty fixture. Stop at the first model download.
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("install.ps1", "models.json"):
            shutil.copyfile(ROOT / name, root / name)
        portable = root / "portable"
        relay = portable / "ComfyUI" / "custom_nodes" / "h3-relay"
        relay.mkdir(parents=True)
        (relay / "__init__.py").touch()
        (relay / "pyproject.toml").write_text('version = "2.0.2"')
        (portable / "ComfyUI" / "comfyui_version.py").write_text('__version__ = "0.45.0"')
        (portable / "python_embeded").mkdir()
        (portable / "python_embeded" / "python.exe").touch()
        for tool in ("ffmpeg.exe", "ffprobe.exe"):
            (root / tool).touch()
        script = """
        $env:XYNC_SWAP_COMFY_DIR = (Resolve-Path portable).Path
        $env:SWAP_FFMPEG_DIR = $PWD.Path
        function nvidia-smi.exe { $global:LASTEXITCODE = 0; '24576' }
        function curl.exe { throw 'Reached first download' }
        try { & ./install.ps1 } catch { Write-Output $_.Exception.Message }
        """
        run = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                              "-Command", script],
                             cwd=root, capture_output=True, text=True, timeout=20)
        # A machine with insufficient free space should get the real space diagnostic.
        self.assertRegex(run.stdout, r"Reached first download|Free at least 4[0-9][.,]\d GB", run.stderr)

    def test_model_changed_without_size_change(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(engine, "MODEL_DIR", root))
        self.enterContext(patch.object(engine, "APP_MODELS", root / "overlay"))
        model = dict(path="model", bytes=4, sha256=hashlib.sha256(b"good").hexdigest())
        path = root / "model"
        path.write_bytes(b"good")
        self.assertTrue(engine.model_present(model))
        replacement = root / "replacement"
        replacement.write_bytes(b"oops")
        replacement.replace(path)
        self.assertFalse(engine.model_present(model))

    def test_resume_only_requires_remaining_space_and_verifies_complete_partial(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        data = bytes(range(100))
        model = dict(path="model", size=len(data), url="https://example.invalid/model",
                     sha256=hashlib.sha256(data).hexdigest())
        hub = modelhub.ModelHub(root, [model])
        partial = root / "model.download"
        partial.write_bytes(data[:80])
        self.assertEqual(hub.status()["missing_bytes"], 20)
        with patch("modelhub.shutil.disk_usage") as disk, patch("modelhub.urllib.request.urlopen") as fetch:
            disk.return_value.free = modelhub.HEADROOM + 20
            response = io.BytesIO(data[80:])
            response.status = 206
            fetch.return_value = response
            hub.start()
            hub.thread.join(timeout=5)
            self.assertEqual(hub.status()["state"], "done")
            self.assertEqual(fetch.call_args.args[0].get_header("Range"), "bytes=80-")
            self.assertEqual((root / "model").read_bytes(), data)
            (root / "model").rename(partial)
            hub.start()
            hub.thread.join(timeout=5)
            self.assertEqual(hub.status()["state"], "done")
            fetch.assert_called_once()
