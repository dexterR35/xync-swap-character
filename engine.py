"""Launch and communicate with the app's private ComfyUI process."""
import asyncio
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import uuid
from pathlib import Path

import aiohttp

from workflow import MODELS, ROOT

INPUT = ROOT / "input"
OUTPUT = ROOT / "output"
RUNTIME = ROOT / ".runtime"
PORT = int(os.getenv("XYNC_SWAP_PORT", "8014"))
ENGINE_PORT = int(os.getenv("XYNC_SWAP_ENGINE_PORT", "8193"))
URL = f"http://127.0.0.1:{PORT}"
UPSTREAM = f"http://127.0.0.1:{ENGINE_PORT}"
PORTABLE = Path(os.getenv("XYNC_SWAP_COMFY_DIR") or
                ROOT.parent / "ComfyUI_windows_portable_nvidia" / "ComfyUI_windows_portable").resolve()
COMFY = PORTABLE / "ComfyUI"
MODEL_DIR = COMFY / "models"
APP_MODELS = RUNTIME / "models"
RELAY = COMFY / "custom_nodes" / "h3-relay"
REQUIRED_NODES = (
    "H3RelayPrepareSource", "MiniMaxH3ReferenceToVideo", "SAM3_VideoTrack",
    "H3RelayWindowPlan", "H3RelayExpandMask", "StartLoop", "EndLoop", "SaveVideo",
    "Video Slice", "XyncSwapPointTrack", "XyncSwapExpandPointMask",
    "XyncRepairTrack", "XyncRepairWriteMasks", "XyncRepairLoadMask",
)
LOG = logging.getLogger(__name__)


def media_tool(name):
    explicit = os.getenv("SWAP_FFMPEG_DIR")
    if explicit:
        path = Path(explicit).resolve() / f"{name}.exe"
        return str(path) if path.is_file() else None
    return shutil.which(name)


def version(path):
    if path.is_file():
        match = re.search(r'^(?:__version__|version)\s*=\s*"([^"]+)"', path.read_text(encoding="utf-8"), re.M)
        if match:
            return match[1]
    return "unknown"


def check_models():
    unavailable = []
    for model in MODELS:
        overlay = APP_MODELS / model["path"]
        partial = overlay.with_suffix(overlay.suffix + ".partial")
        path = overlay if overlay.is_file() else MODEL_DIR / model["path"]
        if (partial.is_file() and not overlay.is_file()) or not path.is_file() or path.stat().st_size != model["bytes"]:
            unavailable.append(path.name)
    return unavailable


class Engine:
    def __init__(self):
        self.process = None
        self.client = None
        self.nodes_ok = False
        self.error = ""
        self.versions = {"comfyui": version(COMFY / "comfyui_version.py"),
                         "h3_relay": version(RELAY / "pyproject.toml")}
        self.gpu = {}

    async def open(self):
        for folder in (INPUT, OUTPUT, RUNTIME / "user", RUNTIME / "temp", RUNTIME / "masks"):
            folder.mkdir(parents=True, exist_ok=True)
        self.client = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60))
        python = PORTABLE / "python_embeded" / "python.exe"
        if not python.is_file() or not (COMFY / "main.py").is_file() or not (RELAY / "__init__.py").is_file():
            self.error = "Install ComfyUI Portable and H3 Relay with Install.bat."
            return
        if not media_tool("ffmpeg") or not media_tool("ffprobe"):
            self.error = "FFmpeg is missing. Run Install.bat."
            return
        try:
            with socket.socket() as test:
                test.bind(("127.0.0.1", ENGINE_PORT))
        except OSError:
            self.error = f"ComfyUI port {ENGINE_PORT} is in use. Set XYNC_SWAP_ENGINE_PORT to a free port."
            return
        env = os.environ.copy()
        env["AIOHTTP_NOSENDFILE"] = "1"
        env["PATH"] = str(Path(media_tool("ffmpeg")).parent) + os.pathsep + env.get("PATH", "")
        env["PYTHONUTF8"] = "1"
        # ComfyUI reads JSON as YAML. Add app-local overrides after the shared store
        # so a verified private copy wins even when both files have the same name.
        kinds = {Path(model["path"]).parts[0] for model in MODELS}
        config = {name: {"base_path": str(path), "is_default": True, **{kind: kind for kind in sorted(kinds)}}
                  for name, path in (("shared", MODEL_DIR), ("swap", APP_MODELS))}
        extra_paths = RUNTIME / "model-paths.yaml"
        config["swap_nodes"] = {"custom_nodes": str(ROOT / "comfy_nodes")}
        extra_paths.write_text(json.dumps(config), encoding="utf-8")
        command = [
            str(python), "-s", str(COMFY / "main.py"), "--windows-standalone-build",
            "--listen", "127.0.0.1", "--port", str(ENGINE_PORT), "--disable-auto-launch", "--offline",
            "--disable-dynamic-vram", "--disable-pinned-memory",
            "--disable-assets", "--database-url", "sqlite:///:memory:", "--disable-all-custom-nodes",
            "--whitelist-custom-nodes", "h3-relay", "xync_swap_target", "--input-directory", str(INPUT),
            "--output-directory", str(OUTPUT), "--user-directory", str(RUNTIME / "user"),
            "--temp-directory", str(RUNTIME / "temp"), "--disable-metadata",
            "--extra-model-paths-config", str(extra_paths),
        ]
        try:
            with (ROOT / "comfy.log").open("wb") as log:
                self.process = await asyncio.create_subprocess_exec(
                    *command, cwd=PORTABLE, stdout=log, stderr=subprocess.STDOUT, env=env,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
        except OSError:
            LOG.exception("Could not launch ComfyUI")
            self.error = "Could not start ComfyUI. See server logs."

    async def close(self):
        if self.process and self.process.returncode is None:
            self.process.terminate()
            await self.process.wait()
        if self.client:
            await self.client.close()

    async def request(self, route, payload=None):
        async with self.client.request(
            "GET" if payload is None else "POST", UPSTREAM + route, json=payload
        ) as response:
            if response.status >= 400:
                details = await response.text()
                LOG.error("ComfyUI %s returned %d: %s", route, response.status, details[:4000])
                response.raise_for_status()
            return None if route in {"/queue", "/interrupt"} and payload is not None else await response.json()

    async def status(self):
        missing = check_models()
        issue = self.error
        if self.process and self.process.returncode is not None:
            issue = "ComfyUI stopped. See comfy.log."
        available = False
        if not issue:
            try:
                result = await self.request("/system_stats")
                if not self.nodes_ok:
                    graph = await self.request("/object_info")
                    absent = [name for name in REQUIRED_NODES if name not in graph]
                    if absent:
                        issue = "Required ComfyUI nodes are missing. Run Install.bat."
                        LOG.error("Missing nodes: %s", ", ".join(absent))
                    else:
                        self.nodes_ok = True
                self.gpu = next((device for device in result["devices"] if device["type"] == "cuda"), {})
                if not self.gpu:
                    issue = "An NVIDIA CUDA device is required."
                available = self.nodes_ok and bool(self.gpu)
            except (aiohttp.ClientError, TimeoutError):
                issue = "Starting engine…"
        vram = self.gpu.get("vram_total", 0)
        missing_generic = set(missing) - {"h3_character_swap_v1.5.safetensors"}
        motion_ready = available and not (missing_generic - {"sam3.1_multiplex_fp16.safetensors"})
        return {
            "creation_ready": {"character": available and not missing, "object": available and not missing_generic,
                               "motion": motion_ready},
            "editor_ready": self.nodes_ok and not issue,
            "replacement_ready": available and not (set(missing) - {"sam3.1_multiplex_fp16.safetensors"}),
            "ready": available and not missing,
            "mask_ready": available and "sam3.1_multiplex_fp16.safetensors" not in missing,
            "message": issue or ("Missing model files. Run Install.bat." if missing else "Engine ready"),
            "missing_models": missing,
            "gpu": self.gpu.get("name"), "vram_bytes": vram,
            "default_quality": "768" if vram >= 20 * 1024**3 else "480",
            "versions": self.versions,
        }

    async def cancel(self, prompt):
        await self.request("/queue", {"delete": [prompt]})
        await self.request("/interrupt", {"prompt_id": prompt})

    async def execute(self, graph, job, on_event):
        client_id = uuid.uuid4().hex
        async with self.client.ws_connect(UPSTREAM + "/ws", params={"clientId": client_id}, heartbeat=20) as ws:
            result = await self.request("/prompt", {"prompt": graph, "client_id": client_id})
            prompt = job["prompt_id"] = result["prompt_id"]
            if job["state"] == "cancelling":
                await self.cancel(prompt)
            while self.process.returncode is None:
                try:
                    message = await ws.receive(timeout=1)
                except TimeoutError:
                    message = None
                if message and message.type == aiohttp.WSMsgType.TEXT:
                    event = message.json()
                    data = event.get("data", {})
                    if data.get("prompt_id") == prompt:
                        on_event(job, event["type"], data)
                        if event["type"] not in {"execution_success", "execution_error", "execution_interrupted"}:
                            continue
                    else:
                        continue
                try:
                    history = (await self.request(f"/history/{prompt}")).get(prompt)
                except (TimeoutError, aiohttp.ClientConnectionError):
                    # ComfyUI can stall HTTP while loading models; keep polling instead of failing the job.
                    await asyncio.sleep(1)
                    continue
                if history:
                    return history
                if job["state"] == "cancelling":
                    queue = await self.request("/queue")
                    if not any(item[1] == prompt for key in ("queue_running", "queue_pending") for item in queue[key]):
                        return {}
                if ws.closed:
                    await asyncio.sleep(1)
        raise RuntimeError("The engine exited during the job.")

