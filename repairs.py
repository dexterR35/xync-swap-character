"""Persistent, frame-accurate repair projects for completed original swaps."""

import asyncio
import json
import logging
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from aiohttp import web
from engine import INPUT, OUTPUT, ROOT, RUNTIME, execution_errors
import repair_timeline as timeline
import source_studio

LOG = logging.getLogger(__name__)
ACTIVE = {"queued", "running", "cancelling"}
MASKS = RUNTIME / "repair_masks"
PROJECTS = RUNTIME / "repairs"


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def project_folder(base):
    identity = timeline.digest([base["name"], base["created"], base["source"]["name"], base["mask_key"]])[:20]
    return PROJECTS / (Path(base["name"]).stem + "-" + identity)


def belongs_to_project(record, base):
    # Legacy exports only stored the project filename, which can be reused after deletion.
    return (record.get("project") == base["name"]
            and record.get("project_created", base["created"]) == base["created"]
            and record["created"] >= base["created"]
            and record["source"]["name"] == base["source"]["name"])


def assets(project):
    entries = [e for e in [project.get("mask"), project.get("candidate"), *project.get("edits", [])] if e]
    clips = {e["id"] for e in entries if e.get("id")} | {c["id"] for c in project.get("clips", [])}
    masks = {e["token"] for e in entries} | {m["token"] for m in project.get("starting_masks", [])}
    return clips, masks


def available_masks(project):
    return [m for m in [*project.get("starting_masks", []), *project["edits"],
                        project["candidate"], project["mask"]] if m]


def release(folder, before, after):
    for key in before[0] - after[0]:
        if re.fullmatch(r"[a-f0-9]{32}", key):
            shutil.rmtree(folder / key, ignore_errors=True)
    for key in before[1] - after[1]:
        if re.fullmatch(r"[a-f0-9]{64}", key):
            shutil.rmtree(MASKS / key, ignore_errors=True)


class Repairs:
    def __init__(self, state, result_record, reference, payload, media, probe, prune, video=None, publish=None):
        self.state, self.result_record, self.reference = state, result_record, reference
        self.payload, self.media, self.probe = payload, media, probe
        self.locks = {}
        self.prune = prune
        self.video = video
        self.publish = publish

    def routes(self):
        return [
            web.get("/repair", self.page),
            web.post("/studio/projects", self.create_source),
            web.get("/studio/projects", self.list_sources),
            web.get("/repairs/{base}", self.get),
            web.post("/repairs/{base}/{action:inspect|masks|generate|accept|undo}", self.action),
            web.get("/repairs/{base}/export", self.export),
            web.get("/repairs/{base}/timeline/{revision}", self.current_video),
            web.get("/repairs/{base}/strip/{revision}", self.strip),
            web.get("/repairs/{base}/mask/{token}", self.mask_video),
            web.get("/repairs/{base}/take/{id}/{file:patch|review}", self.take_video),
        ]

    async def page(self, request):
        return web.FileResponse(ROOT / "web" / "repair.html")

    async def create_source(self, request):
        return await source_studio.create(self, request)

    async def list_sources(self, request):
        items = sorted(source_studio.records(available_only=True), key=lambda b: b["created"], reverse=True)
        return web.json_response(
            [
                {"name": b["name"], "title": b["source"]["original_name"], "created": b["created"]}
                for b in items
            ]
        )

    @staticmethod
    def baseline(base):
        return source_studio.path_for(base["name"]) if base.get("source_project") else OUTPUT / base["name"]

    def read(self, name):
        if source_studio.SOURCE_NAME.fullmatch(name):
            base = source_studio.available_project(name)
            if base is None:
                raise web.HTTPNotFound(text="This source project is missing or incomplete.")
        else:
            _, base = self.result_record(name)
        folder = project_folder(base)
        manifest = folder / "project.json"
        project = (
            json.loads(manifest.read_text(encoding="utf-8"))
            if manifest.is_file()
            else {"revision": 0, "edits": [], "candidate": None, "mask": None, "timeline": None}
        )
        # Older projects only indexed the current preview and accepted takes.
        clips = project.setdefault("clips", [])
        known = {c["id"] for c in clips}
        for take in [*project["edits"], project["candidate"]]:
            if take and take["id"] not in known:
                clips.append({k: take[k] for k in ("id", "start", "end")})
                known.add(take["id"])
        return base, folder, project

    def busy(self, name):
        return next(
            (j for j in self.state["jobs"].values() if j.get("base") == name and j["state"] in ACTIVE), None
        )

    def recover_clips(self):
        published = {}
        for path in OUTPUT.glob("Swap_Clip_*.json"):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
                if record.get("take") and record.get("name") == path.with_suffix(".mp4").name and path.with_suffix(".mp4").is_file():
                    published.setdefault(record["project"], []).append(record)
            except (OSError, ValueError, KeyError):
                LOG.warning("Could not read clip metadata from %s", path.name)
        for manifest in PROJECTS.glob("*/project.json"):
            try:
                base, folder, project = self.read(manifest.parent.name.rsplit("-", 1)[0] + ".mp4")
                if folder != manifest.parent:
                    continue
                known = {c["id"] for c in project["clips"]}
                restored = False
                for record in published.get(base["name"], []):
                    if not belongs_to_project(record, base):
                        continue
                    key = record["take"]
                    if key not in known and re.fullmatch(r"[a-f0-9]{32}", key):
                        path = folder / key / "patch.mp4"
                        path.parent.mkdir(exist_ok=True)
                        if not path.exists():
                            source = OUTPUT / record["name"]
                            try:
                                os.link(source, path)
                            except OSError:
                                shutil.copyfile(source, path)
                        start = record["start"]
                        project["clips"].append(dict(id=key, start=start, end=start + record["result"]["frames"],
                                                     output=record["name"]))
                        restored = True
                missing = [c for c in project["clips"] if "output" not in c]
                for clip in missing:
                    path = folder / clip["id"] / "patch.mp4"
                    if path.is_file():
                        output = self.publish(path, "Clip", base, clip["id"], clip["end"] - clip["start"], clip["start"])
                        clip["output"] = output["name"]
                if missing or restored:
                    atomic_json(manifest, project)
            except Exception:
                LOG.exception("Could not recover generated clips from %s", manifest.parent.name)

    def public(self, base, project):
        if parent := base.get("parent_edit"):
            try:
                if source_studio.SOURCE_NAME.fullmatch(parent["name"]):
                    original = source_studio.available_project(parent["name"])
                else:
                    _, original = self.result_record(parent["name"])
                available = original is not None and source_studio.matches_parent(base, original)
            except web.HTTPNotFound:
                available = False
            if not available:
                base = {key: value for key, value in base.items() if key != "parent_edit"}
        prefix = "/repairs/" + base["name"]
        current = (
            prefix + "/timeline/" + str(project["revision"])
            if project["timeline"] or base.get("source_project")
            else "/library/" + base["name"]
        )
        token = timeline.base_token(base)
        active = self.busy(base["name"])
        ref_names = (
            {base["reference"]["name"]: base["reference"]["original_name"]} if base.get("reference") else {}
        )
        for node in base["settings"].get("reference_nodes", []):
            ref_names[node["name"]] = node["label"]
        for edit in [project["mask"], project["candidate"], *project["edits"]]:
            for person in edit["spec"]["people"] if edit else ():
                for name in [person.get("reference"), *person.get("extra_references", [])]:
                    if name and name not in ref_names:
                        sidecar = (INPUT / name).with_suffix(".json")
                        if sidecar.is_file():
                            ref_names[name] = json.loads(sidecar.read_text(encoding="utf-8"))["original_name"]
        return {
            **project,
            "base": base,
            "references": ref_names,
            "current": current,
            "export": prefix + "/export",
            "original_mask": token if (MASKS / token / "ready").is_file() else None,
            "active": active["id"] if active else None,
        }

    async def get(self, request):
        base, folder, project = self.read(request.match_info["base"])
        return web.json_response(self.public(base, project))

    @staticmethod
    def check_version(project, data):
        if type(data.get("revision")) is not int or data["revision"] != project["revision"]:
            raise web.HTTPConflict(
                text="The timeline changed. Reopen its current version before applying this edit."
            )

    def lock(self, name):
        return self.locks.setdefault(name, asyncio.Lock())

    def remove_project(self, base, remove_original_mask):
        folder = project_folder(base)
        manifest = folder / "project.json"
        if manifest.is_file():
            project = json.loads(manifest.read_text(encoding="utf-8"))
            release(folder, assets(project), (set(), set()))
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        if remove_original_mask:
            shutil.rmtree(MASKS / timeline.base_token(base), ignore_errors=True)

    def references(self, records, active):
        names = set()

        def remember(spec):
            for p in (spec or {}).get("people", []):
                if p.get("reference"):
                    names.add(p["reference"])
                names.update(p.get("extra_references", []))

        for rec in [*records, *source_studio.records()]:
            if rec.get("source_project"):
                names.update(node["name"] for node in rec["settings"].get("reference_nodes", []))
                names.add(rec["source"]["name"])
                if rec.get("reference"):
                    names.add(rec["reference"]["name"])
            sequence = project_folder(rec) / "sequence.json"
            if sequence.is_file():
                names.update(json.loads(sequence.read_text(encoding="utf-8")).get("uploads", []))
            manifest = project_folder(rec) / "project.json"
            if manifest.exists():
                project = json.loads(manifest.read_text(encoding="utf-8"))
                for edit in [project["mask"], project["candidate"], *project["edits"]]:
                    if edit:
                        remember(edit["spec"])
        for job in active:
            remember(job.get("spec"))
        return names

    async def action(self, request):
        name, action = request.match_info["base"], request.match_info["action"]
        data = await self.payload(request, maximum=32 * 1024**2)
        async with self.lock(name):
            base, folder, project = self.read(name)
            self.check_version(project, data)
            if self.busy(name):
                raise web.HTTPConflict(text="A repair is already running on this timeline.")
            if action in ("accept", "undo"):
                await self.edit(base, folder, project, action, data)
                return web.json_response(self.public(base, project))
            if action == "inspect" and (base.get("source_project") or base["settings"].get("operation") == "motion"):
                raise web.HTTPBadRequest(text="Select a target and preview its mask.")
            if not (INPUT / base["source"]["name"]).is_file():
                raise web.HTTPConflict(text="The original source file is missing.")
            if len(self.state["queue"]) >= 20:
                raise web.HTTPServiceUnavailable(text="The GPU queue is full.")
            spec = None
            if action != "inspect":
                try:
                    spec = timeline.recipe(
                        data,
                        base,
                        self.reference,
                        (MASKS / timeline.base_token(base) / "ready").is_file(),
                        require_refs=action == "generate",
                        edits=available_masks(project),
                    )
                except ValueError as exc:
                    raise web.HTTPBadRequest(text=str(exc)) from exc
            needs_swap = action == "generate" and any(p["role"] == "replace" for p in spec["people"])
            engine_status = await self.state["engine"].status()
            needs_sam = not spec or any(not p.get("frame_only") for p in spec["people"])
            capability = ("ready" if needs_sam else "replacement_ready") if needs_swap else (
                "mask_ready" if needs_sam else "editor_ready")
            ready = engine_status[capability]
            if needs_swap and all(p.get("target_type") == "object" for p in spec["people"] if p["role"] == "replace"):
                ready = engine_status["creation_ready"]["object" if needs_sam else "motion"]
            if not ready:
                raise web.HTTPServiceUnavailable(text=engine_status["message"])
            if len(self.state["queue"]) >= 20:
                raise web.HTTPServiceUnavailable(text="The GPU queue is full.")
            job = {
                "id": uuid.uuid4().hex,
                "state": "queued",
                "kind": "repair",
                "action": action,
                "created": time.time(),
                "base": name,
                "source": base["source"],
                "revision": project["revision"],
                "spec": spec,
                "phase": "Queued",
                "percent": 0,
            }
            self.state["jobs"][job["id"]] = job
            self.state["queue"].append(job["id"])
            self.state["wake"].set()
            self.prune(self.state)
            return web.json_response({"id": job["id"]}, status=202)

    async def edit(self, base, folder, project, action, data, publish_timeline=True):
        before = assets(project)
        old = project["timeline"]
        edits = list(project["edits"])
        revision = project["revision"] + 1
        redo = None
        if action == "accept":
            candidate = project["candidate"]
            if (
                not candidate
                or candidate["id"] != data.get("id")
                or candidate["revision"] != project["revision"]
            ):
                raise web.HTTPConflict(text="Generate and preview a repair for this version of the timeline.")
            edits.append(candidate)
        elif edits:
            redo = {**edits.pop(), "revision": revision}
        else:
            raise web.HTTPBadRequest(text="There is no accepted repair to undo.")
        master = f"timeline-{revision}.mp4" if edits else None
        if master:
            segments = [(e["start"], e["end"], folder / e["id"] / "patch.mp4") for e in edits]
            target = folder / master
            await asyncio.to_thread(
                timeline.assemble,
                self.media,
                self.baseline(base),
                base["result"]["frames"],
                segments,
                target,
            )
            await asyncio.to_thread(self.verify, target, base["result"]["frames"], base)
            if action == "accept" and publish_timeline:
                await asyncio.to_thread(self.publish, target, "Timeline", base, candidate["id"], base["result"]["frames"])
        project.update(revision=revision, edits=edits, timeline=master, candidate=redo)
        atomic_json(folder / "project.json", project)
        release(folder, before, assets(project))
        if old:
            try:
                (folder / old).unlink(missing_ok=True)
            except PermissionError:
                pass  # An existing download may still be reading it on Windows.

    def verify(self, path, frames, base):
        meta = self.probe(path)
        if (
            meta["frames"] != frames
            or abs(meta["fps"] - 24) > 0.001
            or (meta["width"], meta["height"]) != (base["result"]["width"], base["result"]["height"])
        ):
            raise ValueError("The completed video does not match the timeline's frame count or dimensions.")
        if base["result"].get("has_audio") and not meta["has_audio"]:
            raise ValueError("The repair export lost the soundtrack.")

    async def current_video(self, request):
        base, folder, project = self.read(request.match_info["base"])
        if request.match_info["revision"] != str(project["revision"]):
            raise web.HTTPConflict(text="Reload the current timeline.")
        return web.FileResponse(folder / project["timeline"] if project["timeline"] else self.baseline(base))

    async def strip(self, request):
        base, folder, project = self.read(request.match_info["base"])
        if request.match_info["revision"] != str(project["revision"]):
            raise web.HTTPConflict(text="Reload the current timeline.")
        file = folder / project["timeline"] if project["timeline"] else self.baseline(base)
        frames = base["result"]["frames"]
        count = min(10, frames)
        picks = [round(i * (frames - 1) / max(1, count - 1)) for i in range(count)]
        select = "+".join(f"eq(n,{n})" for n in picks)
        filters = (
            f"select='{select}',scale=140:68:force_original_aspect_ratio=increase,crop=140:68,tile={count}x1"
        )
        image = await asyncio.to_thread(
            self.media,
            "ffmpeg",
            [
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(file),
                "-vf",
                filters,
                "-frames:v",
                "1",
                "-threads",
                "1",
                "-f",
                "image2pipe",
                "-c:v",
                "mjpeg",
                "pipe:1",
            ],
            90,
        )
        return web.Response(body=image, content_type="image/jpeg")

    async def export(self, request):
        base, folder, project = self.read(request.match_info["base"])
        file = folder / project["timeline"] if project["timeline"] else self.baseline(base)
        return web.FileResponse(
            file,
            headers={"Content-Disposition": f'attachment; filename="{Path(base["name"]).stem}-edited.mp4"'},
        )

    async def mask_video(self, request):
        base, folder, project = self.read(request.match_info["base"])
        token = request.match_info["token"]
        allowed = {timeline.base_token(base)}
        for e in [project["mask"], project["candidate"], *project["edits"]]:
            if e:
                allowed.add(e["token"])
        if token not in allowed or not (MASKS / token / "ready").is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(MASKS / token / "overlay.mp4")

    async def take_video(self, request):
        base, folder, project = self.read(request.match_info["base"])
        key = request.match_info["id"]
        if not any(c["id"] == key for c in project["clips"]):
            raise web.HTTPNotFound()
        return web.FileResponse(folder / key / (request.match_info["file"] + ".mp4"))

    async def run(self, engine, job):
        base, folder, project = self.read(job["base"])
        before = assets(project)
        self.check_version(project, job)
        spec, jid = job["spec"], job["id"]
        token = timeline.mask_token(base, spec) if spec else timeline.base_token(base)
        frames = spec["end"] - spec["start"] if spec else base["result"]["frames"]
        work = OUTPUT / "repair_work" / jid
        take = folder / jid
        take_saved = False
        excerpt = INPUT / ("repair-" + jid + ".mkv")
        aligned = self.baseline(base) if base.get("source_project") else folder / "original.mp4"
        entire_aligned_clip = (
            spec and aligned.is_file() and spec["start"] == 0 and spec["end"] == base["result"]["frames"]
        )
        if entire_aligned_clip:
            excerpt = excerpt.with_suffix(".mp4")

        def cancelled():
            if job["state"] == "cancelling":
                raise InterruptedError()

        async def execute(graph, phase, lo, hi):
            cancelled()
            job.update(phase=phase, percent=lo)

            def progress(_job, event, data):
                if event == "progress" and data.get("max") and job["state"] != "cancelling":
                    job["percent"] = max(
                        job["percent"], min(hi - 1, lo + int((hi - lo) * data["value"] / data["max"]))
                    )

            history = await engine.execute(graph, job, progress)
            job.pop("prompt_id", None)
            cancelled()
            if not history.get("status", {}).get("completed"):
                errors = execution_errors(history)
                raise ValueError(errors[-1][:350] if errors else "ComfyUI could not finish this repair.")
            return history

        try:
            needs_reference_pass = job["action"] == "generate" and any(
                p["role"] == "replace" for p in spec["people"]
            )
            if spec and (needs_reference_pass or not (MASKS / token / "ready").is_file()):
                excerpt.parent.mkdir(parents=True, exist_ok=True)
                job.update(phase="Cutting source range", percent=3)
                if entire_aligned_clip:
                    try:
                        os.link(aligned, excerpt)
                    except OSError:
                        await asyncio.to_thread(shutil.copyfile, aligned, excerpt)
                elif aligned.is_file():
                    # The editor and ComfyUI see the same normalized frame at an exact 24 fps seek.
                    await asyncio.to_thread(
                        self.media,
                        "ffmpeg",
                        [
                            "-v",
                            "error",
                            "-nostdin",
                            "-y",
                            "-ss",
                            f"{spec['start'] / 24:.9f}",
                            "-i",
                            str(aligned),
                            "-t",
                            f"{frames / 24:.9f}",
                            "-map",
                            "0:v:0",
                            "-map",
                            "0:a:0?",
                            "-c:v",
                            "ffv1",
                            "-threads",
                            "4",
                            "-c:a",
                            "pcm_s16le",
                            str(excerpt),
                        ],
                        max(180, frames // 3),
                    )
                else:
                    await asyncio.to_thread(
                        timeline.stage_excerpt,
                        self.media,
                        INPUT / base["source"]["name"],
                        self.baseline(base),
                        base,
                        spec,
                        excerpt,
                    )
                cancelled()
            if not (MASKS / token / "ready").is_file():
                await execute(
                    timeline.mask_graph(base, spec, token, excerpt.relative_to(INPUT).as_posix()),
                    "Tracking masks",
                    5,
                    30 if job["action"] == "generate" else 95,
                )
            if int((MASKS / token / "ready").read_text()) != frames:
                raise ValueError("The tracked masks have a different frame count than the selected range.")
            cancelled()
            if spec:
                # Keep the actual starting matte when a touch-up supersedes its preview.
                sources = {m["token"]: m for m in available_masks(project)}
                mask = dict(start=spec["start"], end=spec["end"], token=token, spec=spec)
                project["mask"] = mask
            if job["action"] == "generate":
                indexes = [i for i, p in enumerate(spec["people"]) if p["role"] != "protect"]
                baseline = folder / project["timeline"] if project["timeline"] else self.baseline(base)
                layers = []
                for turn, i in enumerate(indexes):
                    if spec["people"][i]["role"] == "remove":
                        from mask_fill import fill_region

                        work.mkdir(parents=True, exist_ok=True)
                        matte, filled = MASKS / token / f"mask{i}.mkv", work / f"fill{i}.mp4"
                        job.update(phase=f"Filling target {i + 1}", percent=30 + 60 * turn // len(indexes))
                        await asyncio.to_thread(
                            fill_region,
                            baseline,
                            spec["start"],
                            frames,
                            matte,
                            filled,
                            cancelled,
                            [MASKS / token / f"mask{j}.mkv" for j in range(len(spec["people"])) if i != j],
                        )
                        layers.append((filled, matte))
                        continue
                    graph = timeline.render_graph(
                        base, spec, token, i, jid, excerpt.relative_to(INPUT).as_posix()
                    )
                    history = await execute(
                        graph,
                        f"Generating person {i + 1} ({turn + 1} of {len(indexes)})",
                        30 + int(60 * turn / len(indexes)),
                        30 + int(60 * (turn + 1) / len(indexes)),
                    )
                    files = history["outputs"]["save"].get("images", [])
                    if not files or not re.fullmatch(rf"person{i}_[0-9]+_\.mp4", files[0]["filename"]):
                        raise ValueError("Missing rendered person video.")
                    alpha = MASKS / token / f"blend{i}.mkv"
                    if not alpha.is_file():
                        alpha = MASKS / token / f"mask{i}.mkv"
                    layers.append((work / files[0]["filename"], alpha))
                take.mkdir(parents=True, exist_ok=True)
                job.update(phase="Compositing repair", percent=92)
                await asyncio.to_thread(
                    timeline.composite,
                    self.media,
                    baseline,
                    spec["start"],
                    spec["end"],
                    layers,
                    take / "patch.mp4",
                )
                await asyncio.to_thread(self.verify, take / "patch.mp4", frames, base)
                cancelled()
                lo, hi = max(0, spec["start"] - 24), min(base["result"]["frames"], spec["end"] + 24)
                await asyncio.to_thread(
                    timeline.assemble,
                    self.media,
                    baseline,
                    base["result"]["frames"],
                    [(spec["start"], spec["end"], take / "patch.mp4")],
                    take / "review.mp4",
                    lo,
                    hi,
                )
                cancelled()
                project["candidate"] = {
                    **mask,
                    "id": jid,
                    "revision": project["revision"],
                    "review_start": lo,
                    "review_end": hi,
                    "auto_place": True,
                }
                output = await asyncio.to_thread(self.publish, take / "patch.mp4", "Clip", base, jid, frames, spec["start"])
                project["clips"].append(dict(id=jid, start=spec["start"], end=spec["end"], output=output["name"]))
            if spec:
                used = {p["prior_mask"]["token"]
                        for item in [project["mask"], project["candidate"], *project["edits"]] if item
                        for p in item["spec"]["people"] if p.get("prior_mask")}
                project["starting_masks"] = [
                    dict(token=m["token"], start=m["start"], end=m["end"],
                         spec={"people": [{} for _ in m["spec"]["people"]]})
                    for k, m in sources.items() if k in used
                ]
            atomic_json(folder / "project.json", project)
            take_saved = job["action"] == "generate"
            release(folder, before, assets(project))
            if take_saved:
                job.update(output=output, url="/library/" + output["name"])
                job.update(phase="Applying clip to timeline", percent=98)
                async with self.lock(base["name"]):
                    await self.edit(base, folder, project, "accept", {"id": jid}, publish_timeline=False)
                if base.get("parent_edit"):
                    try:
                        await self.state["sequence_editor"].place_generated(base, folder, spec, jid)
                        job["placed_sequence"] = base["parent_edit"]["name"]
                    except web.HTTPException as exc:
                        job["placement_message"] = exc.text
            job.update(state="complete", phase="Ready", percent=100)
        except InterruptedError:
            job.update(state="cancelled", phase="Cancelled")
        finally:
            excerpt.unlink(missing_ok=True)
            # Both directories belong exclusively to this server-generated UUID.
            if work.is_dir():
                shutil.rmtree(work, ignore_errors=True)
            if not take_saved and job["state"] != "complete" and take.is_dir():
                shutil.rmtree(take, ignore_errors=True)
