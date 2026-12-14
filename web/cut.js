"use strict";
const $ = (id) => document.getElementById(id);
const base = new URLSearchParams(location.search).get("base");
const prefix = "/sequences/" + encodeURIComponent(base);
const fps = 24,
  seconds = (f) => String(Number((f / fps).toFixed(5)));
const readFrames = (id) => {
  const value = $(id).valueAsNumber;
  if (!Number.isFinite(value)) throw Error("Enter a time in seconds.");
  return Math.round(value * fps);
};
let state,
  pos = 0,
  lo = 0,
  hi = 0,
  selection = null,
  locked = false,
  playing = false;
let tickId, playOrigin, frameOrigin;
const stack = [],
  future = [],
  mediaNodes = new Map(),
  pendingSeeks = new WeakMap();
const total = () => CutOps.length(state.spec.main);
const info = (msg, error = false) => {
  $("message").textContent = msg;
  $("message").classList.toggle("error", error);
};
const clamp = (n, l, h) => Math.min(h, Math.max(l, n));
const label = (key) => state.assets[key].label;
async function api(action, data) {
  const response = await fetch(
    prefix + action,
    data === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ version: state.version, revision: state.revision, ...data }),
        },
  );
  if (!response.ok) throw Error((await response.text()).slice(0, 320));
  return response.json();
}
function stop() {
  playing = false;
  cancelAnimationFrame(tickId);
  $("play").textContent = "Play";
  for (const node of mediaNodes.values()) if (node.tagName === "VIDEO") node.pause();
}
function timeline() {
  let at = 0;
  return state.spec.main
    .map((c, i) => {
      const entry = { ...c, at, i, track: 0 };
      at += c.frames;
      return entry;
    })
    .concat(state.spec.overlays.map((c, i) => ({ ...c, i })));
}
function clipInfo() {
  if (!selection) return null;
  return timeline().find((c) => c.track === selection.track && c.i === selection.i);
}
function actionStates() {
  if (!state) return;
  for (const b of document.querySelectorAll("main button, main input, main select, #build"))
    b.disabled = locked;
  $("undo").disabled = locked || !stack.length;
  $("redo").disabled = locked || !future.length;
  const c = clipInfo();
  $("apply").disabled = $("delete").disabled = locked || !c;
  $("earlier").disabled = locked || !c || !!c.track || c.i === 0;
  $("later").disabled = locked || !c || !!c.track || c.i === state.spec.main.length - 1;
  $("review").hidden = $("download").hidden = !state.output;
  $("build").disabled = locked;
}
function seekNode(node, time) {
  pendingSeeks.set(node, time);
  if (node.readyState >= 1 && Math.abs(node.currentTime - time) > 0.002) node.currentTime = time;
}
function monitor(force = false) {
  const active = timeline().filter((c) => c.at <= pos && pos < c.at + c.frames);
  const tracks = new Set(active.map((c) => c.track));
  for (const [t, n] of mediaNodes)
    if (!tracks.has(t)) {
      if (n.pause) n.pause();
      n.remove();
      mediaNodes.delete(t);
    }
  for (const c of active) {
    const asset = state.assets[c.asset];
    let node = mediaNodes.get(c.track),
      fresh = false;
    const instance = c.asset + "|" + c.at + "|" + c.in;
    if (!node || node.dataset.instance !== instance) {
      if (node) {
        if (node.pause) node.pause();
        node.remove();
      }
      node = document.createElement(asset.still ? "img" : "video");
      mediaNodes.set(c.track, node);
      node.dataset.instance = instance;
      if (!asset.still) {
        node.muted = !!c.track;
        node.playsInline = true;
        node.preload = "auto";
        node.addEventListener("loadedmetadata", () => {
          const t = pendingSeeks.get(node);
          if (t !== undefined) node.currentTime = t;
        });
      }
      node.src = asset.url;
      $("composition").append(node);
      fresh = true;
    }
    const size = c.size || 100,
      horizontal = c.x || 0,
      vertical = c.y || 0;
    // The overlay's fitted picture is positioned in the same free space as FFmpeg's overlay filter.
    const picture = $("composition"),
      w = picture.clientWidth,
      h = picture.clientHeight;
    const ar =
      (node.videoWidth || node.naturalWidth || w) / (node.videoHeight || node.naturalHeight || h || 1);
    const boxW = c.track ? (Math.min(w, h * ar) * size) / 100 : w,
      boxH = c.track ? boxW / ar : h;
    Object.assign(node.style, {
      zIndex: String(c.track),
      width: boxW + "px",
      height: boxH + "px",
      left: ((w - boxW) * horizontal) / 100 + "px",
      top: ((h - boxH) * vertical) / 100 + "px",
      opacity: String((c.opacity || 100) / 100),
    });
    if (fresh) {
      node.addEventListener(asset.still ? "load" : "loadedmetadata", () => monitor(), { once: true });
    }
    if (!asset.still) {
      const t = (c.in + pos - c.at) / fps;
      if (
        force ||
        fresh ||
        (!playing && Math.abs(node.currentTime - t) > 0.035) ||
        Math.abs(node.currentTime - t) > 0.15
      )
        seekNode(node, t);
      if (playing && node.paused && !node.ended) node.play().catch(() => {});
    }
  }
}
function resize() {
  if (!state) return;
  const outer = $("stage"),
    ar = state.width / state.height,
    w = Math.min(outer.clientWidth, outer.clientHeight * ar);
  Object.assign($("composition").style, { width: w + "px", height: w / ar + "px" });
  monitor();
}
function showPos(force = false) {
  $("seek").value = pos;
  $("clock").textContent = seconds(pos) + " / " + seconds(total()) + " s · frame " + (pos + 1);
  $("layer-at").value = seconds(pos);
  for (const pin of document.querySelectorAll(".lane i")) pin.style.left = (100 * pos) / total() + "%";
  monitor(force);
}
function seek(f) {
  stop();
  pos = clamp(f, 0, total() - 1);
  showPos(true);
}
function tick(now) {
  if (!playing) return;
  const master = mediaNodes.get(0);
  if (master?.tagName === "VIDEO" && (master.readyState < 2 || master.seeking)) {
    playOrigin = now;
    frameOrigin = pos;
  }
  const f = frameOrigin + Math.floor(((now - playOrigin) * fps) / 1000);
  if (f >= total()) {
    seek(total() - 1);
    return;
  }
  if (f !== pos) {
    pos = f;
    showPos();
  }
  tickId = requestAnimationFrame(tick);
}
$("play").onclick = () => {
  if (playing) {
    stop();
    return;
  }
  if (pos === total() - 1) seek(0);
  playing = true;
  frameOrigin = pos;
  playOrigin = performance.now();
  $("play").textContent = "Pause";
  monitor();
  tickId = requestAnimationFrame(tick);
};
$("seek").oninput = () => seek(+$("seek").value);
$("prev").onclick = () => seek(pos - 1);
$("next").onclick = () => seek(pos + 1);
function sourceFields(key, clip = null) {
  const a = state.assets[key];
  $("asset").value = key;
  $("src-in").value = seconds(clip?.in || 0);
  $("src-out").value = seconds(clip ? clip.in + clip.frames : a.still ? 120 : a.frames);
  const elt = document.createElement(a.still ? "img" : "video");
  if (!a.still) {
    elt.controls = true;
    elt.preload = "metadata";
    elt.playsInline = true;
  }
  elt.src = a.url;
  $("bin-preview").replaceChildren(elt);
}
function select(c) {
  selection = { i: c.i, track: c.track };
  seek(c.at);
  sourceFields(c.asset, c);
  if (c.track) {
    $("overlay-settings").open = true;
    $("layer").value = c.track;
    for (const k of ["size", "opacity", "x", "y"]) $(k).value = c[k];
  }
  draw();
}
function draw() {
  const n = total();
  pos = clamp(pos, 0, n - 1);
  lo = clamp(lo, 0, n - 1);
  hi = clamp(hi, lo + 1, n);
  $("range-in").value = seconds(lo);
  $("range-out").value = seconds(hi);
  $("seek").max = n - 1;
  const rows = [];
  const clips = timeline(),
    selected = clipInfo();
  for (let track = 4; track >= 0; track--) {
    if(track===4 && !clips.some(c=>c.track===4)) continue;
    const row = document.createElement("div"),
      title = document.createElement("strong"),
      lane = document.createElement("div");
    row.className = "track";
    lane.className = "lane";
    title.textContent = track===4 ? "V5 Mask edits" : track ? "V" + (track + 1) + " Overlay" : "V1 Main";
    lane.onclick = (e) => {
      const r = lane.getBoundingClientRect();
      seek(Math.floor(((e.clientX - r.left) / r.width) * n));
    };
    for (const c of clips.filter((c) => c.track === track)) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label(c.asset);
      const thumb = document.createElement("img");
      thumb.alt = "";
      thumb.loading = "lazy";
      thumb.decoding = "async";
      thumb.src =
        prefix +
        "/thumb/" +
        encodeURIComponent(c.asset) +
        "/" +
        c.in +
        (c.asset === "edited" ? "?v=" + state.revision : "");
      b.prepend(thumb);
      b.title = b.textContent + " · " + seconds(c.at) + "–" + seconds(c.at + c.frames) + " s";
      b.className =
        c.asset === "original" ? "original" : /^[a-f0-9]{32}\./.test(c.asset) ? "added" : "generated";
      b.style.left = (100 * c.at) / n + "%";
      b.style.width = (100 * c.frames) / n + "%";
      b.setAttribute("aria-pressed", selected?.i === c.i && selected?.track === track);
      b.onclick = (e) => {
        e.stopPropagation();
        select(c);
      };
      lane.append(b);
    }
    const band = document.createElement("span");
    band.className = "mark-band";
    band.style.left = (100 * lo) / n + "%";
    band.style.width = (100 * (hi - lo)) / n + "%";
    lane.append(band, document.createElement("i"));
    row.append(title, lane);
    rows.push(row);
  }
  $("tracks").replaceChildren(...rows);
  const zoom = Number($("zoom").value);
  $("track-content").style.width = 100 * zoom + "%";
  $("time-ruler").replaceChildren(
    ...Array.from({ length: 5 * zoom + 1 }, (_, i) => {
      const mark = document.createElement("span");
      const f = Math.round((n * i) / (5 * zoom));
      mark.textContent = seconds(f) + "s";
      mark.onclick = () => seek(Math.min(n - 1, f));
      return mark;
    }),
  );
  $("selected").textContent = selected
    ? "V" + (selected.track + 1) + " · " + label(selected.asset) + " · " + seconds(selected.frames) + " s"
    : "Select a clip on the timeline.";
  if (state.output) $("download").href = state.output + "?download=1";
  else $("download").removeAttribute("href");
  showPos();
  actionStates();
}
function rangeChange() {
  try {
    const a = readFrames("range-in"),
      b = readFrames("range-out");
    if (a < 0 || b <= a || b > total()) throw Error("Choose an Out after In, within the full sequence.");
    lo = a;
    hi = b;
    draw();
  } catch (e) {
    info(e.message, true);
    draw();
  }
}
$("zoom").onchange = () => {
  draw();
  const scroll = $("track-scroll");
  scroll.scrollLeft = clamp(
    (scroll.scrollWidth * pos) / total() - scroll.clientWidth / 2,
    0,
    scroll.scrollWidth,
  );
};
$("range-in").onchange = $("range-out").onchange = rangeChange;
$("in-here").onclick = () => {
  lo = pos;
  hi = Math.max(hi, lo + 1);
  draw();
};
$("out-here").onclick = () => {
  hi = pos + 1;
  lo = Math.min(lo, hi - 1);
  draw();
};
$("asset").onchange = () => sourceFields($("asset").value);
function chosen() {
  const key = $("asset").value,
    a = readFrames("src-in"),
    b = readFrames("src-out");
  if (a < 0 || b <= a || b > state.assets[key].frames) throw Error("Choose a valid source In and Out.");
  return { asset: key, in: a, frames: b - a };
}
function overlay() {
  const c = { ...chosen(), track: +$("layer").value, at: readFrames("layer-at") };
  for (const k of ["x", "y", "size", "opacity"]) c[k] = $(k).valueAsNumber;
  return c;
}
async function lockedAction(fn) {
  if (locked) return;
  stop();
  locked = true;
  actionStates();
  try {
    await fn();
  } catch (e) {
    info(e.message, true);
  } finally {
    locked = false;
    actionStates();
  }
}
async function save(spec, history = "new") {
  const old = state.spec,
    result = await api("/save", spec);
  if (history === "new") {
    stack.push(old);
    if (stack.length > 60) stack.shift();
    future.length = 0;
  }
  if (history === "undo") {
    future.push(old);
    stack.pop();
  }
  if (history === "redo") {
    stack.push(old);
    future.pop();
  }
  state = result;
  selection = null;
  draw();
  info("Cut saved · " + seconds(total()) + " seconds.");
}
const edit = (id, fn) => {
  $(id).onclick = () => lockedAction(async () => save(fn(structuredClone(state.spec))));
};
edit("insert", (s) => CutOps.replace(s, pos, pos, [chosen()]));
edit("append", (s) => CutOps.replace(s, total(), total(), [chosen()]));
edit("replace", (s) => CutOps.replace(s, lo, hi, [chosen()]));
edit("cut-range", (s) => CutOps.replace(s, lo, hi, []));
edit("split", (s) => {
  if (pos === 0 || timeline().some((c) => !c.track && c.at === pos))
    throw Error("Place the playhead inside a main clip.");
  s.main = [...CutOps.slice(s.main, 0, pos), ...CutOps.slice(s.main, pos, total())];
  return s;
});
edit("add-layer", (s) => {
  s.overlays.push(overlay());
  return s;
});
edit("apply", (s) => {
  const c = clipInfo();
  if (c.track) {
    s.overlays[c.i] = overlay();
    return s;
  }
  return CutOps.replace(s, c.at, c.at + c.frames, [chosen()]);
});
edit("delete", (s) => {
  const c = clipInfo();
  if (c.track) {
    s.overlays.splice(c.i, 1);
    return s;
  }
  return CutOps.replace(s, c.at, c.at + c.frames, []);
});
for (const [id, d] of [
  ["earlier", -1],
  ["later", 1],
])
  edit(id, (s) => {
    const i = clipInfo().i;
    [s.main[i], s.main[i + d]] = [s.main[i + d], s.main[i]];
    return s;
  });
$("undo").onclick = () => lockedAction(() => save(stack.at(-1), "undo"));
$("mask-range").onclick = () => lockedAction(async () => {
  info("Preparing the marked sequence range for mask editing…");
  const child = await api("/mask-range",{start:lo,end:hi});
  location.assign(child.url);
});
$("redo").onclick = () => lockedAction(() => save(future.at(-1), "redo"));
function bin() {
  const previous = $("asset").value;
  $("asset").replaceChildren(...Object.entries(state.assets).map(([k, a]) => new Option(a.label, k)));
  sourceFields(state.assets[previous] ? previous : "edited");
}
$("upload").onchange = () =>
  lockedAction(async () => {
    const file = $("upload").files[0];
    if (!file) return;
    try {
      info("Adding " + file.name + "…");
      const kind = /\.(png|jpe?g|webp)$/i.test(file.name) ? "image" : "video";
      const r = await fetch("/upload/" + kind + "?filename=" + encodeURIComponent(file.name), {
        method: "POST",
        body: file,
      });
      if (!r.ok) throw Error(await r.text());
      const asset = await r.json();
      state = await api("/upload", { asset: asset.name });
      bin();
      sourceFields(asset.name);
      draw();
      info("Added " + file.name + " to project media.");
    } finally {
      $("upload").value = "";
    }
  });
$("build").onclick = () =>
  lockedAction(async () => {
    info("Building the full sequence with its main-track audio…");
    state = await api("/render", {});
    draw();
    info("Full sequence saved to History and the output folder.");
    $("output-video").src = state.output;
    $("output-modal").showModal();
  });
$("review").onclick = () => {
  stop();
  $("output-video").src = state.output;
  $("output-modal").showModal();
};
$("close").onclick = () => $("output-modal").close();
$("output-modal").onclose = () => $("output-video").pause();
window.addEventListener("resize", resize);
async function open() {
  state = await api("");
  $("cut").hidden = false;
  $("title").textContent = state.title;
  $("back").href = "/repair?base=" + encodeURIComponent(base);
  $("back").textContent = "‹ Swap & masks";
  hi = total();
  bin();
  const clip = "take-" + new URLSearchParams(location.search).get("clip");
  if (state.assets[clip]) sourceFields(clip);
  resize();
  draw();
  const placed = new URLSearchParams(location.search).get("placed");
  const layer = placed && timeline().find(c => c.track === 4 && c.asset === "take-" + placed);
  if (layer) {
    lo = layer.at;
    hi = lo + layer.frames;
    select(layer);
    info("Generated clip placed at " + seconds(lo) + "–" + seconds(hi) + " s on V5 Mask edits.");
    return;
  }
  info(state.assets[clip] ? "Generated clip selected. Move the playhead and insert it, append it, or replace the marked range."
    : "Select media to insert or append. Mark In and Out to mask or replace part of the sequence.");
}
open().catch((e) => info(e.message, true));
