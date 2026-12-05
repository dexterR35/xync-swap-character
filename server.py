"""Local aiohttp workbench for Xync-swap-character."""
import asyncio
import contextlib
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections import deque
from fractions import Fraction
from pathlib import Path

os.environ["AIOHTTP_NOSENDFILE"] = "1"

import aiohttp
from aiohttp import web
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import APP_MODELS, MODEL_DIR, Engine, INPUT, OUTPUT, PORT, RUNTIME, URL, check_models, media_tool
from modelhub import ModelHub
from workflow import (HISTORY, MASK_SETTINGS, MAX_FRAMES, MODELS, PROMPT, ROOT, WINDOWS,
                      build_workflow, estimate, sample_frames, validate_settings)

LOG = logging.getLogger(__name__)
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}
IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
VIDEO_FORMAT_OPTIONS = ["-protocol_whitelist", "file", "-format_whitelist", "mov,matroska,webm"]
INPUT_NAME = re.compile(r"[a-f0-9]{32}\.(?:mp4|mov|webm|mkv|png|jpe?g|webp)")
RESULT_NAME = re.compile(r"Swap_[0-9]{5,}_\.mp4")
HASH = re.compile(r"[a-f0-9]{64}")
ACTIVE = {"queued", "running", "cancelling"}
STATE = web.AppKey("studio", dict)
SECURITY = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
                               "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Cross-Origin-Resource-Policy": "same-origin",
}


@web.middleware
async def local_requests(request, handler):
    if (request.host != f"127.0.0.1:{PORT}" or request.headers.get("Origin", URL) != URL
            or request.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}):
        raise web.HTTPForbidden(text="This workbench only accepts requests from its local page.")
    return await handler(request)


async def secure_response(request, response):
    response.headers.update(SECURITY)
    response.headers["Cache-Control"] = "no-cache" if request.path.startswith("/assets/") else "no-store"


def local_file(directory, name, pattern):
    if not isinstance(name, str) or not pattern.fullmatch(name):
        raise web.HTTPNotFound()
    path = (directory / name).resolve()
    if path.parent != directory.resolve() or not path.is_file():
        raise web.HTTPNotFound()
    return path


def save_json(path, data):
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def media(name, args, timeout):
    tool = media_tool(name)
    if not tool:
        raise ValueError("FFmpeg is missing. Run Install.bat.")
    return subprocess.run([tool, *args], capture_output=True, check=True, timeout=timeout,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout


def positive_fraction(value, fallback=0):
    try:
        fraction = float(Fraction(str(value).replace(":", "/")))
        return fraction if math.isfinite(fraction) and fraction > 0 else fallback
    except (ValueError, ZeroDivisionError, OverflowError):
        return fallback


def probe_video(path):
    data = json.loads(media("ffprobe", ["-v", "error", *VIDEO_FORMAT_OPTIONS,
                                       "-show_format", "-show_streams", "-of", "json", str(path)], 35))
    streams = data.get("streams", [])
    stream = next((item for item in streams if item["codec_type"] == "video"), None)
    if not stream or stream.get("disposition", {}).get("attached_pic") or not stream.get("width") or not stream.get("height"):
        raise ValueError("Choose a video containing a playable video stream.")
    duration = positive_fraction(stream.get("duration"), positive_fraction(data.get("format", {}).get("duration")))
    if not 0 < duration <= 150:
        raise ValueError("Video duration must be greater than zero and at most 150 seconds.")
    fps = positive_fraction(stream.get("avg_frame_rate"), positive_fraction(stream.get("r_frame_rate")))
    width = stream["width"] * positive_fraction(stream.get("sample_aspect_ratio"), 1)
    height = stream["height"]
    rotation = next((entry["rotation"] for entry in stream.get("side_data_list", []) if "rotation" in entry), 0)
    if round(rotation) % 180 == 90:
        width, height = height, width
    audio = next((item for item in streams if item["codec_type"] == "audio"), None)
    return {
        "width": width, "height": height, "fps": fps, "duration": duration,
        "frames": int(positive_fraction(stream.get("nb_frames"), round(duration * fps))),
        "has_audio": audio is not None, "video_codec": stream.get("codec_name"),
        "audio_codec": audio.get("codec_name") if audio else None, "pixel_format": stream.get("pix_fmt"),
        "container": data.get("format", {}).get("format_name", ""),
    }


def video_poster(source, poster):
    media("ffmpeg", ["-v", "error", "-nostdin", "-y", *VIDEO_FORMAT_OPTIONS, "-i", str(source), "-map", "0:v:0",
                     "-frames:v", "1", "-vf", "scale=256:256:force_original_aspect_ratio=decrease",
                     "-c:v", "libwebp", "-threads", "1", str(poster)], 30)


def prepare_video(path, final):
    details = probe_video(path)
    container = details["container"].split(",")
    if ("mov" if final.suffix in {".mov", ".mp4"} else "matroska") not in container:
        raise ValueError("The video container does not match the file extension.")
    if round(details["duration"] * 24) > MAX_FRAMES:
        details["requires_trim"] = True
    mp4 = (final.suffix == ".mp4" and "mp4" in details["container"]
           and details["video_codec"] == "h264" and details["pixel_format"] in {"yuv420p", "yuvj420p"}
           and details["audio_codec"] in {None, "aac"})
    webm = (final.suffix == ".webm" and "webm" in details["container"]
            and details["video_codec"] in {"vp8", "vp9", "av1"} and details["audio_codec"] in {None, "opus", "vorbis"})
    if not (mp4 or webm):
        preview = final.with_suffix(".preview.mp4")
        media("ffmpeg", ["-v", "error", "-nostdin", "-y", *VIDEO_FORMAT_OPTIONS, "-i", str(path), "-map", "0:v:0", "-map", "0:a:0?",
                         "-vf", "scale=1280:1280:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1",
                         "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-threads", "4",
                         "-c:a", "aac", "-movflags", "+faststart", str(preview)], 180)
        details["proxy"] = True
    video_poster(path, final.with_suffix(".poster.webp"))
    return details


def prepare_image(path, final):
    with Image.open(path) as image:
        if image.format != IMAGE_FORMATS[final.suffix] or image.width * image.height > 64_000_000:
            raise ValueError("Choose a PNG, JPEG or WebP under 64 megapixels.")
        if getattr(image, "is_animated", False):
            raise ValueError("Choose a still character image.")
        image = ImageOps.exif_transpose(image)
        image.load()
        width, height = image.size
        image.thumbnail((256, 256))
        image.save(final.with_suffix(".poster.webp"), "WEBP")
        return {"width": width, "height": height}


async def upload(request):
    video = request.match_info["kind"] == "video"
    name = request.query.get("filename", "")
    ext = Path(name).suffix.lower()
    maximum = 1024**3 if video else 32 * 1024**2
    if ext not in (VIDEO_EXT if video else IMAGE_EXT):
        raise web.HTTPBadRequest(text="Choose MP4, MOV, WebM or MKV." if video else "Choose PNG, JPEG or WebP.")
    if request.content_length is not None and request.content_length > maximum:
        raise web.HTTPRequestEntityTooLarge(max_size=maximum, actual_size=request.content_length)
    final = INPUT / (uuid.uuid4().hex + ext)
    partial = final.with_suffix(".upload")
    size = 0
    complete = False
    try:
        with partial.open("xb") as file:
            async for chunk in request.content.iter_chunked(1024 * 1024):
                size += len(chunk)
                if size > maximum:
                    raise web.HTTPRequestEntityTooLarge(max_size=maximum, actual_size=size)
                file.write(chunk)
        details = await asyncio.to_thread(prepare_video if video else prepare_image, partial, final)
        partial.replace(final)
        record = {"name": final.name, "original_name": Path(name).name[:240], "size": size,
                  "url": f"/input/{final.name}", "poster": f"/input/{final.name}/poster", **details}
        save_json(final.with_suffix(".json"), record)
        complete = True
        return web.json_response(record, status=201)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    except (OSError, Image.DecompressionBombError, subprocess.SubprocessError) as exc:
        LOG.warning("Upload processing failed: %s", exc)
        raise web.HTTPBadRequest(text="Could not read the video." if video else "Could not read the reference image.") from exc
    finally:
        partial.unlink(missing_ok=True)
        if not complete:
            remove_input(final)


def remove_input(path):
    for suffix in (path.suffix, ".json", ".json.tmp", ".preview.mp4", ".poster.webp"):
        path.with_suffix(suffix).unlink(missing_ok=True)


def input_record(name, extensions):
    try:
        path = local_file(INPUT, name, INPUT_NAME)
        if path.suffix not in extensions:
            raise web.HTTPNotFound()
        return read_json(path.with_suffix(".json"))
    except (web.HTTPNotFound, FileNotFoundError) as exc:
        raise web.HTTPBadRequest(text="Choose a valid uploaded video and character reference.") from exc


async def input_file(request):
    path = local_file(INPUT, request.match_info["name"], INPUT_NAME)
    return serve_input(path, request.match_info.get("asset"))


def serve_input(path, asset=None):
    if asset == "poster":
        path = path.with_suffix(".poster.webp")
    elif path.suffix in VIDEO_EXT and (proxy := path.with_suffix(".preview.mp4")).is_file():
        path = proxy
    if not path.is_file():
        raise web.HTTPNotFound()
    return web.FileResponse(path)


def mask_key(source, settings):
    params = [source["name"], *(settings[key] for key in MASK_SETTINGS)]
    return hashlib.sha256(json.dumps(params, ensure_ascii=False).encode()).hexdigest()


def mask_manifest(key):
    return RUNTIME / "masks" / (key + ".json")


def masks_for(key):
    manifest = mask_manifest(key)
    return read_json(manifest) if manifest.is_file() else []


async def mask_asset(request):
    key, slot = request.match_info["key"], int(request.match_info["slot"])
    filename = f"{key}-{slot}.png"
    path = local_file(RUNTIME / "masks", filename, re.compile(r"[a-f0-9]{64}-[0-3]\.png"))
    return web.FileResponse(path)


async def payload(request):
    if request.content_length is not None and request.content_length > 16384:
        raise web.HTTPRequestEntityTooLarge(max_size=16384, actual_size=request.content_length)
    data = bytearray()
    async for chunk in request.content.iter_chunked(16384):
        data.extend(chunk)
        if len(data) > 16384:
            raise web.HTTPRequestEntityTooLarge(max_size=16384, actual_size=len(data))
    try:
        value = json.loads(data)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError) as exc:
        raise web.HTTPBadRequest(text="Send a JSON settings object.") from exc


async def status(request):
    engine_status = await request.app[STATE]["engine"].status()
    return web.json_response({**engine_status, "product": "xync-swap-character", "prompt": PROMPT,
                              "window_frames": WINDOWS, "history_frames": HISTORY})


def job_view(state, job):
    public = {key: value for key, value in job.items() if key not in {"prompt_id", "sample_ids", "mask_key", "window_started"}}
    if job["state"] == "queued":
        public["ahead"] = list(state["queue"]).index(job["id"]) + int(state["running"] is not None)
    return public


async def submit(request):
    state = request.app[STATE]
    mask_only = request.path == "/mask"
    data = await payload(request)
    source = input_record(data.get("source"), VIDEO_EXT)
    reference = None if mask_only else input_record(data.get("reference"), IMAGE_EXT)
    resolution = "768" if state["engine"].gpu.get("vram_total", 0) >= 20 * 1024**3 else "480"
    try:
        settings = validate_settings(data, resolution)
        if source.get("requires_trim") and not settings["duration_seconds"]:
            raise ValueError("This video needs a length of 149.6 seconds or less.")
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    dimensions = estimate(source, settings)
    key = mask_key(source, settings)
    cached = masks_for(key) if mask_only else []
    if not cached:
        engine_status = await state["engine"].status()
        if not engine_status["mask_ready" if mask_only else "ready"]:
            raise web.HTTPServiceUnavailable(text=engine_status["message"])
        if len(state["queue"]) >= 20:
            raise web.HTTPServiceUnavailable(text="The queue is full. Wait for a job to finish.")
        # Inputs can be deleted while engine status is being fetched.
        input_record(source["name"], VIDEO_EXT)
        if reference:
            input_record(reference["name"], IMAGE_EXT)
    job = {
        "id": uuid.uuid4().hex, "state": "complete" if cached else "queued", "kind": "mask" if mask_only else "swap",
        "source": source, "reference": reference, "settings": settings, "estimate": dimensions, "mask_key": key,
        "created": time.time(), "phase": "Finish" if cached else "Queue", "percent": 100 if cached else 4,
    }
    if cached:
        job.update(masks=cached, cached=True, finished=time.time())
    state["jobs"][job["id"]] = job
    if not cached:
        state["queue"].append(job["id"])
        state["wake"].set()
    prune_jobs(state)
    return web.json_response(job_view(state, job), status=202)


def prune_jobs(state):
    if len(state["jobs"]) > 250:
        for key in list(state["jobs"]):
            if state["jobs"][key]["state"] not in ACTIVE:
                del state["jobs"][key]
                if len(state["jobs"]) <= 200:
                    break


async def jobs(request):
    state = request.app[STATE]
    job_id = request.match_info.get("id")
    if job_id:
        if job_id not in state["jobs"]:
            raise web.HTTPNotFound(text="This job is no longer available.")
        return web.json_response(job_view(state, state["jobs"][job_id]))
    return web.json_response({"items": [job_view(state, item) for item in state["jobs"].values() if item["state"] in ACTIVE]})


async def cancel(request):
    state = request.app[STATE]
    job = state["jobs"].get(request.match_info["id"])
    if job is None:
        raise web.HTTPNotFound()
    if job["state"] == "queued":
        state["queue"].remove(job["id"])
        job.update(state="cancelled", finished=time.time())
    elif job["state"] in {"running", "cancelling"}:
        job.update(state="cancelling", phase="Cancelling…")
        if job.get("prompt_id"):
            try:
                await state["engine"].cancel(job["prompt_id"])
            except (aiohttp.ClientError, TimeoutError) as exc:
                raise web.HTTPBadGateway(text="Could not reach the engine to cancel. Try again.") from exc
    return web.json_response(job_view(state, job))


def progress(job, event, data):
    if job["state"] == "cancelling":
        return
    if event == "progress_state":
        running = next((item for item in data.get("nodes", {}).values()
                        if item["display_node_id"] == "sample" and item["state"] == "running"), None)
        if running:
            progress(job, "progress", {**running, "node": running["node_id"], "display_node": "sample"})
        return
    node = str(data.get("node") or data.get("display_node") or "")
    display = str(data.get("display_node") or node)
    if event == "executing":
        if display in {"sam", "subject", "detect", "select", "track", "mask", "recover", "expand_mask"}:
            job.update(phase="Find person", percent=max(14, job["percent"]))
        elif display in {"finish", "video", "save"}:
            job.update(phase="Encode", percent=95)
        elif display in {"prepare", "source"}:
            job.update(phase="Prepare source", percent=10)
        elif display == "start" and job["kind"] == "swap":
            job.update(phase="Prepare generation", percent=20)
    if (event == "executing" and display == "sample") or (event == "progress" and data.get("max", 0) > 0 and (
            display == "sample" or re.search(r"(^|[.:_])sample($|[.:])", node))):
        sample_ids = job.setdefault("sample_ids", [])
        if node not in sample_ids:
            sample_ids.append(node)
            previous = job.get("window_started")
            now = time.time()
            if previous is not None:
                job["eta_seconds"] = round((now - previous) * max(1, job["estimate"]["windows"] - len(sample_ids) + 1))
            job["window_started"] = now
        total = max(len(sample_ids), job["estimate"]["windows"])
        step = min(8, math.ceil(8 * data["value"] / data["max"])) if event == "progress" else 0
        if job.get("window") == len(sample_ids):
            step = max(step, job.get("step", 0))
        phase = f"Window {len(sample_ids)} of {total}"
        job.update(window=len(sample_ids), windows=total, step=step,
                   phase=f"{phase} · step {step} of 8" if step else phase,
                   percent=max(job["percent"], 20 + round(72 * (len(sample_ids) - 1 + step / 8) / total)))


def error_message(history, subject):
    status = history.get("status", {})
    messages = [data.get("exception_message", "") for name, data in status.get("messages", []) if name == "execution_error"]
    text = " ".join(messages).lower()
    if "out of memory" in text or "cuda error: memory" in text:
        return "Ran out of graphics memory. Use 480 quality, a shorter window, or a shorter clip."
    if "no subject" in text or "no masks" in text or "no match" in text:
        return f"No match for '{subject}' in the first frame. Describe the person differently or trim the start."
    if "subject index" in text:
        return "That match number was not found. Choose another number or use Largest."
    if "sam lost" in text:
        return "Lost track of the person. Try a shorter clip where the person stays visible."
    if "ffmpeg" in text and ("not found" in text or "missing" in text):
        return "FFmpeg is missing. Run Install.bat."
    return "The swap failed. See comfy.log."


def store_masks(job, outputs):
    key = job["mask_key"]
    if cached := masks_for(key):
        return cached
    samples = []
    for slot, frame in enumerate(sample_frames(job["estimate"]["frames"])):
        images = outputs.get(f"mask_preview_{slot}", {}).get("images", [])
        if not images:
            continue
        entry = images[0]
        if entry.get("type") != "temp" or entry.get("subfolder"):
            continue
        source = local_file(RUNTIME / "temp" / "temp", entry["filename"], re.compile(r"[A-Za-z0-9_-]+\.png"))
        shutil.copyfile(source, RUNTIME / "masks" / f"{key}-{slot}.png")
        samples.append({"url": f"/masks/{key}/{slot}", "frame": frame})
    if samples:
        save_json(mask_manifest(key), samples)
    return samples


async def complete_job(engine, job, history):
    outputs = history["outputs"]
    masks = store_masks(job, outputs)
    if job["kind"] == "mask":
        if not masks:
            raise RuntimeError("The mask workflow returned no previews.")
        job["masks"] = masks
        return
    files = outputs.get("save", {}).get("images", [])
    if not files or files[0].get("type") != "output" or files[0].get("subfolder"):
        raise RuntimeError("The generation returned no MP4.")
    path = local_file(OUTPUT, files[0]["filename"], RESULT_NAME)
    try:
        result = await asyncio.to_thread(probe_video, path)
        await asyncio.to_thread(video_poster, path, path.with_suffix(".webp"))
        record = {
            "name": path.name, "ai_edited": True, "created": time.time(),
            "source": job["source"], "reference": job["reference"], "settings": job["settings"],
            "models": [{"path": item["path"], "sha256": item["sha256"]} for item in MODELS],
            "versions": engine.versions, "timings": {"queued": job["started"] - job["created"],
                                                      "run": time.time() - job["started"]},
            "masks": masks, "mask_key": job["mask_key"], "result": result,
        }
        save_json(path.with_suffix(".json"), record)
    except Exception:
        for suffix in (".mp4", ".webp", ".json.tmp"):
            path.with_suffix(suffix).unlink(missing_ok=True)
        raise
    job.update(output=record, url=f"/library/{path.name}")


async def work(state):
    engine = state["engine"]
    while True:
        await state["wake"].wait()
        while state["queue"]:
            job = state["jobs"][state["queue"].popleft()]
            state["running"] = job["id"]
            job.update(state="running", started=time.time(), phase="Prepare source", percent=8)
            try:
                if job["kind"] == "mask" and (cached := masks_for(job["mask_key"])):
                    job.update(masks=cached, cached=True)
                else:
                    graph = build_workflow(job["source"]["name"], job["reference"]["name"] if job["reference"] else None,
                                           job["settings"], job["estimate"]["frames"], job["kind"] == "mask")
                    history = await engine.execute(graph, job, progress)
                    if history.get("status", {}).get("completed"):
                        await complete_job(engine, job, history)
                    elif job["state"] == "cancelling":
                        job["state"] = "cancelled"
                        continue
                    else:
                        job.update(state="failed", error=error_message(history, job["settings"]["subject"]))
                        continue
                job.update(state="complete", phase="Finish", percent=100)
            except Exception:
                LOG.exception("Job %s failed", job["id"])
                job.update(state="failed", error="The swap failed. See comfy.log.")
            finally:
                job["finished"] = time.time()
                state["running"] = None
        state["wake"].clear()


def library_records():
    records = []
    for sidecar in OUTPUT.glob("Swap_*.json"):
        if not RESULT_NAME.fullmatch(sidecar.with_suffix(".mp4").name) or not sidecar.with_suffix(".mp4").is_file():
            continue
        try:
            records.append(read_json(sidecar))
        except (OSError, ValueError):
            LOG.warning("Could not read result %s", sidecar.name)
    return sorted(records, key=lambda record: record["created"], reverse=True)


async def library(request):
    try:
        offset = max(0, int(request.query.get("offset", 0)))
    except ValueError as exc:
        raise web.HTTPBadRequest(text="Invalid library offset.") from exc
    records = await asyncio.to_thread(library_records)
    return web.json_response({"items": records[offset:offset+24], "more": offset + 24 < len(records)})


def result_record(name):
    path = local_file(OUTPUT, name, RESULT_NAME)
    if not path.with_suffix(".json").is_file():
        raise web.HTTPNotFound()
    return path, read_json(path.with_suffix(".json"))


async def result_file(request):
    path, record = result_record(request.match_info["name"])
    asset = request.match_info.get("asset")
    if asset == "poster":
        return web.FileResponse(path.with_suffix(".webp"))
    if asset in {"source", "reference"}:
        return web.FileResponse(local_file(INPUT, record[asset]["name"], INPUT_NAME))
    if asset == "mask":
        key = record["mask_key"]
        if not record["masks"] or not HASH.fullmatch(key):
            raise web.HTTPNotFound()
        return web.FileResponse(RUNTIME / "masks" / (key + "-0.png"))
    headers = {"Content-Disposition": f'attachment; filename="{path.name}"'} if request.query.get("download") == "1" else {}
    return web.FileResponse(path, headers=headers)


def referenced_names(record):
    return {entry["name"] for key in ("source", "reference") if (entry := record.get(key))}


async def delete_result(request):
    state = request.app[STATE]
    path, record = result_record(request.match_info["name"])
    try:
        path.unlink()
    except PermissionError as exc:
        raise web.HTTPConflict(text="This video is still open. Pause it and try deleting again.") from exc
    path.with_suffix(".webp").unlink(missing_ok=True)
    path.with_suffix(".json").unlink(missing_ok=True)
    remaining = library_records()
    active = [job for job in state["jobs"].values() if job["state"] in ACTIVE]
    in_use = set().union(*(referenced_names(item) for item in remaining + active))
    for name in referenced_names(record) - in_use:
        if INPUT_NAME.fullmatch(name):
            remove_input(INPUT / name)
    key = record["mask_key"]
    if HASH.fullmatch(key) and all(item.get("mask_key") != key for item in remaining + active):
        mask_manifest(key).unlink(missing_ok=True)
        for slot in range(4):
            (RUNTIME / "masks" / f"{key}-{slot}.png").unlink(missing_ok=True)
    return web.json_response({"deleted": path.name})


async def index(request):
    return web.FileResponse(ROOT / "web" / "index.html")


def stop_loop():
    raise web.GracefulExit()


# "Download models": into the shared ComfyUI models folder. If a shared file exists with a different
# size, Swap keeps it and downloads its own copy into .runtime/models (same rule as install.ps1).
def model_target(entry):
    shared = MODEL_DIR / entry["path"]
    return APP_MODELS / entry["path"] if shared.is_file() and shared.stat().st_size != entry["size"] else shared


MODEL_HUB = ModelHub(MODEL_DIR, [{**model, "size": model["bytes"]} for model in MODELS], target=model_target,
                     present=lambda entry: Path(entry["path"]).name not in check_models())


async def models_status(request):
    return web.json_response(MODEL_HUB.status())


async def models_download(request):
    if request.remote not in ("127.0.0.1", "::1"):
        raise web.HTTPForbidden(text="Only the server PC can download models.")
    MODEL_HUB.start()
    return web.json_response(MODEL_HUB.status())


async def stop(request):
    asyncio.get_running_loop().call_later(0.2, stop_loop)
    return web.json_response({"stopping": True})


async def lifecycle(app):
    state = app[STATE]
    loop = asyncio.get_running_loop()
    default_handler = loop.get_exception_handler()

    def quiet_resets(loop, context):
        # Windows Proactor logs harmless WinError 10054 when a client (browser tab) drops a connection.
        if isinstance(context.get("exception"), ConnectionResetError):
            return
        if default_handler:
            default_handler(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(quiet_resets)
    await state["engine"].open()
    worker = asyncio.create_task(work(state))
    try:
        yield
    finally:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
        await state["engine"].close()


def create_app():
    app = web.Application(middlewares=[local_requests], client_max_size=1024**3)
    app[STATE] = {"engine": Engine(), "jobs": {}, "queue": deque(), "running": None, "wake": asyncio.Event()}
    app.cleanup_ctx.append(lifecycle)
    app.on_response_prepare.append(secure_response)
    app.add_routes([
        web.get("/", index), web.get("/status", status),
        web.post(r"/upload/{kind:video|image}", upload),
        web.get("/input/{name}", input_file), web.get(r"/input/{name}/{asset:poster}", input_file),
        web.post("/mask", submit), web.get(r"/masks/{key:[a-f0-9]{64}}/{slot:[0-3]}", mask_asset),
        web.post("/jobs", submit), web.get("/jobs", jobs), web.get("/jobs/{id}", jobs), web.post("/jobs/{id}/cancel", cancel),
        web.get("/library", library), web.get("/library/{name}", result_file),
        web.get(r"/library/{name}/{asset:poster|source|reference|mask}", result_file),
        web.delete("/library/{name}", delete_result),
        web.post("/stop", stop),
        web.get("/models", models_status), web.post("/models/download", models_download),
        web.static("/assets", ROOT / "web"),
    ])
    return app


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    web.run_app(create_app(), host="127.0.0.1", port=PORT, access_log=None)

