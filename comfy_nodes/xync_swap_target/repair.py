"""Tracked correction keyframes and lossless masks for the original swap editor."""

import json
import re
from contextlib import ExitStack, contextmanager
from pathlib import Path

import av
import cv2
import numpy as np
import torch
from scipy.ndimage import distance_transform_edt
import comfy.model_management as mm
import comfy.utils
import torch.nn.functional as F
from comfy.model_management import throw_exception_if_processing_interrupted
from comfy_extras.nodes_sam3 import SAM3_Detect, SAM3_TrackToMask, SAM3_VideoTrack
from .matte import between_tracks, layer_regions, stable_frame

ROOT = Path(__file__).resolve().parents[2] / ".runtime" / "repair_masks"


def directory(token):
    if not re.fullmatch(r"[a-f0-9]{64}", token):
        raise ValueError("Invalid repair mask identifier.")
    return ROOT / token


@contextmanager
def encoder(path, width, height, gray=False):
    with av.open(str(path), "w") as container:
        stream = container.add_stream("ffv1" if gray else "libx264", rate=24)
        stream.width, stream.height = width, height
        stream.pix_fmt = "gray" if gray else "yuv420p"
        if not gray:
            stream.options = {"crf": "17", "preset": "veryfast"}

        def write(array):
            frame = av.VideoFrame.from_ndarray(
                np.ascontiguousarray(array), format="gray" if gray else "rgb24"
            )
            for packet in stream.encode(frame):
                container.mux(packet)

        yield write
        for packet in stream.encode():
            container.mux(packet)


class RepairTrack:
    CATEGORY = "Xync swap/repair"
    FUNCTION = "track"
    RETURN_TYPES = ("MASK", "MASK")
    RETURN_NAMES = ("target", "exclusions")

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "source_frames": ("INT",),
                "keys": ("STRING",),
                "prior": ("STRING",),
                "offset": ("INT", {"min": 0}),
            },
            "optional": {
                "model": ("MODEL",),
                "conditioning": ("CONDITIONING",),
                "exclusion_conditioning": ("CONDITIONING",),
                "mode": (["track between corrections", "individual frames"],),
                "prior_layer": ("INT", {"default": 0, "min": 0, "max": 3}),
                "threshold": ("FLOAT", {"default": 0.35, "min": 0.1, "max": 0.9}),
            },
        }

    def track(
        self, images, source_frames, model=None, conditioning=None, keys="[]", prior="", offset=0,
        prior_layer=0, threshold=0.35, mode="track between corrections", exclusion_conditioning=None
    ):
        anchors = json.loads(keys)
        height, width = images.shape[1:3]
        result = torch.zeros(source_frames, height, width, dtype=torch.bool)
        exclusions = torch.zeros_like(result)
        exclusion_keys = []
        if prior:
            with av.open(str(directory(prior) / f"mask{prior_layer}.mkv")) as container:
                count = 0
                for n, frame in enumerate(container.decode(video=0)):
                    if n >= offset + source_frames:
                        break
                    if n >= offset:
                        result[count] = torch.from_numpy(frame.to_ndarray(format="gray").copy()) > 127
                        count += 1
                if count != source_frames:
                    raise ValueError("Original mask does not cover this repair range.")
            excluded_path = directory(prior) / f"exclusion{prior_layer}.mkv"
            if excluded_path.is_file():
                with av.open(str(excluded_path)) as container:
                    for n, frame in enumerate(container.decode(video=0)):
                        if offset <= n < offset + source_frames:
                            exclusions[n - offset] = torch.from_numpy(frame.to_ndarray(format="gray").copy()) > 127
        if not anchors:
            return result, exclusions
        frame_only = mode == "individual frames"
        if not frame_only and (model is None or conditioning is None):
            raise ValueError("Connect the SAM model and text conditioning to track between corrections.")
        priors = {k["frame"]: result[k["frame"]].clone() for k in anchors} if prior else {}
        if not frame_only:
            result.zero_()

        def propagate(frames, seed):
            throw_exception_if_processing_interrupted()
            data = SAM3_VideoTrack.execute(images=frames, model=model, initial_mask=seed, max_objects=1)[0]
            return SAM3_TrackToMask.execute(track_data=data, object_indices="0")[0].cpu() > 0.5

        for key in anchors:
            throw_exception_if_processing_interrupted()
            frame = key["frame"]
            if not 0 <= frame < source_frames:
                raise ValueError("The correction frame falls outside the decoded footage.")
            if key.get("absent"):
                result[frame].zero_()
                continue
            if frame_only and (key["positive"] or key["negative"]):
                raise ValueError("Individual frames use brush strokes. Select tracking for point prompts.")
            positive = list(key["positive"])
            prior_mask = priors.get(frame)
            if not positive and key["negative"] and prior_mask is not None and prior_mask.any():
                y, x = np.unravel_index(distance_transform_edt(prior_mask.numpy()).argmax(), (height, width))
                positive.append([(x + 0.5) / width, (y + 0.5) / height])
            if positive:
                seed = corrected_seed(
                    model,
                    conditioning,
                    images[frame : frame + 1],
                    positive,
                    key["negative"],
                    prior_mask,
                    threshold,
                )
            else:
                seed = prior_mask[None].float() if prior_mask is not None else torch.zeros(1, height, width)
            if key["strokes"]:
                painted = (seed[0].numpy() > 0.5).astype("uint8")
                for stroke in key["strokes"]:
                    xy = np.array(
                        [
                            [min(width - 1, int(x * width)), min(height - 1, int(y * height))]
                            for x, y in stroke["path"]
                        ],
                        np.int32,
                    )
                    radius = max(1, round(stroke["radius"] * min(width, height)))
                    value = int(stroke["include"])
                    cv2.polylines(painted, [xy], False, value, 2 * radius)
                    for point in (xy[0], xy[-1]):
                        cv2.circle(painted, tuple(point), radius, value, -1)
                seed = torch.from_numpy(painted)[None].float()
            result[frame] = seed[0].cpu() > 0.5
            if not frame_only and key["negative"]:
                excluded = excluded_seed(model, conditioning, images[frame:frame + 1],
                                         key["positive"], key["negative"], threshold)
                if exclusion_conditioning is not None:
                    excluded |= excluded_seed(model, exclusion_conditioning, images[frame:frame + 1],
                                              key["positive"], key["negative"], threshold)
                exclusions[frame] = excluded & ~result[frame]
                if exclusions[frame].any():
                    exclusion_keys.append({"frame": frame})
            elif not frame_only and exclusions[frame].any():
                exclusion_keys.append({"frame": frame})
            if frame_only:
                continue
            if not result[frame].any():
                raise ValueError(
                    "The selected points produced an empty mask. Add an include point inside the person."
                )
        if frame_only:
            return result, exclusions
        result = track_segments(images, anchors, result, propagate)
        if exclusion_keys:
            exclusions = track_segments(images, exclusion_keys, exclusions, propagate)
            for f in range(source_frames):
                if exclusions[f].any():
                    continue
                throw_exception_if_processing_interrupted()
                candidates = SAM3_Detect.execute(
                    model=model, image=images[f:f + 1],
                    conditioning=exclusion_conditioning if exclusion_conditioning is not None else conditioning,
                    threshold=threshold, refine_iterations=2, individual_masks=True)[0].cpu() > .5
                for candidate in candidates:
                    overlap = (candidate & result[f]).sum()
                    smaller = min(int(candidate.sum()), int(result[f].sum()))
                    # Preserve other detected subjects, keeping the corrected
                    # replacement's identity when re-acquiring an empty track.
                    if smaller and overlap / smaller < .2:
                        exclusions[f] |= candidate & ~result[f]
        return result, exclusions


def track_segments(images, anchors, result, propagate):
    source_frames = len(result)
    first, last = anchors[0], anchors[-1]
    if first["frame"] and not first.get("absent"):
        frame = first["frame"]
        result[:frame] = propagate(images[:frame + 1].flip((0,)), result[frame:frame + 1].float())[1:].flip((0,))
    for left, right in zip(anchors, anchors[1:]):
        throw_exception_if_processing_interrupted()
        lo, hi = left["frame"], right["frame"]
        if left.get("absent") or hi == lo + 1:
            continue
        forward = propagate(images[lo:hi + 1], result[lo:lo + 1].float())
        if right.get("absent"):
            result[lo + 1:hi] = forward[1:-1]
            continue
        backward = propagate(images[lo:hi + 1].flip((0,)), result[hi:hi + 1].float()).flip((0,))
        for f in range(lo + 1, hi):
            result[f] = torch.from_numpy(between_tracks(
                forward[f - lo].numpy(), backward[f - lo].numpy(), (f - lo) / (hi - lo)))
    if last["frame"] + 1 < source_frames and not last.get("absent"):
        frame = last["frame"]
        result[frame + 1:] = propagate(images[frame:source_frames], result[frame:frame + 1].float())[1:]
    # Stabilize in source coordinates, keeping authored correction frames exact.
    marked = {key["frame"] for key in anchors}
    previous, previous_image = None, None
    next_image = cv2.cvtColor((images[0].cpu().numpy()[..., :3] * 255).astype("uint8"), cv2.COLOR_RGB2GRAY)
    for f in range(source_frames):
        throw_exception_if_processing_interrupted()
        current = result[f].numpy().copy()
        image = next_image
        following = result[f + 1].numpy() if f + 1 < source_frames else None
        next_image = (cv2.cvtColor((images[f + 1].cpu().numpy()[..., :3] * 255).astype("uint8"), cv2.COLOR_RGB2GRAY)
                      if following is not None else None)
        if f not in marked:
            result[f] = torch.from_numpy(stable_frame(previous, current, following, previous_image, image, next_image))
        previous, previous_image = current, image
    return result


def corrected_seed(model, conditioning, image, positive, negative, prior, threshold=0.35):
    """Prefer a whole detected person, then refine errors with include/exclude prompts."""
    h, w = image.shape[1:3]
    points = positive + negative
    xs = [min(w - 1, int(x * w)) for x, y in points]
    ys = [min(h - 1, int(y * h)) for x, y in points]
    if prior is None:
        masks = SAM3_Detect.execute(
            model=model,
            image=image,
            conditioning=conditioning,
            threshold=threshold,
            refine_iterations=2,
            individual_masks=True,
        )[0].cpu()
        if len(masks):
            hits = masks[:, ys, xs] > 0.5
            scores = hits[:, : len(positive)].sum(1) - hits[:, len(positive) :].sum(1)
            best = int(scores.argmax())
            if hits[best, : len(positive)].any():
                prior = masks[best] > 0.5
    if prior is not None:
        hits = prior[ys, xs]
        if hits[: len(positive)].all() and not hits[len(positive) :].any():
            return prior[None].float()
    mm.load_model_gpu(model)
    device, dtype = mm.get_torch_device(), model.model.get_dtype()
    pixels = comfy.utils.common_upscale(image[..., :3].movedim(-1, 1), 1008, 1008, "bilinear", "disabled").to(
        device=device, dtype=dtype
    )
    prompts = {
        "point_coords": torch.tensor([[[x * 1008, y * 1008] for x, y in points]], device=device, dtype=dtype),
        "point_labels": torch.tensor(
            [[1] * len(positive) + [0] * len(negative)], device=device, dtype=torch.int32
        ),
    }
    logits = None
    if prior is not None:
        logits = F.interpolate(
            prior[None, None].to(device=device, dtype=dtype) * 12 - 6,
            size=(1008, 1008),
            mode="bilinear",
            align_corners=False,
        )
    for _ in range(2):
        logits = model.model.diffusion_model.forward_segment(pixels, point_inputs=prompts, mask_inputs=logits)
    return (F.interpolate(logits, size=(h, w), mode="bilinear", align_corners=False)[0] > 0).float().cpu()


def excluded_seed(model, conditioning, image, positive, negative, threshold):
    """Track detected bystanders selected by exclusion clicks through the edit margin."""
    masks = SAM3_Detect.execute(model=model, image=image, conditioning=conditioning,
                               threshold=threshold, refine_iterations=2, individual_masks=True)[0].cpu() > .5
    h, w = image.shape[1:3]
    blocked = torch.zeros((h, w), dtype=torch.bool)
    for mask in masks:
        keep = any(mask[min(h - 1, int(y * h)), min(w - 1, int(x * w))] for x, y in negative)
        chosen = any(mask[min(h - 1, int(y * h)), min(w - 1, int(x * w))] for x, y in positive)
        if keep and not chosen:
            blocked |= mask
    return blocked


class WriteMasks:
    CATEGORY = "Xync swap/repair"
    FUNCTION = "save"
    RETURN_TYPES = ()
    OUTPUT_NODE = True

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "source_frames": ("INT",),
                "token": ("STRING",),
                "layers": ("STRING",),
                "mask0": ("MASK",),
            },
            "optional": {**{f"mask{i}": ("MASK",) for i in range(1, 4)},
                         **{f"exclusion{i}": ("MASK",) for i in range(4)}},
        }

    def save(self, images, source_frames, token, layers, **inputs):
        layers = json.loads(layers)
        folder = directory(token)
        folder.mkdir(parents=True, exist_ok=True)
        ready = folder / "ready"
        if (
            ready.is_file()
            and ready.read_text() == str(source_frames)
            and (folder / "overlay.mp4").is_file()
            and all((folder / f"{kind}{i}.mkv").is_file()
                    for i in range(len(layers)) for kind in ("mask", "edit", "blend", "exclusion"))
        ):
            return {"ui": {"text": ["Tracked masks ready."]}}
        ready.unlink(missing_ok=True)
        height, width = images.shape[1:3]
        masks = [inputs[f"mask{i}"] for i in range(len(layers))]
        colors = [np.array(list(bytes.fromhex(t["color"][1:])), dtype=np.float32) for t in layers]
        with ExitStack() as stack:
            overlay = stack.enter_context(encoder(folder / "overlay.mp4", width, height))
            writers = [
                stack.enter_context(encoder(folder / f"mask{i}.mkv", width, height, True))
                for i in range(len(layers))
            ]
            edit_writers = [stack.enter_context(encoder(folder / f"edit{i}.mkv", width, height, True))
                            for i in range(len(layers))]
            blend_writers = [stack.enter_context(encoder(folder / f"blend{i}.mkv", width, height, True))
                             for i in range(len(layers))]
            exclusion_writers = [stack.enter_context(encoder(folder / f"exclusion{i}.mkv", width, height, True))
                                for i in range(len(layers))]
            for frame in range(source_frames):
                throw_exception_if_processing_interrupted()
                rgb = images[frame].cpu().numpy() * 255
                raw = [(mask[frame].cpu().numpy() > 0.5) for mask in masks]
                excluded = [(inputs[f"exclusion{i}"][frame].cpu().numpy() > .5)
                            if f"exclusion{i}" in inputs else np.zeros((height, width), dtype=bool)
                            for i in range(len(layers))]
                excluded = [mask & ~raw[i] for i, mask in enumerate(excluded)]
                for i, (area, edit, alpha) in enumerate(layer_regions(raw, layers, excluded)):
                    tint = alpha[..., None].astype(np.float32) / 255 * .48
                    rgb = rgb * (1 - tint) + colors[i] * tint
                    writers[i](area.astype("uint8") * 255)
                    edit_writers[i](edit.astype("uint8") * 255)
                    blend_writers[i](alpha)
                    exclusion_writers[i](excluded[i].astype("uint8") * 255)
                overlay(rgb.clip(0, 255).astype("uint8"))
        (folder / "ready").write_text(str(source_frames), encoding="ascii")
        return {"ui": {"text": ["Tracked masks ready."]}}


class LoadRepairMask:
    CATEGORY = "Xync swap/repair"
    FUNCTION = "load"
    RETURN_TYPES = ("MASK",)

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "token": ("STRING",),
                "layer": ("INT", {"min": 0, "max": 3}),
                "images": ("IMAGE",),
                "source_frames": ("INT",),
            },
            "optional": {"kind": (["mask", "edit"], {"default": "mask"})},
        }

    def load(self, token, layer, images, source_frames, kind="mask"):
        result = torch.empty(images.shape[:3], dtype=torch.float32)
        count = 0
        path = directory(token) / f"{kind}{layer}.mkv"
        if not path.is_file() and kind == "edit":
            path = directory(token) / f"mask{layer}.mkv"
        with av.open(str(path)) as container:
            for index, frame in enumerate(container.decode(video=0)):
                if index >= source_frames:
                    raise ValueError("Repair mask is longer than the excerpt.")
                result[index] = torch.from_numpy(frame.to_ndarray(format="gray").copy()).float() / 255
                count += 1
        if not count or count != source_frames:
            raise ValueError("Repair mask and source range have different lengths.")
        if count < len(result):
            result[count:] = result[count - 1].clone()
        return (result,)


MAPPINGS = {
    "XyncRepairTrack": RepairTrack,
    "XyncRepairWriteMasks": WriteMasks,
    "XyncRepairLoadMask": LoadRepairMask,
}
