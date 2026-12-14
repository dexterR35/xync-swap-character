"""Recover visible background from nearby aligned frames, then fill remaining holes."""

from contextlib import ExitStack


def fill_frame(rgb, matte, neighbors):
    import cv2
    import numpy as np

    x, y, w, h = cv2.boundingRect(matte)
    if not w or not h:
        return rgb
    region = np.s_[
        max(0, y - 12) : min(rgb.shape[0], y + h + 12), max(0, x - 12) : min(rgb.shape[1], x + w + 12)
    ]
    original = rgb[region]
    missing = matte[region].copy()
    restored = original.copy()
    # Nearby uncovered pixels are useful for a locked camera. Check the visible
    # ring on this shot before borrowing to avoid carrying a cut or pan into the hole.
    edge = (cv2.dilate(missing, np.ones((11, 11), np.uint8)) != 0) & (missing == 0)
    for donor, occupied in neighbors:
        available = occupied[region] == 0
        take = (missing != 0) & available
        if not take.any():
            continue
        common = edge & available
        if common.sum() < max(24, int(edge.sum() * 0.45)):
            continue
        pixels = donor[region]
        error = np.abs(original[common].astype(np.int16) - pixels[common]).max(axis=1)
        if np.count_nonzero(error < 18) < 0.85 * len(error):
            continue
        restored[take] = pixels[take]
        missing[take] = 0
        if not missing.any():
            break
    if missing.any():
        restored = cv2.inpaint(restored, missing, 5, cv2.INPAINT_TELEA)
    output = rgb.copy()
    output[region] = restored
    return output


def fill_region(video, start, count, mask_file, target, cancelled, other_masks=()):
    import av
    import numpy as np

    with ExitStack() as stack:
        src = stack.enter_context(av.open(str(video)))
        dst = stack.enter_context(av.open(str(target), "w"))
        stream = src.streams.video[0]
        first_pts = stream.start_time or 0
        src.seek(first_pts + int(start / 24 / stream.time_base), stream=stream, backward=True)
        source = (
            f for f in src.decode(stream) if round((f.pts - first_pts) * stream.time_base * 24) >= start
        )
        masks = [stack.enter_context(av.open(str(p))).decode(video=0) for p in (mask_file, *other_masks)]
        out = dst.add_stream("libx264", rate=24)
        out.width, out.height = stream.width, stream.height
        out.pix_fmt = "yuv420p"
        out.options = {"crf": "15", "preset": "veryfast", "threads": "2"}
        window = {}
        next_frame = 0
        for i in range(count):
            cancelled()
            while next_frame < min(count, i + 7):
                frame = next(source, None)
                if frame is None:
                    raise ValueError("The removal clip ended before the marked Out frame.")
                mattes = []
                for decoder in masks:
                    mask = next(decoder, None)
                    if mask is None:
                        raise ValueError("The removal mask ended before the selected range.")
                    mattes.append((mask.to_ndarray(format="gray") > 127).astype(np.uint8))
                occupied = mattes[0] if len(mattes) == 1 else np.maximum.reduce(mattes)
                window[next_frame] = (frame.to_ndarray(format="bgr24"), mattes[0], occupied)
                next_frame += 1
            rgb, matte, _ = window[i]
            neighbors = (
                (window[j][0], window[j][2]) for delta in (-1, 1, -3, 3, -6, 6) if (j := i + delta) in window
            )
            picture = fill_frame(rgb, matte, neighbors)
            for packet in out.encode(av.VideoFrame.from_ndarray(picture, format="bgr24")):
                dst.mux(packet)
            window.pop(i - 6, None)
        for packet in out.encode():
            dst.mux(packet)
