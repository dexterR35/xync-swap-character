"""Source-backed mask projects, opened before any GPU generation."""

import asyncio
import json
import re
import shutil
import time
import uuid

from aiohttp import web
from engine import INPUT, RUNTIME
from workflow import estimate, reference_nodes, validate_settings

SOURCE_NAME = re.compile(r"Source_[a-f0-9]{32}\.mp4")
SOURCES = RUNTIME / "source_projects"


def original_video(media, source, settings, size, target, contain=False):
    w, h, frames = int(size["width"]), int(size["height"]), size["frames"]
    scale = (
        f"scale=w='ceil(max({w},{h}*dar)-1e-6)':h='ceil(max({h},{w}/dar)-1e-6)'"
        f":flags=lanczos,setsar=1,crop={w}:{h}"
    )
    if contain:
        scale = (
            f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:"
            "reset_sar=1:flags=lanczos,setsar=1"
        )
    duration = f"{frames / 24:.9f}"
    media(
        "ffmpeg",
        [
            "-v",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            str(settings.get("clip_start", 0)),
            "-i",
            str(INPUT / source["name"]),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            f"setpts=PTS-STARTPTS,fps=24,tpad=stop_mode=clone:stop=2,trim=end_frame={frames},{scale}",
            "-af",
            "asetpts=PTS-STARTPTS,apad",
            "-t",
            duration,
            "-c:v",
            "libx264",
            "-threads",
            "4",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "16",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            str(target),
        ],
        max(180, int(frames / 3)),
    )


def path_for(name):
    if not SOURCE_NAME.fullmatch(name):
        raise web.HTTPNotFound()
    return SOURCES / name[:-4] / "source.mp4"


def records():
    for path in SOURCES.glob("Source_*/base.json"):
        yield json.loads(path.read_text(encoding="utf-8"))


async def create(studio, request):
    data = await studio.payload(request)
    source = studio.video(data.get("source"))
    reference = studio.reference(data["reference"]) if data.get("reference") else None
    try:
        # Target clicks are authored in the multi-person editor on the normalized picture.
        settings = validate_settings({**data, "selection": "largest"})
        settings["reference_nodes"] = reference_nodes(data, studio.reference)
        size = estimate(source, settings)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    name = "Source_" + uuid.uuid4().hex + ".mp4"
    path = path_for(name)
    path.parent.mkdir(parents=True)
    try:
        await asyncio.to_thread(original_video, studio.media, source, settings, size, path)
        meta = await asyncio.to_thread(studio.probe, path)
        if meta["frames"] != size["frames"]:
            raise ValueError("The source clip could not be prepared at the selected length.")
        base = dict(
            name=name,
            created=time.time(),
            source=source,
            reference=reference,
            settings=settings,
            mask_key=name[7:-4],
            result=meta,
            source_project=True,
        )
        from repairs import atomic_json

        atomic_json(path.with_name("base.json"), base)
    except BaseException:
        shutil.rmtree(path.parent, ignore_errors=True)
        raise
    return web.json_response({"base": name, "url": "/repair?base=" + name}, status=201)
