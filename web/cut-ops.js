"use strict";
const CutOps = (() => {
  const length = (clips) => clips.reduce((n, c) => n + c.frames, 0);
  function slice(clips, lo, hi) {
    let at = 0;
    const out = [];
    for (const clip of clips) {
      const first = Math.max(lo, at),
        last = Math.min(hi, at + clip.frames);
      if (first < last) out.push({ ...clip, in: clip.in + first - at, frames: last - first });
      at += clip.frames;
    }
    return out;
  }
  function ripple(layers, lo, hi, inserted) {
    return layers.flatMap((c) => {
      const end = c.at + c.frames,
        delta = inserted - (hi - lo);
      if (end <= lo) return [c];
      if (c.at >= hi) return [{ ...c, at: c.at + delta }];
      const out = [];
      if (c.at < lo) out.push({ ...c, frames: lo - c.at });
      if (end > hi) out.push({ ...c, at: lo + inserted, in: c.in + hi - c.at, frames: end - hi });
      return out;
    });
  }
  function replace(spec, lo, hi, clips) {
    const total = length(spec.main);
    if (lo < 0 || lo > hi || hi > total) throw Error("Choose a range inside the sequence.");
    const main = [...slice(spec.main, 0, lo), ...clips, ...slice(spec.main, hi, total)];
    if (!main.length) throw Error("Keep at least one frame on the main track.");
    const delta = length(clips) - (hi - lo);
    // Keep overlays over the common portion. Ripple only the added or removed tail.
    const overlays =
      delta === 0
        ? spec.overlays
        : delta > 0
          ? ripple(spec.overlays, hi, hi, delta)
          : ripple(spec.overlays, hi + delta, hi, 0);
    return { main, overlays };
  }
  return { length, slice, replace };
})();
