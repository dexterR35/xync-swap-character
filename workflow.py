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
    selection = choice("selection", "largest", ("largest", "leftmost", "rightmost", "index"))
    return {
        "resolution": choice("resolution", resolution, ("480", "768")),
        "duration_seconds": duration,
        "subject": text("subject", "person", 120),
        "selection": selection,
        "index": number("index", 0, 0, 15, int) if selection == "index" else 0,
        "threshold": number("threshold", 0.35, 0.1, 0.9, float),
        "expansion_px": number("expansion_px", 64, 0, 256, int),
        "window_frames": window,
        "history_frames": history,
        "seed": str(seed),
        "seed_mode": choice("seed_mode", "fixed", ("fixed", "increment")),
        "prompt": text("prompt", PROMPT, 2000, multiline=True),
        "notes": text("notes", "", 1000, required=False, multiline=True),
    }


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
    frames = max(1, math.floor(source["duration"] * 24 + 0.5))
    if settings["duration_seconds"]:
        frames = min(frames, max(1, math.floor(settings["duration_seconds"] * 24)))
    frames = min(frames, MAX_FRAMES)
    window = settings["window_frames"]
    windows = 1 + math.ceil(max(0, frames - window) / (window - bool(settings["history_frames"])))
    return {"width": width, "height": height, "frames": frames, "windows": windows}


def sample_frames(frames):
    return sorted({0, (frames - 1) // 3, 2 * (frames - 1) // 3, frames - 1})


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
    graph["subject"]["inputs"]["text"] = settings["subject"]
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
    for slot, frame in enumerate(sample_frames(frames)):
        key = f"mask_frame_{slot}"
        graph[key] = {"class_type": "ImageFromBatch", "inputs": {
            "image": ["expand_mask", 1], "batch_index": frame, "length": 1,
        }}
        graph[f"mask_preview_{slot}"] = {"class_type": "PreviewImage", "inputs": {"images": [key, 0]}}
    return graph

