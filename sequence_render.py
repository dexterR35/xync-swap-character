"""Frame-aligned CPU assembly of the main picture, video overlays and mask edits."""

import math
import tempfile
from pathlib import Path
from repair_timeline import integer

FPS = 24
MAX_FRAMES = FPS * 1800


def validate(data, assets):
    main, overlays = data.get("main"), data.get("overlays")
    if not isinstance(main, list) or not 1 <= len(main) <= 128:
        raise ValueError("Keep between 1 and 128 clips on the main track.")
    if not isinstance(overlays, list) or len(overlays) > 64:
        raise ValueError("Use up to 64 overlay clips.")

    def clip(item):
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("asset"), str)
            or item["asset"] not in assets
        ):
            raise ValueError("Choose media from this project.")
        asset = item["asset"]
        limit = assets[asset]["frames"]
        lo = integer(item.get("in"), 0, limit - 1, "Source In")
        count = integer(item.get("frames"), 1, limit - lo, "Clip length")
        return {"asset": asset, "in": lo, "frames": count}

    spans = [clip(item) for item in main]
    total = sum(s["frames"] for s in spans)
    if total > MAX_FRAMES:
        raise ValueError("The sequence can be up to 30 minutes long.")
    layers = []
    for item in overlays:
        out = clip(item)
        out["at"] = integer(item.get("at"), 0, total - out["frames"], "Overlay position")
        out["track"] = integer(item.get("track"), 1, 4, "Video layer")
        for key, low, high in (("x", 0, 100), ("y", 0, 100), ("size", 5, 100), ("opacity", 1, 100)):
            out[key] = integer(item.get(key), low, high, key.capitalize())
        layers.append(out)
    layers.sort(key=lambda c: (c["track"], c["at"]))
    for a, b in zip(layers, layers[1:]):
        if a["track"] == b["track"] and a["at"] + a["frames"] > b["at"]:
            raise ValueError("Overlapping overlays must be on different video layers.")
    return {"main": spans, "overlays": layers}


def render(media, spec, assets, width, height, output):
    total = sum(s["frames"] for s in spec["main"])
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tmp = Path(tmp)
        # Bound open decoders and memory. Each job opens only the active clips in its interval.
        bounds = {0, total}
        pos = 0
        for clip in spec["main"]:
            pos += clip["frames"]
            bounds.add(pos)
        for clip in spec["overlays"]:
            bounds.update((clip["at"], clip["at"] + clip["frames"]))
        bounds = sorted(bounds)
        at = index = 0
        paths = []
        for n, (lo, hi) in enumerate(zip(bounds, bounds[1:])):
            while at + spec["main"][index]["frames"] <= lo:
                at += spec["main"][index]["frames"]
                index += 1
            base = spec["main"][index]
            active = [o for o in spec["overlays"] if o["at"] <= lo < o["at"] + o["frames"]]
            layers = [(base, base["in"] + lo - at)] + [(o, o["in"] + lo - o["at"]) for o in active]
            target = tmp / f"part{n}.nut"
            render_interval(media, assets, width, height, layers, hi - lo, target)
            paths.extend((f"file '{target.name}'", f"duration {(hi - lo) / FPS:.9f}"))
        manifest = tmp / "parts.ffconcat"
        manifest.write_text("\n".join(paths), encoding="ascii")
        media(
            "ffmpeg",
            [
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                str(manifest),
                "-map",
                "0:v",
                "-map",
                "0:a",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-t",
                f"{total / FPS:.9f}",
                "-video_track_timescale",
                "24000",
                "-movflags",
                "+faststart",
                str(output),
            ],
            max(180, total // 6),
        )


def render_interval(media, assets, w, h, layers, count, output):
    args = ["-v", "error", "-nostdin", "-y", "-filter_complex_threads", "2"]
    filters = []
    duration = f"{count / FPS:.9f}"
    for i, (clip, seek) in enumerate(layers):
        record = assets[clip["asset"]]
        if record.get("still"):
            args += ["-loop", "1", "-framerate", "24"]
        else:
            args += ["-ss", f"{seek / FPS:.9f}"]
        args += ["-threads", "2", "-i", str(record["path"])]
        scale_w = max(2, 2 * math.floor(w * clip.get("size", 100) / 200))
        scale_h = max(2, 2 * math.floor(h * clip.get("size", 100) / 200))
        video = (
            f"[{i}:v:0]setpts=PTS-STARTPTS,fps=24,tpad=stop_mode=clone:stop=-1,"
            f"trim=end_frame={count},scale={scale_w}:{scale_h}:force_original_aspect_ratio=decrease:"
            "force_divisible_by=2:reset_sar=1,setsar=1"
        )
        if i == 0:
            filters.append(video + f",pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,format=yuv420p[v0]")
        else:
            filters.append(video + f",format=rgba,colorchannelmixer=aa={clip['opacity'] / 100:.3f}[o{i}]")
            filters.append(
                f"[v{i - 1}][o{i}]overlay=x='(W-w)*{clip['x']}/100':y='(H-h)*{clip['y']}/100':shortest=1[v{i}]"
            )
    audio = (
        "[0:a:0]asetpts=PTS-STARTPTS,aresample=48000,apad"
        if assets[layers[0][0]["asset"]].get("audio")
        else "anullsrc=r=48000:cl=stereo"
    )
    filters.append(
        audio + f",aformat=sample_fmts=s16:channel_layouts=stereo,atrim=end_sample={count * 2000}[a]"
    )
    args += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[v{len(layers) - 1}]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-bf",
        "0",
        "-threads",
        "4",
        "-preset",
        "veryfast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_s16le",
        "-t",
        duration,
        str(output),
    ]
    media("ffmpeg", args, max(180, count // 2))
