"""Build the native H3 Relay 2.0 Character Swap graph."""
import json
import math
import re
import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODELS = json.loads((ROOT / "models.json").read_text(encoding="utf-8"))
WINDOWS = tuple(range(22, 363, 17))
HISTORY = (0, 1, *range(18, 342, 17))
MAX_FRAMES = 3592
PROMPT = (
    "Replace the selected person in <Video 1> with the character in <Picture 1>. "
    "Keep the reference character's face, hair and clothing. Follow the source "
    "performance's pose, gaze, expression and movement. Preserve the scene and the other people."
)
MASK_NODES = (
    "source", "prepare", "sam", "subject", "first_frame", "detect",
    "select", "track", "mask", "recover", "expand_mask",
)
MASK_SETTINGS = ("resolution", "duration_seconds", "subject", "selection", "index", "threshold", "expansion_px")
RANGE_FIELDS = ("clip_start", "clip_end")
POINT_FIELDS = ("anchor_frame", "point_x", "point_y")
PROMPTS = {
    "character": PROMPT,
    "object": "Replace the selected object in <Video 1> with the object in <Picture 1>. Match its position, scale, lighting and movement.",
    "motion": "Animate the subject in <Picture 1> using the performance, timing and camera movement of <Video 1>. Follow the appearance of the reference.",
}
REFERENCE_ROLES = ("Character", "Outfit", "Prop", "Location")


def reference_nodes(data, lookup):
    nodes = data.get("reference_nodes", [])
    if not isinstance(nodes, list) or len(nodes) > 8:
        raise ValueError("Choose up to eight supporting reference images.")
    result = []
    for node in nodes:
        if not isinstance(node, dict) or node.get("role") not in REFERENCE_ROLES:
            raise ValueError("Choose a role for each reference image.")
        image = lookup(node.get("name"))
        result.append(dict(name=image["name"], role=node["role"], label=image["original_name"]))
    return result


def validate_settings(payload, resolution="480"):
    def choice(key, default, values):
        value = payload.get(key, default)
        if value not in values:
            raise ValueError(f"{key.replace('_', ' ').capitalize()} must be one of {', '.join(map(str, values))}.")
        return value

    def number(key, default, low, high, kind):
        value = payload.get(key, default)
        label = key.replace("_", " ").capitalize()
        if type(value) not in (int, float) or not low <= value <= high or (kind is int and int(value) != value):
            raise ValueError(f"{label} must be {'an integer' if kind is int else 'a number'} from {low} to {high}.")
        return kind(value)

    def text(key, default, limit, required=True, multiline=False):
        value = payload.get(key, default)
        if not isinstance(value, str) or len(value) > limit or required and not value.strip() or any(
            not char.isprintable() and not (multiline and char in "\r\n\t") for char in value
        ):
            raise ValueError(f"{key.capitalize()} must contain {'1' if required else '0'}–{limit} printable characters.")
        return value.strip()

    window = number("window_frames", 124, 22, 362, int)
    history = number("history_frames", 18, 0, 341, int)
    if window not in WINDOWS or history not in HISTORY:
        raise ValueError("Choose a supported window and history frame count.")
    if history >= window:
        raise ValueError("History must be smaller than the generation window.")
    duration = number("duration_seconds", 0, 0, 149.6, float)
    if not math.isclose(duration * 10, round(duration * 10), abs_tol=1e-8):
        raise ValueError("Length must be in tenths of a second.")
    seed = payload.get("seed")
    if seed is None or seed == "":
        seed = secrets.randbits(64)
    elif type(seed) is int or isinstance(seed, str) and re.fullmatch(r"[0-9]{1,20}", seed):
        seed = int(seed)
        if not 0 <= seed < 2**64:
            raise ValueError("Seed must be an unsigned 64-bit integer.")
    else:
        raise ValueError("Seed must be an unsigned 64-bit integer.")
    selection = choice("selection", "largest", ("largest", "leftmost", "rightmost", "index", "point"))
    start = number("clip_start", 0, 0, 150, float)
    end = number("clip_end", None, 0, 150, float) if payload.get("clip_end") is not None else None
    if end is not None and (end <= start or duration):
        raise ValueError("Choose an end after the start. Use either an end time or a legacy length.")
    operation = choice("operation", "character", tuple(PROMPTS))
    return {
        "operation": operation,
        "resolution": choice("resolution", resolution, ("480", "768")),
        "duration_seconds": duration,
        "clip_start": start,
        "clip_end": end,
        "anchor_frame": number("anchor_frame", None, 0, MAX_FRAMES-1, int) if selection == "point" else None,
        "point_x": number("point_x", None, 0, 1, float) if selection == "point" else None,
        "point_y": number("point_y", None, 0, 1, float) if selection == "point" else None,
        "subject": text("subject", "person", 120),
        "selection": selection,
        "index": number("index", 0, 0, 15, int) if selection == "index" else 0,
        "threshold": number("threshold", 0.35, 0.1, 0.9, float),
        "expansion_px": number("expansion_px", 8 if operation == "object" else 64, 0, 256, int),
        "window_frames": window,
        "history_frames": history,
        "seed": str(seed),
        "seed_mode": choice("seed_mode", "fixed", ("fixed", "increment")),
        "prompt": text("prompt", PROMPTS[operation], 2000, multiline=True),
        "notes": text("notes", "", 1000, required=False, multiline=True),
    }


def clip_frames(source, settings):
    start = settings.get("clip_start", 0)
    end = settings.get("clip_end")
    total = source["duration"]
    if start >= total or (end is not None and end > total + 0.000001):
        raise ValueError("Choose start and end times inside the source video.")
    if start or end is not None:
        length = (total if end is None else end) - start
        if settings["duration_seconds"]:
            length = min(length, settings["duration_seconds"])
        frames = math.floor(length * 24 + 1e-7)
        if frames < 1:
            raise ValueError("Select at least one frame (1/24 second).")
    else:
        frames = max(1, math.floor(total * 24 + 0.5))
        if settings["duration_seconds"]:
            frames = min(frames, max(1, math.floor(settings["duration_seconds"] * 24)))
    if frames > MAX_FRAMES:
        raise ValueError("Shorten the selected range to 149.6 seconds or less.")
    if settings.get("selection") == "point" and not 0 <= settings["anchor_frame"] < frames:
        raise ValueError("Choose a target frame within the selected range.")
    return frames


def estimate(source, settings):
    width, height = source["width"], source["height"]
    budget = 500_000 if settings["resolution"] == "480" else 1_000_000
    if width * height > budget or width % 32 or height % 32:
        ideal_w, ideal_h = math.sqrt(budget * width / height), math.sqrt(budget * height / width)
        candidates = []
        for w in range(32, min(16384, budget // 32) + 1, 32):
            cap = min(16384, budget // w // 32 * 32)
            for h in {max(32, min(cap, round_h * 32)) for round_h in
                      (math.floor(ideal_h / 32), math.ceil(ideal_h / 32))}:
                candidates.append((math.log(w / ideal_w)**2 + math.log(h / ideal_h)**2, -w * h, w, h))
        _, _, width, height = min(candidates)
    frames = clip_frames(source, settings)
    window = settings["window_frames"]
    windows = 1 + math.ceil(max(0, frames - window) / (window - bool(settings["history_frames"])))
    return {"width": width, "height": height, "frames": frames, "windows": windows}


def sample_frames(frames):
    return sorted({0, (frames - 1) // 3, 2 * (frames - 1) // 3, frames - 1})


def detection_prompt(subject):
    # SAM3 defaults to one match per category. Keep explicit user limits.
    parts = [part.strip() for part in subject.split(",") if part.strip()]
    return ", ".join(part if re.search(r":\s*\d+(?:\.\d+)?$", part) else part + ":16" for part in parts)


def build_workflow(source, reference, settings, frames, mask_only=False):
    graph = json.loads((ROOT / "workflows" / "character-swap-api.json").read_text(encoding="utf-8"))
    graph["source"]["inputs"]["file"] = source
    for node, keys in (
        ("prepare", ("resolution", "duration_seconds")),
        ("select", ("selection", "index")),
        ("detect", ("threshold",)),
        ("expand_mask", ("expansion_px",)),
    ):
        graph[node]["inputs"].update({key: settings[key] for key in keys})
    graph["subject"]["inputs"]["text"] = detection_prompt(settings["subject"])
    del graph["mask_preview"]
    if mask_only:
        graph = {key: graph[key] for key in MASK_NODES}
    else:
        graph["reference"]["inputs"]["image"] = reference
        graph["reference_conditioning"]["inputs"]["prompt"] = settings["prompt"]
        graph["plan"]["inputs"].update(
            window_frames=str(settings["window_frames"]), history_frames=str(settings["history_frames"]),
            seed=int(settings["seed"]), seed_mode=settings["seed_mode"],
        )
        graph["save"]["inputs"]["filename_prefix"] = "Swap"
    if settings.get("clip_start") or settings.get("clip_end") is not None:
        graph["slice"] = {"class_type": "Video Slice", "inputs": {
            "video": ["source", 0], "start_time": settings.get("clip_start", 0),
            "duration": frames / 24, "strict_duration": False,
        }}
        # H3 caps its duration field at 149.66 s. At 3592 frames, use the
        # complete slice so the rounded limit cannot reject or drop the last frame.
        duration = 0.0 if frames == MAX_FRAMES else (frames + 1e-8) / 24
        graph["prepare"]["inputs"].update(video=["slice", 0], duration_seconds=duration)
    if settings["selection"] == "point":
        graph["first_frame"]["inputs"]["batch_index"] = settings["anchor_frame"]
        for key in ("select", "mask", "recover"):
            del graph[key]
        graph["track"] = {"class_type": "XyncSwapPointTrack", "inputs": {
            "images": ["prepare", 0], "source_frames": ["prepare", 5], "model": ["sam", 0],
            "candidates": ["detect", 0], **{k: settings[k] for k in POINT_FIELDS},
        }}
        graph["expand_mask"]["class_type"] = "XyncSwapExpandPointMask"
        graph["expand_mask"]["inputs"]["masks"] = ["track", 0]
    if not mask_only:
        operation = settings.get("operation", "character")
        conditioning = graph["reference_conditioning"]["inputs"]
        for i, node in enumerate(settings.get("reference_nodes", []), 1):
            key = f"reference_{i}"
            graph[key] = {"class_type": "LoadImage", "inputs": {"image": node["name"]}}
            conditioning[f"ref_images.ref_image_{i}"] = [key, 0]
            conditioning["prompt"] += f" Use <Picture {i + 1}> as the {node['role'].lower()} reference."
        if operation in ("object", "motion"):
            for key in ("sampling_memory", "schedule"):
                graph[key]["inputs"]["model"] = ["turbo", 0]
            del graph["adapter"]
        if operation == "motion":
            # Use the whole source window as a performance reference with a fresh target latent.
            for key in (*MASK_NODES[2:], "encode_source", "edit_mask"):
                graph.pop(key, None)
            graph["window"]["inputs"].pop("mask")
            for key, field in (("guide", "latent"), ("sampling_memory", "latent"), ("sample", "latent_image")):
                graph[key]["inputs"][field] = ["history", 1]
            return graph
        if operation == "object":
            graph["source_excerpt"] = {"class_type": "ImageFromBatch", "inputs": {
                "image": ["prepare", 0], "batch_index": 0, "length": frames,
            }}
            graph["object_composite"] = {"class_type": "ImageCompositeMasked", "inputs": {
                "destination": ["source_excerpt", 0], "source": ["finish", 0], "mask": ["expand_mask", 0],
                "x": 0, "y": 0, "resize_source": False,
            }}
            graph["video"]["inputs"]["images"] = ["object_composite", 0]
    for slot, frame in enumerate(sample_frames(frames)):
        key = f"mask_frame_{slot}"
        graph[key] = {"class_type": "ImageFromBatch", "inputs": {
            "image": ["expand_mask", 1], "batch_index": frame, "length": 1,
        }}
        graph[f"mask_preview_{slot}"] = {"class_type": "PreviewImage", "inputs": {"images": [key, 0]}}
    return graph

