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
    # H3 adds silent audio to swaps made from silent sources. Match that stream
    # when rebuilding the original footage for playback and sequence exports.
    add_silence = not contain and size.get("has_audio") and source.get("has_audio") is False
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
            *(["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"] if add_silence else []),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0" if add_silence else "0:a:0?",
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


def matches_parent(child, base):
    parent = child.get("parent_edit") or {}
    if parent.get("name") != base["name"]:
        return False
    # Older frozen ranges only stored the name. A replacement with the same
    # filename must have been created after the frozen range.
    if "created" not in parent:
        return base["created"] <= child["created"]
    return parent["created"] == base["created"]


def available_project(name):
    if not SOURCE_NAME.fullmatch(name):
        return None
    video = path_for(name)
    if not video.is_file():
        return None
    try:
        base = json.loads(video.with_name("base.json").read_text(encoding="utf-8"))
        if (base["name"] == name and base["source_project"] and base["mask_key"]
                and isinstance(base["created"], (int, float)) and isinstance(base["settings"], dict)
                and base["source"]["name"] and isinstance(base["source"]["original_name"], str)
                and isinstance(base["result"]["frames"], int) and base["result"]["frames"] > 0):
            return base
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return None


def records(*, available_only=False):
    for path in SOURCES.glob("Source_*/base.json"):
        if available_only:
            if base := available_project(path.parent.name + ".mp4"):
                yield base
        else:
            # Upload cleanup needs every reference, even if a project's video is missing.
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
