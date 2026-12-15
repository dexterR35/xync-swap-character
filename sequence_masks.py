"""Source-aligned repair of an arbitrary composited sequence range."""

import asyncio
import os
import shutil
import time
import uuid

from aiohttp import web
from engine import INPUT
from repair_timeline import digest, integer
from sequence_render import render, validate
from source_studio import matches_parent, path_for
from workflow import MAX_FRAMES, validate_settings


def cut_range(spec, start, end):
    main, layers = [], []
    cursor = 0
    for c in spec["main"]:
        left, right = max(start, cursor), min(end, cursor + c["frames"])
        if left < right:
            main.append({**c, "in": c["in"] + left - cursor, "frames": right - left})
        cursor += c["frames"]
    for c in spec["overlays"]:
        left, right = max(start, c["at"]), min(end, c["at"] + c["frames"])
        if left < right:
            layers.append({**c, "at": left - start, "in": c["in"] + left - c["at"], "frames": right - left})
    return {"main": main, "overlays": layers}


def pin(source, dest):
    if not dest.is_file():
        try:
            os.link(source, dest)
        except OSError:
            partial = dest.with_suffix(".partial")
            try:
                shutil.copyfile(source, partial)
                partial.replace(dest)
            finally:
                partial.unlink(missing_ok=True)


async def open_range(editor, base, folder, project, state, catalog, data):
    from repairs import atomic_json

    total = sum(c["frames"] for c in state["spec"]["main"])
    try:
        start = integer(data.get("start"), 0, total - 1, "Sequence In")
        end = integer(data.get("end"), start + 1, min(total, start + MAX_FRAMES), "Sequence Out")
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    selected = cut_range(state["spec"], start, end)
    name = "Source_" + uuid.uuid4().hex + ".mp4"
    frozen = path_for(name)
    frozen.parent.mkdir(parents=True)
    file = INPUT / (uuid.uuid4().hex + ".mp4")
    try:
        async with editor.render_slots:
            if any(c["asset"] == "original" for c in selected["main"] + selected["overlays"]):
                await editor.ensure_original(base, folder)
            await asyncio.to_thread(
                render,
                editor.studio.media,
                selected,
                catalog,
                int(base["result"]["width"]),
                int(base["result"]["height"]),
                frozen,
            )
        meta = await asyncio.to_thread(editor.studio.probe, frozen)
        if meta["frames"] != end - start:
            raise ValueError("The sequence range has an unexpected length.")
        await asyncio.to_thread(pin, frozen, file)
        await asyncio.to_thread(editor.video_poster, file, file.with_suffix(".poster.webp"))
        title = f"{base['source']['original_name']} · {start / 24:.3f}–{end / 24:.3f} s"
        rec = dict(
            name=file.name,
            original_name=title,
            size=file.stat().st_size,
            url="/input/" + file.name,
            poster="/input/" + file.name + "/poster",
            **meta,
        )
        atomic_json(file.with_suffix(".json"), rec)
        settings = validate_settings(
            {
                **base["settings"],
                "clip_start": 0,
                "clip_end": None,
                "duration_seconds": 0,
                "selection": "largest",
            }
        )
        parent = dict(name=base["name"], created=base["created"], start=start, end=end,
                      cut=editor.render_key(project, state["spec"]))
        child = dict(
            name=name,
            created=time.time(),
            source=rec,
            reference=None,
            settings=settings,
            mask_key=name[7:-4],
            result=meta,
            source_project=True,
            parent_edit=parent,
        )
        atomic_json(frozen.with_name("base.json"), child)
    except BaseException:
        editor.remove_input(file)
        shutil.rmtree(frozen.parent, ignore_errors=True)
        raise
    return web.json_response({"url": "/repair?base=" + name}, status=201)


async def place(editor, base, folder, project, state, data):
    name = data.get("child")
    if not isinstance(name, str) or name == base["name"]:
        raise web.HTTPBadRequest(text="Choose an accepted range edit.")
    # The child is an immutable frozen sequence range; lock its accepted version while pinning.
    child, child_folder, _ = editor.studio.read(name)
    parent = child.get("parent_edit") or {}
    if not matches_parent(child, base):
        raise web.HTTPBadRequest(text="This mask edit belongs to another sequence.")
    async with editor.studio.lock(name):
        child, child_folder, edits = editor.studio.read(name)
        if not edits["timeline"] or edits["revision"] != data.get("child_revision"):
            raise web.HTTPConflict(text="Accept the current mask edit first.")
        take = digest([name, edits["revision"]])[:32]
        asset = "take-" + take
        if editor.render_key(project, state["spec"]) != parent["cut"]:
            if any(c["asset"] == asset for c in state["spec"]["overlays"]):
                return
            raise web.HTTPConflict(
                text="The parent cut changed. Reopen its current range to apply a mask edit."
            )
        lo, hi = parent["start"], parent["end"]
        await place_overlay(editor, base, folder, project, state, take, lo, hi, child_folder / edits["timeline"], child["result"]["has_audio"])


async def place_overlay(editor, base, folder, project, state, take, lo, hi, video, audio):
    asset = "take-" + take
    overlays = []
    for c in state["spec"]["overlays"]:
        at, end = c["at"], c["at"] + c["frames"]
        if c["track"] != 4 or end <= lo or hi <= at:
            overlays.append(c)
        else:
            if at < lo:
                overlays.append({**c, "frames": lo - at})
            if end > hi:
                overlays.append({**c, "at": hi, "in": c["in"] + hi - at, "frames": end - hi})
    overlays.append(
        dict(asset=asset, at=lo, frames=hi - lo, track=4, size=100, opacity=100, x=0, y=0, **{"in": 0})
    )
    state["takes"][take] = dict(
        label=f"Mask edit · {lo / 24:g}–{hi / 24:g} s", frames=hi - lo, audio=audio
    )
    catalog = editor.catalog(base, folder, project, state)
    try:
        state["spec"] = validate({"main": state["spec"]["main"], "overlays": overlays}, catalog)
    except ValueError as exc:
        raise web.HTTPBadRequest(text=str(exc)) from exc
    dest = folder / "sequence-takes" / (take + ".mp4")
    dest.parent.mkdir(exist_ok=True)
    await asyncio.to_thread(pin, video, dest)


async def import_clip(editor, base, folder, state, data):
    child_name = data.get("child")
    if not isinstance(child_name, str) or child_name == base["name"]:
        raise web.HTTPBadRequest(text="Choose a generated clip from a range of this sequence.")
    child, child_folder, project = editor.studio.read(child_name)
    if not matches_parent(child, base):
        raise web.HTTPBadRequest(text="This clip belongs to a different sequence.")
    clip = next((c for c in project["clips"] if c["id"] == data.get("clip")), None)
    if not clip:
        raise web.HTTPNotFound(text="This generated clip is unavailable.")
    key = clip["id"]
    dest = folder / "sequence-takes" / (key + ".mp4")
    dest.parent.mkdir(exist_ok=True)
    await asyncio.to_thread(pin, child_folder / key / "patch.mp4", dest)
    start = child["parent_edit"]["start"]
    state["takes"][key] = dict(frames=clip["end"] - clip["start"], audio=child["result"]["has_audio"],
                               label=f"Range clip · {(start + clip['start']) / 24:g}–{(start + clip['end']) / 24:g} s")
