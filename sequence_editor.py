"""Persist the cut separately from the source-aligned SAM and MiniMax timeline."""

import asyncio
import json
import os
import re
import shutil
import uuid

from aiohttp import web
from engine import INPUT, ROOT
from repair_timeline import digest, visible_segments
from sequence_render import MAX_FRAMES, render, validate
from source_studio import matches_parent, original_video
import sequence_masks

TAKE = re.compile(r"take-([a-f0-9]{32})")


class SequenceEditor:
    def __init__(self, studio, video_poster, remove_input):
        self.studio = studio
        self.video_poster, self.remove_input = video_poster, remove_input
        self.render_slots = asyncio.Semaphore(1)
        self.thumbnail_slots = asyncio.Semaphore(2)

    def routes(self):
        return [
            web.get("/cut", self.page),
            web.get("/sequences/{base}", self.get),
            web.post("/sequences/{base}/{action:save|upload|render|mask-range|place|import-clip}", self.change),
            web.get("/sequences/{base}/original", self.original),
            web.get("/sequences/{base}/media/{asset}", self.media),
            web.get("/sequences/{base}/thumb/{asset}/{frame}", self.thumbnail),
            web.get("/sequences/{base}/output/{key}", self.output),
        ]

    async def page(self, request):
        return web.FileResponse(ROOT / "web/cut.html")

    def load(self, name):
        base, folder, project = self.studio.read(name)
        path = folder / "sequence.json"
        state = (
            json.loads(path.read_text(encoding="utf-8"))
            if path.is_file()
            else {
                "version": 0,
                "uploads": [],
                "takes": {},
                "rendered": None,
                "spec": {
                    "main": [{"asset": "edited", "in": 0, "frames": base["result"]["frames"]}],
                    "overlays": [],
                },
            }
        )
        return base, folder, project, state

    def catalog(self, base, folder, project, state):
        prefix = "/sequences/" + base["name"]
        meta = base["result"]
        common = dict(frames=meta["frames"], audio=meta.get("has_audio", False))
        original = self.studio.baseline(base) if base.get("source_project") else folder / "original.mp4"
        timeline = folder / project["timeline"] if project["timeline"] else self.studio.baseline(base)
        items = {
            "original": dict(**common, label="Original footage", path=original, url=prefix + "/original"),
            "edited": dict(
                **common,
                label="Source timeline"
                if base.get("source_project") and not project["edits"]
                else "Accepted swap timeline",
                path=timeline,
                url=prefix + "/media/edited",
            ),
        }
        if not base.get("source_project"):
            items["generation"] = dict(
                **common,
                label="First generation",
                path=self.studio.baseline(base),
                url=prefix + "/media/generation",
            )
        takes = {**state["takes"]}
        for i, e in enumerate(project["clips"]):
            takes[e["id"]] = dict(
                frames=e["end"] - e["start"],
                label=f"Generation {i + 1} · {e['start'] / 24:g}–{e['end'] / 24:g} s",
            )
        for key, details in takes.items():
            token = "take-" + key
            pinned = folder / "sequence-takes" / (key + ".mp4")
            items[token] = dict(
                **{"audio": common["audio"], **details},
                path=pinned if pinned.is_file() else folder / key / "patch.mp4",
                url=prefix + "/media/" + token,
            )
        for key in state["uploads"]:
            still = key.endswith((".png", ".jpg", ".jpeg", ".webp"))
            rec = self.studio.reference(key) if still else self.studio.video(key)
            items[key] = dict(
                label=rec["original_name"],
                frames=MAX_FRAMES if still else max(1, round(rec["duration"] * 24)),
                audio=rec.get("has_audio", False),
                still=still,
                path=INPUT / key if still else folder / "sequence-media" / (key + ".mp4"),
                url=rec["url"] if still else prefix + "/media/" + key,
            )
        return items

    def public(self, base, folder, project, state):
        catalog = self.catalog(base, folder, project, state)
        key = self.render_key(project, state["spec"])
        ready = state["rendered"] == key and (folder / ("cut-" + key + ".mp4")).is_file()
        spec = state["spec"]
        frames = base["result"]["frames"]
        if project["edits"] and spec["main"] == [{"asset": "edited", "in": 0, "frames": frames}]:
            # Keep the untouched main track linked to future generations, but expose
            # its applied ranges as selectable, trimmable clips in the sequence editor.
            edits = [(e["start"], e["end"], "take-" + e["id"]) for e in project["edits"]]
            spans = visible_segments("edited", frames, edits)
            if len(spans) <= 128:
                spec = {**spec, "main": [{"asset": asset, "in": offset, "frames": count}
                                         for asset, offset, count in spans]}
        return dict(
            version=state["version"],
            revision=project["revision"],
            spec=spec,
            assets={k: {i: v for i, v in rec.items() if i != "path"} for k, rec in catalog.items()},
            title=base["source"]["original_name"],
            width=base["result"]["width"],
            height=base["result"]["height"],
            output="/sequences/" + base["name"] + "/output/" + key if ready else None,
            edits=[{"start": e["start"], "end": e["end"]} for e in project["edits"]],
        )

    @staticmethod
    def render_key(project, spec):
        uses_edited = any(c["asset"] == "edited" for c in spec["main"] + spec["overlays"])
        return digest(["cut-v1", spec, project["revision"] if uses_edited else None])[:24]

    async def get(self, request):
        return web.json_response(self.public(*self.load(request.match_info["base"])))

    async def ensure_original(self, base, folder):
        if base.get("source_project"):
            return self.studio.baseline(base)
        path = folder / "original.mp4"
        if not path.is_file():
            folder.mkdir(parents=True, exist_ok=True)
            temp = folder / "original.partial.mp4"
            try:
                await asyncio.to_thread(
                    original_video, self.studio.media, base["source"], base["settings"], base["result"], temp
                )
                await asyncio.to_thread(self.studio.verify, temp, base["result"]["frames"], base)
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
        return path

    async def original(self, request):
        name = request.match_info["base"]
        async with self.studio.lock(name):
            base, folder, _, _ = self.load(name)
            return web.FileResponse(await self.ensure_original(base, folder))

    async def place_generated(self, child, child_folder, spec, take):
        from repairs import atomic_json

        parent = child["parent_edit"]
        async with self.studio.lock(parent["name"]):
            base, folder, project, state = self.load(parent["name"])
            if not matches_parent(child, base):
                raise web.HTTPConflict(text="The original sequence is no longer available. Your clip is saved in History.")
            cut = self.render_key(project, state["spec"])
            last = state.get("range_placement")
            if cut != parent["cut"] and last != {"child": child["name"], "cut": cut}:
                raise web.HTTPConflict(text="The parent sequence changed during editing. Your generated clip is saved. Use it in the parent sequence to choose its position.")
            start = parent["start"] + spec["start"]
            end = parent["start"] + spec["end"]
            if end > parent["end"]:
                raise web.HTTPConflict(text="The generated clip exceeds the original selection.")
            folder.mkdir(parents=True, exist_ok=True)
            await sequence_masks.place_overlay(self, base, folder, project, state, take, start, end,
                                               child_folder / take / "patch.mp4", child["result"]["has_audio"])
            state["range_placement"] = {"child": child["name"], "cut": self.render_key(project, state["spec"])}
            state["version"] += 1
            atomic_json(folder / "sequence.json", state)

    async def media(self, request):
        ctx = self.load(request.match_info["base"])
        item = self.catalog(*ctx).get(request.match_info["asset"])
        if not item or not item["path"].is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(item["path"])

    async def output(self, request):
        base, folder, project, state = self.load(request.match_info["base"])
        key = request.match_info["key"]
        if key != state["rendered"] or key != self.render_key(project, state["spec"]):
            raise web.HTTPConflict(text="Build the current sequence before exporting.")
        headers = (
            {"Content-Disposition": f'attachment; filename="{base["name"][:-4]}-sequence.mp4"'}
            if "download" in request.query
            else {}
        )
        return web.FileResponse(folder / ("cut-" + key + ".mp4"), headers=headers)

    async def thumbnail(self, request):
        name, asset = request.match_info["base"], request.match_info["asset"]
        ctx = self.load(name)
        base, folder, project, _ = ctx
        rec = self.catalog(*ctx).get(asset)
        try:
            frame = int(request.match_info["frame"])
        except ValueError:
            raise web.HTTPNotFound()
        if not rec or not 0 <= frame < rec["frames"]:
            raise web.HTTPNotFound()
        if rec.get("still"):
            return web.FileResponse((INPUT / asset).with_suffix(".poster.webp"))
        thumb = (
            folder
            / "thumbnails"
            / (digest([asset, frame, project["revision"] if asset == "edited" else 0]) + ".jpg")
        )
        if asset == "original" and not rec["path"].is_file():
            async with self.studio.lock(name):
                await self.ensure_original(base, folder)
        async with self.thumbnail_slots:
            if not thumb.is_file():
                image = await asyncio.to_thread(
                    self.studio.media,
                    "ffmpeg",
                    [
                        "-v",
                        "error",
                        "-nostdin",
                        "-ss",
                        f"{frame / 24:.9f}",
                        "-threads",
                        "1",
                        "-i",
                        str(rec["path"]),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=112:64:force_original_aspect_ratio=increase,crop=112:64",
                        "-threads",
                        "1",
                        "-f",
                        "image2pipe",
                        "-c:v",
                        "mjpeg",
                        "pipe:1",
                    ],
                    45,
                )
                if not image:
                    raise web.HTTPNotFound()
                thumb.parent.mkdir(exist_ok=True, parents=True)
                thumb.write_bytes(image)
        return web.FileResponse(thumb)

    async def change(self, request):
        from repairs import atomic_json

        name, action = request.match_info["base"], request.match_info["action"]
        data = await self.studio.payload(request, maximum=128 * 1024)
        async with self.studio.lock(name):
            base, folder, project, state = self.load(name)
            if data.get("version") != state["version"] or data.get("revision") != project["revision"]:
                raise web.HTTPConflict(
                    text="This project changed in another editor. Reload the current version."
                )
            folder.mkdir(parents=True, exist_ok=True)
            if action == "upload":
                key = data.get("asset")
                if not isinstance(key, str):
                    raise web.HTTPBadRequest(text="Choose an uploaded image or video.")
                if key.endswith((".png", ".jpeg", ".jpg", ".webp")):
                    self.studio.reference(key)
                else:
                    rec = self.studio.video(key)
                    # Import once onto the 24 fps time grid. A split in a VFR or low-rate
                    # clip must pick the same source frames as an uninterrupted export.
                    dest = folder / "sequence-media" / (key + ".mp4")
                    if not dest.is_file():
                        dest.parent.mkdir(exist_ok=True)
                        temp = dest.with_suffix(".partial.mp4")
                        size = {**base["result"], "frames": max(1, round(rec["duration"] * 24))}
                        try:
                            await asyncio.to_thread(
                                original_video, self.studio.media, rec, {}, size, temp, True
                            )
                            metadata = await asyncio.to_thread(self.studio.probe, temp)
                            if metadata["frames"] != size["frames"]:
                                raise ValueError("The added clip could not be aligned to the timeline.")
                            temp.replace(dest)
                        finally:
                            temp.unlink(missing_ok=True)
                if key not in state["uploads"]:
                    state["uploads"].append(key)
            catalog = self.catalog(base, folder, project, state)
            if action == "mask-range":
                return await sequence_masks.open_range(self, base, folder, project, state, catalog, data)
            if action == "place":
                await sequence_masks.place(self, base, folder, project, state, data)
            if action == "import-clip":
                await sequence_masks.import_clip(self, base, folder, state, data)
            if action == "save":
                try:
                    spec = validate(data, catalog)
                except ValueError as exc:
                    raise web.HTTPBadRequest(text=str(exc)) from exc
                for c in spec["main"] + spec["overlays"]:
                    m = TAKE.fullmatch(c["asset"])
                    if m and m[1] not in state["takes"]:
                        # A take used by a cut survives undo on the swap timeline.
                        rec = catalog[c["asset"]]
                        dest = folder / "sequence-takes" / (m[1] + ".mp4")
                        dest.parent.mkdir(exist_ok=True)
                        if not dest.is_file():
                            try:
                                os.link(rec["path"], dest)
                            except OSError:
                                shutil.copyfile(rec["path"], dest)
                        state["takes"][m[1]] = dict(label=rec["label"], frames=rec["frames"])
                state["spec"] = spec
            if action == "render":
                key = self.render_key(project, state["spec"])
                target = folder / ("cut-" + key + ".mp4")
                if not target.is_file():
                    spec = state["spec"]
                    async with self.render_slots:
                        if any(c["asset"] == "original" for c in spec["main"] + spec["overlays"]):
                            await self.ensure_original(base, folder)
                        temp = folder / ("cut-" + uuid.uuid4().hex + ".partial.mp4")
                        try:
                            await asyncio.to_thread(
                                render,
                                self.studio.media,
                                spec,
                                catalog,
                                int(base["result"]["width"]),
                                int(base["result"]["height"]),
                                temp,
                            )
                            probe = await asyncio.to_thread(
                                self.studio.media,
                                "ffprobe",
                                [
                                    "-v",
                                    "error",
                                    "-select_streams",
                                    "v:0",
                                    "-show_entries",
                                    "stream=nb_frames",
                                    "-of",
                                    "csv=p=0",
                                    str(temp),
                                ],
                                45,
                            )
                            if int(probe.strip()) != sum(c["frames"] for c in spec["main"]):
                                raise ValueError("The export frame count differs from the timeline.")
                            temp.replace(target)
                        finally:
                            temp.unlink(missing_ok=True)
                previous = state["rendered"]
                await asyncio.to_thread(self.studio.publish, target, "Sequence", base, key,
                                        sum(c["frames"] for c in state["spec"]["main"]))
                state["rendered"] = key
            state["version"] += 1
            atomic_json(folder / "sequence.json", state)
            if action == "render" and previous and previous != state["rendered"]:
                try:
                    (folder / ("cut-" + previous + ".mp4")).unlink(missing_ok=True)
                except PermissionError:
                    pass
            return web.json_response(self.public(base, folder, project, state))
