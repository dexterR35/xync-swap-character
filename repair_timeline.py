"""Frame-based repair recipes, MiniMax graphs and lossless mask compositing."""

import hashlib
import json
import re
import tempfile
from pathlib import Path

from workflow import PROMPT, build_workflow, detection_prompt

FPS = 24
COLORS = ("#4bd6a2", "#ac91ff", "#ffba62", "#54baff")


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":"), sort_keys=True).encode()).hexdigest()


def base_token(record):
    return digest(["original-mask-v1", record["mask_key"]])


def integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{label} must be a whole number from {low} to {high}.")
    return value


def coords(values):
    if not isinstance(values, list) or len(values) > 1024:
        raise ValueError("Too many points in one correction.")
    for p in values:
        if (
            not isinstance(p, list)
            or len(p) != 2
            or any(type(v) not in (int, float) or not 0 <= v <= 1 for v in p)
        ):
            raise ValueError("A point is outside the picture.")
    return values


def recipe(data, base, check_reference, prior_ready, require_refs=True, edits=()):
    total = base["result"]["frames"]
    start = integer(data.get("start"), 0, total - 1, "In frame")
    end = integer(data.get("end"), start + 1, total, "Out frame")
    submitted = data.get("people")
    if not isinstance(submitted, list) or not 1 <= len(submitted) <= 4:
        raise ValueError("Choose one to four people.")
    people = []
    for i, p in enumerate(submitted):
        if not isinstance(p, dict):
            raise ValueError("Invalid person settings.")
        color, role = p.get("color", COLORS[i]), p.get("role", "replace")
        negative_color = p.get("negative_color", "#ff6474")
        if (
            not isinstance(color, str)
            or not re.fullmatch(r"#[a-fA-F0-9]{6}", color)
            or role not in ("replace", "protect", "remove")
        ):
            raise ValueError("Choose a mask color and a valid role.")
        if not isinstance(negative_color, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", negative_color):
            raise ValueError("Choose a valid exclusion color.")
        prior = p.get("use_original", False)
        if type(prior) is not bool or prior and not prior_ready:
            raise ValueError("Load the original mask before using it as a starting mask.")
        original = prior
        saved = p.get("prior_mask")
        if saved is not None:
            if not isinstance(saved, dict) or original:
                raise ValueError("Choose one starting mask.")
            edit = next(
                (
                    e
                    for e in edits
                    if e["token"] == saved.get("token") and e["start"] <= start and end <= e["end"]
                ),
                None,
            )
            if not edit:
                raise ValueError("The chosen saved mask must cover the entire marked range.")
            layer = integer(saved.get("layer"), 0, len(edit["spec"]["people"]) - 1, "Saved mask layer")
            saved = dict(token=edit["token"], layer=layer, start=edit["start"])
            prior = True
        reference = p.get("reference") if role == "replace" else None
        target_type = p.get("target_type", "character")
        if target_type not in ("character", "object"):
            raise ValueError("Choose a character or object node.")
        extras = p.get("extra_references", []) if role == "replace" else []
        if not isinstance(extras, list) or len(extras) > 8 or (extras and not reference):
            raise ValueError(f"Choose up to nine reference photos for person {i + 1}.")
        if reference:
            for name in [reference, *extras]:
                check_reference(name)
        elif role == "replace" and require_refs:
            raise ValueError(f"Choose a reference photo for person {i + 1}.")
        prompt = p.get("prompt", "") if role == "replace" else ""
        if not isinstance(prompt, str) or len(prompt) > 2000:
            raise ValueError("Keep the replacement prompt within 2000 characters.")
        frame_only = p.get("frame_only", False)
        if type(frame_only) is not bool:
            raise ValueError("Choose a mask tracking mode.")
        ks = p.get("keys", [])
        if not isinstance(ks, list) or len(ks) > end - start or not (ks or prior):
            raise ValueError(f"Add an include point or paint a mask for person {i + 1}.")
        keys = []
        for k in ks:
            if not isinstance(k, dict):
                raise ValueError("Invalid correction frame.")
            frame = integer(k.get("frame"), start, end - 1, "Correction frame")
            pos, neg = coords(k.get("positive", [])), coords(k.get("negative", []))
            if frame_only and (pos or neg):
                raise ValueError("Use Paint and Erase for individual frames, or switch to tracking for point prompts.")
            strokes = k.get("strokes", [])
            absent = k.get("absent", False)
            if type(absent) is not bool or not isinstance(strokes, list) or len(strokes) > 160:
                raise ValueError("Invalid mask correction.")
            normalized = []
            for stroke in strokes:
                if not isinstance(stroke, dict) or type(stroke.get("include")) is not bool:
                    raise ValueError("Invalid brush stroke.")
                radius = stroke.get("radius")
                path = coords(stroke.get("path"))
                if type(radius) not in (int, float) or not 0.001 <= radius <= 0.25 or not path:
                    raise ValueError("Choose a brush size and draw inside the picture.")
                normalized.append(dict(include=stroke["include"], radius=radius, path=path))
            if not (absent or pos or prior or any(s["include"] for s in normalized)):
                raise ValueError(
                    f"Person {i + 1}, frame {frame}: add an include point or paint the target first."
                )
            keys.append(dict(frame=frame, positive=pos, negative=neg, strokes=normalized, absent=absent))
        if len({k["frame"] for k in keys}) != len(keys):
            raise ValueError("Combine corrections on the same frame.")
        subject = p.get("subject", "person")
        if (
            not isinstance(subject, str)
            or not re.fullmatch(r"[\w ,.'-]{1,100}", subject)
            or not subject.strip()
        ):
            raise ValueError(f"Enter a person or object description for mask {i + 1}.")
        people.append(
            dict(
                color=color.lower(),
                negative_color=negative_color.lower(),
                role=role,
                **({"target_type": "object"} if target_type == "object" else {}),
                reference=reference,
                **({"extra_references": extras} if extras else {}),
                **({"prompt": prompt.strip()} if prompt.strip() else {}),
                **({"frame_only": True} if frame_only else {}),
                use_original=original,
                **({"prior_mask": saved} if saved else {}),
                grow=integer(p.get("grow", 4), 0, 256, "Mask growth"),
                keys=sorted(keys, key=lambda k: k["frame"]),
                **({"subject": subject.strip()} if subject.strip() != "person" else {}),
            )
        )
    if require_refs and not any(p["role"] != "protect" for p in people):
        raise ValueError("Choose at least one target to replace or remove.")
    return {"start": start, "end": end, "people": people}


def mask_token(base, spec):
    people = [
        {k: v for k, v in p.items() if k not in ("reference", "extra_references", "prompt", "negative_color", "target_type")} for p in spec["people"]
    ]
    for p in people:
        # Replace and fill use identical segmentation and overlap ownership.
        if p["role"] == "remove":
            p["role"] = "replace"
    return digest(
        [
            "repair-mask-v7",
            base["name"],
            base["source"]["name"],
            base["mask_key"],
            spec["start"],
            spec["end"],
            base["settings"].get("expansion_px", 64),
            people,
        ]
    )


def settings_for(base, spec):
    offset = base["settings"].get("clip_start", 0)
    return {
        **base["settings"],
        "operation": "object" if base["settings"].get("operation") == "object" else "character",
        "reference_nodes": [],
        "duration_seconds": 0,
        "selection": "largest",
        "index": 0,
        "clip_start": offset + spec["start"] / FPS,
        "clip_end": offset + spec["end"] / FPS,
    }


def writer(token, layers, expansion_px=None):
    settings = [{k: p[k] for k in ("color", "role", "grow")} for p in layers]
    for layer, person in zip(settings, layers):
        if expansion_px is not None and person["role"] == "replace" and not person.get("frame_only"):
            layer.update(edit_growth=max(person["grow"], expansion_px), feather=12)
    return {
        "class_type": "XyncRepairWriteMasks",
        "inputs": {
            "images": ["prepare", 0],
            "source_frames": ["prepare", 5],
            "token": token,
            "layers": json.dumps(settings),
        },
    }


def original_output(token):
    out = writer(token, [dict(color=COLORS[0], role="replace", grow=0)])
    out["inputs"]["mask0"] = ["expand_mask", 0]
    return out


def use_excerpt(graph, file):
    if file:
        graph["source"]["inputs"]["file"] = file
        graph.pop("slice", None)
        graph["prepare"]["inputs"].update(video=["source", 0], duration_seconds=0.0)
    return graph


def mask_graph(base, spec, token, excerpt=None):
    if spec is None:
        graph = build_workflow(base["source"]["name"], None, base["settings"], base["result"]["frames"], True)
        graph = {k: v for k, v in graph.items() if not k.startswith(("mask_preview_", "mask_frame_"))}
        graph["repair_masks"] = original_output(token)
        return graph
    graph = build_workflow(
        base["source"]["name"], None, settings_for(base, spec), spec["end"] - spec["start"], True
    )
    graph = {k: v for k, v in graph.items() if k in ("source", "slice", "prepare", "sam")}
    out = writer(token, spec["people"], base["settings"].get("expansion_px", 64))
    prompts = {}
    for i, p in enumerate(spec["people"]):
        subject = p.get("subject", "person")
        tracking = {}
        if p.get("frame_only"):
            tracking["mode"] = "individual frames"
        else:
            prompt = prompts.setdefault(subject, f"subject_{i}")
            graph[prompt] = {
                "class_type": "CLIPTextEncode",
                "inputs": {"clip": ["sam", 1], "text": detection_prompt(subject)},
            }
            tracking.update(model=["sam", 0], conditioning=[prompt, 0])
            if subject != "person" and any(key.get("negative") for key in p["keys"]):
                graph["exclusion_subject"] = {"class_type": "CLIPTextEncode", "inputs": {
                    "clip": ["sam", 1], "text": "person:16",
                }}
                tracking["exclusion_conditioning"] = ["exclusion_subject", 0]
        keys = [{**key, "frame": key["frame"] - spec["start"]} for key in p["keys"]]
        name = f"track_{i}"
        saved = p.get("prior_mask", {})
        graph[name] = {
            "class_type": "XyncRepairTrack",
            "inputs": {
                "images": ["prepare", 0],
                "source_frames": ["prepare", 5],
                **tracking,
                "threshold": base["settings"].get("threshold", 0.35),
                "keys": json.dumps(keys),
                "prior": saved.get("token") or (base_token(base) if p["use_original"] else ""),
                "offset": spec["start"] - saved.get("start", 0),
                **({"prior_layer": saved["layer"]} if saved else {}),
            },
        }
        out["inputs"][f"mask{i}"] = [name, 0]
        out["inputs"][f"exclusion{i}"] = [name, 1]
    graph["repair_masks"] = out
    if not prompts:
        del graph["sam"]
    return use_excerpt(graph, excerpt)


def render_graph(base, spec, token, index, job_id, excerpt=None):
    person = spec["people"][index]
    settings = settings_for(base, spec)
    settings["operation"] = person.get("target_type", "character")
    if person.get("prompt"):
        settings["prompt"] = person["prompt"]
    elif settings["operation"] == "character" and settings["prompt"] == PROMPT:
        settings["prompt"] += (
            " Match the reference character's complete visible appearance from head to toe, "
            "including hairstyle, outfit, legs and footwear. Replace the source person's shoes "
            "with the reference footwear while preserving the source pose and occlusions."
        )
    graph = build_workflow(
        base["source"]["name"],
        person["reference"],
        settings,
        spec["end"] - spec["start"],
    )
    for n, image in enumerate(person.get("extra_references", []), 1):
        node = f"reference_{n}"
        graph[node] = {"class_type": "LoadImage", "inputs": {"image": image}}
        graph["reference_conditioning"]["inputs"][f"ref_images.ref_image_{n}"] = [node, 0]
        role = next((r["role"] for r in base["settings"].get("reference_nodes", []) if r["name"] == image), None)
        if role:
            graph["reference_conditioning"]["inputs"]["prompt"] += f" Use <Picture {n + 1}> as the {role.lower()} reference."
    graph = {
        k: v
        for k, v in graph.items()
        if k
        not in (
            "sam",
            "subject",
            "first_frame",
            "detect",
            "select",
            "track",
            "mask",
            "recover",
            "expand_mask",
        )
        and not k.startswith(("mask_preview_", "mask_frame_"))
    }
    graph["repair_mask"] = {
        "class_type": "XyncRepairLoadMask",
        "inputs": {"token": token, "layer": index, "images": ["prepare", 0], "source_frames": ["prepare", 5],
                   "kind": "edit"},
    }
    graph["window"]["inputs"]["mask"] = ["repair_mask", 0]
    if "object_composite" in graph:
        # Retain H3's decoded edges. The timeline applies the separate soft alpha.
        del graph["object_composite"], graph["source_excerpt"]
        graph["video"]["inputs"]["images"] = ["finish", 0]
    graph["save"]["inputs"]["filename_prefix"] = f"repair_work/{job_id}/person{index}"
    return use_excerpt(graph, excerpt)


def stage_excerpt(media, source, base_path, base, spec, target):
    """Cut on the swap's 24-fps frame grid, even for variable-frame-rate uploads."""
    w, h = int(base["result"]["width"]), int(base["result"]["height"])
    lo, hi = spec["start"], spec["end"]
    filters = (
        f"setpts=PTS-STARTPTS,fps=24:round=near:eof_action=round,tpad=stop_mode=clone:stop=2,"
        f"trim=start_frame={lo}:end_frame={hi},setpts=PTS-STARTPTS,"
        f"scale=w='ceil(max({w},{h}*dar)-1e-6)':h='ceil(max({h},{w}/dar)-1e-6)':flags=lanczos,"
        f"setsar=1,crop={w}:{h}"
    )
    args = [
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-ss",
        str(base["settings"].get("clip_start", 0)),
        "-i",
        str(source),
        "-ss",
        f"{lo / FPS:.9f}",
        "-i",
        str(base_path),
        "-map",
        "0:v:0",
        "-map",
        "1:a:0?",
        "-vf",
        filters,
        "-af",
        "asetpts=PTS-STARTPTS",
        "-t",
        f"{(hi - lo) / FPS:.9f}",
        "-c:v",
        "ffv1",
        "-threads",
        "4",
        "-c:a",
        "pcm_s16le",
        str(target),
    ]
    media("ffmpeg", args, max(180, int(hi / FPS * 6)))


def visible_segments(base_path, total, edits, start=0, end=None):
    """Last accepted edit owns each frame, including partially overlapping edits."""
    end = total if end is None else end
    cuts = {start, end}
    for lo, hi, path in edits:
        cuts.update(v for v in (lo, hi) if start < v < end)
    cuts = sorted(cuts)
    spans = []
    for lo, hi in zip(cuts, cuts[1:]):
        item = next(((p, lo - a) for a, b, p in reversed(edits) if a <= lo < b), (base_path, lo))
        if spans and spans[-1][0] == item[0] and spans[-1][1] + spans[-1][2] == item[1]:
            spans[-1][2] += hi - lo
        else:
            spans.append([*item, hi - lo])
    return spans


def encode_spans(media, spans, output, audio_input=None, start=0, copy_audio=False):
    args = ["-v", "error", "-nostdin", "-y", "-filter_complex_threads", "2"]
    filters = []
    for i, (path, offset, frames) in enumerate(spans):
        args += ["-ss", f"{offset / FPS:.9f}", "-threads", "1", "-i", str(path)]
        filters.append(f"[{i}:v]trim=end_frame={frames},setpts=PTS-STARTPTS,setsar=1[v{i}]")
    filters.append(
        "".join(f"[v{i}]" for i in range(len(spans)))
        + f"concat=n={len(spans)}:v=1:a=0,settb=1/{FPS},setpts=N[v]"
    )
    if audio_input is not None:
        if start:
            args += ["-ss", f"{start / FPS:.9f}"]
        args += ["-i", str(audio_input)]
    args += ["-filter_complex", ";".join(filters), "-map", "[v]"]
    if audio_input is not None:
        args += ["-map", f"{len(spans)}:a:0?"]
        args += ["-c:a", "copy"] if copy_audio else ["-c:a", "aac", "-b:a", "192k"]
    duration = sum(n for _, _, n in spans) / FPS
    args += [
        "-t",
        f"{duration:.9f}",
        "-c:v",
        "libx264",
        "-crf",
        "16",
        "-preset",
        "veryfast",
        "-threads",
        "4",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(output),
    ]
    media("ffmpeg", args, max(180, int(duration * 10)))


def assemble(media, base, total, edits, output, start=0, end=None):
    end = total if end is None else end
    spans = visible_segments(base, total, edits, start, end)
    full = start == 0 and end == total
    if len(spans) <= 12:
        encode_spans(media, spans, output, base, start, full)
        return
    # Limit concurrent decoders and the Windows command line length. Encoded
    # batches are joined by stream copy, so there is only one video encode.
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        folder = Path(temp)
        entries = []
        for i in range(0, len(spans), 12):
            group = spans[i : i + 12]
            name = f"batch{i}.mp4"
            encode_spans(media, group, folder / name)
            entries.extend([f"file '{name}'", f"duration {sum(n for _, _, n in group) / FPS:.9f}"])
        listing = folder / "list.ffconcat"
        listing.write_text("\n".join(entries) + "\n", encoding="ascii")
        args = ["-v", "error", "-nostdin", "-y", "-f", "concat", "-safe", "1", "-i", str(listing)]
        if start:
            args += ["-ss", f"{start / FPS:.9f}"]
        args += ["-i", str(base), "-map", "0:v:0", "-map", "1:a:0?", "-c:v", "copy"]
        args += ["-c:a", "copy"] if full else ["-c:a", "aac", "-b:a", "192k"]
        args += ["-t", f"{(end - start) / FPS:.9f}", "-movflags", "+faststart", str(output)]
        media("ffmpeg", args, 180)


def composite(media, baseline, start, end, layers, output):
    args = [
        "-v",
        "error",
        "-nostdin",
        "-y",
        "-filter_complex_threads",
        "2",
        "-ss",
        f"{start / FPS:.9f}",
        "-i",
        str(baseline),
    ]
    filters = ["[0:v]setpts=PTS-STARTPTS,format=gbrp[base0]"]
    for i, (video, mask) in enumerate(layers):
        args += ["-i", str(video), "-i", str(mask)]
        filters.extend(
            [
                f"[{2 * i + 1}:v]format=gbrp[v{i}]",
                f"[{2 * i + 2}:v]format=gbrp[m{i}]",
                f"[base{i}][v{i}][m{i}]maskedmerge[base{i + 1}]",
            ]
        )
    args += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[base{len(layers)}]",
        "-map",
        "0:a:0?",
        "-t",
        f"{(end - start) / FPS:.9f}",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "15",
        "-preset",
        "veryfast",
        "-threads",
        "4",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output),
    ]
    media("ffmpeg", args, max(180, int((end - start) / FPS * 10)))
