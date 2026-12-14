"""Use a clicked performer as the starting mask for both directions of a clip."""
import torch
from scipy.ndimage import distance_transform_edt
from comfy_extras.nodes_sam3 import SAM3_TrackToMask, SAM3_VideoTrack
from comfy.model_management import throw_exception_if_processing_interrupted


class PointTrack:
    CATEGORY = "Xync swap"
    FUNCTION = "track"
    RETURN_TYPES = ("MASK",)

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {
            "images": ("IMAGE",), "source_frames": ("INT",), "model": ("MODEL",),
            "candidates": ("MASK",), "anchor_frame": ("INT", {"min": 0}),
            "point_x": ("FLOAT", {"min": 0., "max": 1.}), "point_y": ("FLOAT", {"min": 0., "max": 1.}),
        }}

    def track(self, images, source_frames, model, candidates, anchor_frame, point_x, point_y):
        if not 0 <= anchor_frame < source_frames <= len(images):
            raise ValueError("The chosen frame is outside the prepared clip.")
        height, width = candidates.shape[-2:]
        x, y = min(width-1, int(point_x * width)), min(height-1, int(point_y * height))
        hits = torch.where(candidates[:, y, x] > .5)[0]
        if not len(hits):
            raise ValueError("The point is outside the detected subject masks.")
        # Inside overlapping silhouettes, prefer the more specific (smaller) instance.
        index = hits[candidates[hits].sum(dim=(-1, -2)).argmin()]
        initial = candidates[index].unsqueeze(0)
        height, width = images.shape[1:3]
        masks = torch.zeros(source_frames, height, width)

        def propagate(frames):
            throw_exception_if_processing_interrupted()
            track = SAM3_VideoTrack.execute(images=frames, model=model, initial_mask=initial, max_objects=1)[0]
            return SAM3_TrackToMask.execute(track_data=track, object_indices="0")[0].cpu()

        if anchor_frame:
            backwards = propagate(images[:anchor_frame+1].flip((0,)))
            masks[:anchor_frame] = backwards[1:].flip((0,))
            del backwards
        if anchor_frame + 1 < source_frames:
            masks[anchor_frame:] = propagate(images[anchor_frame:source_frames])
        masks[anchor_frame] = initial[0].cpu()
        return (masks,)


class ExpandPointMask:
    """Keep empty frames empty when the tracked person leaves the shot."""
    CATEGORY = "Xync swap"
    FUNCTION = "expand"
    RETURN_TYPES = ("MASK", "IMAGE")

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"images": ("IMAGE",), "masks": ("MASK",), "source_frames": ("INT",),
                             "expansion_px": ("INT", {"min": 0, "max": 256, "default": 64})}}

    def expand(self, images, masks, source_frames, expansion_px):
        expanded = torch.empty((len(images), *images.shape[1:3]), dtype=torch.float32)
        for i in range(source_frames):
            throw_exception_if_processing_interrupted()
            mask = (masks[i] > .5).cpu().numpy()
            if expansion_px and mask.any():
                mask = distance_transform_edt(~mask) <= expansion_px
            expanded[i] = torch.from_numpy(mask)
        expanded[source_frames:] = expanded[source_frames-1:source_frames].expand_as(expanded[source_frames:])
        rgb = images.cpu()
        overlay = torch.where(expanded[..., None] > 0, rgb * .65 + rgb.new_tensor([.1, .9, .4]) * .35, rgb)
        return expanded, overlay


from .repair import MAPPINGS

NODE_CLASS_MAPPINGS = {"XyncSwapPointTrack": PointTrack, "XyncSwapExpandPointMask": ExpandPointMask, **MAPPINGS}
