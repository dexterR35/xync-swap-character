"""Motion-aligned mask continuity and separate H3 editing/blending regions."""

import cv2
import numpy as np
from scipy.ndimage import distance_transform_edt


def signed_distance(mask):
    if not mask.any():
        return np.full(mask.shape, -16, dtype=np.float32)
    return np.clip(distance_transform_edt(mask) - distance_transform_edt(~mask), -16, 16).astype(np.float32)


def between_tracks(forward, backward, weight):
    """Keep either surviving track and interpolate contours where both survive."""
    if not forward.any():
        return backward
    if not backward.any():
        return forward
    return (1 - weight) * signed_distance(forward) + weight * signed_distance(backward) > 0


def align_mask(mask, neighbor, current):
    """Map a neighboring mask into this frame using backward optical flow."""
    height, width = mask.shape
    scale = min(1, 512 / max(height, width))
    size = (max(8, round(width * scale)), max(8, round(height * scale)))
    first = cv2.resize(current, size)
    second = cv2.resize(neighbor, size)
    flow = cv2.calcOpticalFlowFarneback(first, second, None, .5, 3, 21, 3, 5, 1.2, 0)
    flow = cv2.resize(flow, (width, height))
    flow[..., 0] *= width / size[0]
    flow[..., 1] *= height / size[1]
    y, x = np.indices(mask.shape, dtype=np.float32)
    return cv2.remap(mask.astype(np.float32), x + flow[..., 0], y + flow[..., 1],
                     cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT) > .5


def stable_frame(previous, current, following, previous_image, image, following_image):
    if not current.any():
        # A single missing frame can be recovered when both adjacent tracks agree.
        if previous is None or following is None or not previous.any() or not following.any():
            return current
        left = align_mask(previous, previous_image, image)
        right = align_mask(following, following_image, image)
        return left & right
    field = .6 * signed_distance(current)
    weight = .6
    for mask, neighbor in ((previous, previous_image), (following, following_image)):
        if mask is not None and mask.any():
            field += .2 * signed_distance(align_mask(mask, neighbor, image))
            weight += .2
    return field / weight > 0


def layer_regions(raw, layers, exclusions=None):
    """Keep authored masks, H3 noise masks and output alpha as separate mattes."""
    distances = [distance_transform_edt(~mask) if mask.any() else np.full(mask.shape, np.inf)
                 for mask in raw]
    protected = np.zeros(raw[0].shape, dtype=bool)
    for i, layer in enumerate(layers):
        if layer["role"] == "protect":
            protected |= distances[i] <= layer["grow"]
    occupied = protected.copy()
    regions = [None] * len(layers)
    order = sorted(range(len(layers)), key=lambda i: layers[i]["role"] != "protect")
    for i in order:
        layer = layers[i]
        other = np.zeros_like(protected)
        for j, mask in enumerate(raw):
            if j != i:
                other |= mask
        if exclusions is not None:
            other |= exclusions[i]
        authored = raw[i] | ((distances[i] <= layer["grow"]) & ~other)
        if layer["role"] != "protect":
            authored &= ~occupied
        occupied |= authored
        blocked = protected.copy() if layer["role"] != "protect" else np.zeros_like(protected)
        blocked |= other & ~authored
        if exclusions is not None:
            blocked |= exclusions[i]
            authored &= ~exclusions[i]
        growth = layer.get("edit_growth", layer["grow"])
        edit = (distances[i] <= growth) & ~blocked
        # H3 pools the mask onto its latent grid. Retain the decoded transition
        # beyond that grid before fading into the existing timeline.
        feather = layer.get("feather", 0)
        if feather:
            alpha = np.clip((growth + 16 + feather - distances[i]) / feather, 0, 1)
            if blocked.any():
                alpha = np.minimum(alpha, np.clip(distance_transform_edt(~blocked) / feather, 0, 1))
            alpha[blocked] = 0
        else:
            alpha = authored.astype(np.float32)
        regions[i] = (authored, edit, np.rint(alpha * 255).astype(np.uint8))
    return regions
