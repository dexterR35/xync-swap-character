"use strict";

const $ = (id) => document.getElementById(id);
const form = $("settings");
const store = window.UI.store;
const {el, button, icon, modal, confirm} = window.UI;
const sourcePlayer = $("source-player");
const resultPlayer = $("result-player");
const renderSource = $("render-source");
const viewport = $("viewport");
const stage = $("video-stage");
const modeButtons = [...document.querySelectorAll("[data-view]")].filter((node) => node.tagName === "BUTTON");
const numeric = ["index", "clip_start", "threshold", "expansion_px", "window_frames", "history_frames"];
const maskFields = ["resolution", "clip_start", "clip_end", "subject", "selection", "index", "threshold", "expansion_px", "anchor_frame", "point_x", "point_y"];
const terminal = ["complete", "failed", "cancelled"];
const originalPrompt = $("prompt").value;
const uploadCount = {video: 0, image: 0};
const uploading = new Set();

let source, reference, result, masks = [], maskSignature = "";
let targetPoint = null;
let mode = "source", maskSlot = 0, zoom = 1, pan = {x: 0, y: 0}, fitScale = 1;
let engine = {}, chosenQuality = false, busy = false, activeId, selectedJob;
let renderSourceJob;
let previewPausedByUser = false;
let offset = 0, more = true, libraryGeneration = 0, loadingHistory = false;
let observedQueue = "", queueVisible = false;
let selectedDraft, pendingSeek = null;
let loadingEngine = false, loadingQueue = false, pollingJob = false;

async function request(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) {
    const message = (await response.text()).trim();
    const error = new Error(response.status === 413 ? "This file is too large." : message || "The request failed.");
    error.status = response.status;
    throw error;
  }
  return response.json();
}

const post = (path, body) => request(path, {
  method: "POST",
  ...(body && {headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)}),
});

function notify(message = "", error = false) {
  $("status").textContent = message;
  $("status").classList.toggle("error", error);
}

function showError(error) {
  notify(error.message || "The local server could not be reached.", true);
}

function settings() {
  const data = Object.fromEntries(new FormData(form));
  for (const key of numeric) data[key] = Number($(key).value);
  data.clip_end = $("clip_end").value === "" ? null : Number($("clip_end").value);
  if (data.selection === "point" && targetPoint) Object.assign(data, targetPoint);
  if (data.selection !== "index") data.index = 0;
  data.subject = data.subject.trim();
  data.reference_nodes = supportingNodes.map(({name, role}) => ({name, role}));
  if (data.operation === "motion") {
    data.selection = "largest";
    data.subject = "person";
  }
  return data;
}

function applySettings(values) {
  chosenQuality = true;
  $("operation").value = values.operation || "character";
  supportingNodes = (values.reference_nodes || []).map(node => ({...node}));
  updateOperation();
  $("clip_start").value = values.clip_start ?? 0;
  const legacyEnd = values.duration_seconds ? Math.min(source?.duration ?? Infinity, Number($("clip_start").value) + values.duration_seconds) : "";
  $("clip_end").value = values.clip_end ?? legacyEnd;
  targetPoint = values.selection === "point" ? {point_x: values.point_x, point_y: values.point_y, anchor_frame: values.anchor_frame} : null;
  for (const [key, value] of Object.entries(values)) {
    if (key === "clip_end" || key === "clip_start") continue;
    const field = form.elements.namedItem(key);
    // History and the queue can load before /status supplies the full list of sizes.
    if ((key === "window_frames" || key === "history_frames") && !engine[key]
        && !Array.from(field.options).some(option => option.value === String(value))) {
      field.add(new Option(value, value));
    }
    if (field) field.value = value;
  }
  for (const id of ["build-subject", "build-character", "build-keep"]) $(id).value = "";
  updateSettings();
}

function signature() {
  const values = settings();
  return JSON.stringify([source?.name, ...maskFields.map((key) => values[key])]);
}

function draftState() {
  return JSON.stringify([source?.name, reference?.name, settings(), $("versions").value,
    variantImages.map(image => image.name), $("build-subject").value,
    $("build-character").value, $("build-keep").value]);
}

function validateTimeline() {
  const max = Number($("window_frames").value);
  for (const item of $("history_frames").options) item.disabled = Number(item.value) >= max;
  if (Number($("history_frames").value) >= max) {
    $("history_frames").value = [...$("history_frames").options].filter((item) => !item.disabled).at(-1).value;
  }
}

function updateSettings() {
  validateTimeline();
  const values = settings();
  const useIndex = values.selection === "index";
  $("index").hidden = !useIndex;
  $("index-label").hidden = !useIndex;
  $("index").disabled = !useIndex;
  $("pick-point").hidden = values.selection !== "point";
  $("pick-point").textContent = targetPoint
    ? "Change point · " + formatSeconds(values.clip_start + targetPoint.anchor_frame / 24) + " · "
      + Math.round(100 * targetPoint.point_x) + "%, " + Math.round(100 * targetPoint.point_y) + "%"
    : "Choose frame and point";
  document.querySelector('output[for="expansion_px"]').textContent = values.expansion_px + " px";
  document.querySelector('output[for="threshold"]').textContent = values.threshold.toFixed(2);
  if (masks.length && maskSignature !== signature()) setMasks([]);
  updateEstimate(values);
  controls();
}

function canvasSize({width, height}, resolution) {
  const budget = resolution === "480" ? 500000 : 1000000;
  if (width * height <= budget && width % 32 === 0 && height % 32 === 0) return [width, height];
  const idealWidth = Math.sqrt(budget * width / height);
  const idealHeight = Math.sqrt(budget * height / width);
  let score = Infinity, area = 0, best;
  for (let w = 32; w <= Math.min(16384, budget / 32); w += 32) {
    const cap = Math.min(16384, Math.floor(budget / w / 32) * 32);
    for (const round of [Math.floor, Math.ceil]) {
      const h = Math.max(32, Math.min(cap, round(idealHeight / 32) * 32));
      const distance = Math.log(w / idealWidth) ** 2 + Math.log(h / idealHeight) ** 2;
      if (distance < score || (distance === score && w * h > area)) {
        score = distance;
        area = w * h;
        best = [w, h];
      }
    }
  }
  return best;
}

function clipRange(values = settings()) {
  const start = values.clip_start;
  const end = values.clip_end ?? source?.duration ?? 0;
  const full = start === 0 && values.clip_end === null;
  const frames = full ? Math.max(1, Math.round(end * 24)) : Math.floor((end - start) * 24 + 1e-7);
  const valid = source && start >= 0 && start < end && end <= source.duration + 1e-6 && frames >= 1 && frames <= 3592;
  return {start, end, frames, valid};
}

function updateEstimate(values) {
  const {start, end, frames, valid} = clipRange(values);
  $("range-info").textContent = !source ? "Set a range to render only part of the video."
    : valid ? formatSeconds(start) + " – " + formatSeconds(end) + " · " + formatSeconds(frames / 24) + " selected"
    : "Choose a range inside the source, at least one frame and up to 149.6 seconds.";
  if (!source) {
    $("target-size").textContent = "No video selected";
    $("windows").textContent = "24 fps · MP4";
    return;
  }
  if (!valid) {
    $("target-size").textContent = "Check the selected range";
    $("windows").textContent = "";
    return;
  }
  const [width, height] = canvasSize(source, values.resolution);
  const windows = 1 + Math.ceil(Math.max(0, frames - values.window_frames) /
    (values.window_frames - Number(Boolean(values.history_frames))));
  $("target-size").textContent = width + "×" + height + " · " + formatSeconds(frames / 24);
  $("windows").textContent = windows + (windows === 1 ? " window" : " windows");
}

function controls() {
  const valid = clipRange().valid;
  const motion = $("operation").value === "motion";
  const needsUpdate = engine.product && !engine.prompts && ($("operation").value !== "character"
    || Number($("versions").value) > 1 || supportingNodes.length > 0);
  $("restart-studio").hidden = !needsUpdate;
  const base = !busy && uploading.size === 0 && valid && (motion || ($("subject").value.trim()
    && ($("selection").value !== "point" || targetPoint)));
  $("pick-point").disabled = !valid || uploading.has("video");
  $("mark-start").disabled = $("mark-end").disabled = !source || uploading.has("video");
  $("find").disabled = !(base && engine.mask_ready);
  const ready = engine.creation_ready?.[$("operation").value] ?? engine.ready;
  $("run").disabled = needsUpdate || !(base && reference && ready);
  $("add-node").disabled = uploading.has("nodes") || supportingNodes.length >= 8;
  $("multi-start").disabled = needsUpdate || !source || !valid || uploading.size > 0 || openingProject;
}

let openingProject = false;
$("multi-start").onclick = async () => {
  if (openingProject || !source) return;
  openingProject = true;
  controls();
  notify("Preparing your source clip for target selection…");
  try {
    const project = await post("/studio/projects", {...settings(), source:source.name, reference:reference?.name});
    location.assign(project.url);
  } catch (error) {
    showError(error);
  } finally {
    openingProject = false;
    controls();
  }
};
$("source-projects").onchange = (e) => {
  if (e.target.value) location.assign("/repair?base=" + encodeURIComponent(e.target.value));
};
request("/studio/projects").then((items) => {
  const menu = $("source-projects");
  for (const item of items) menu.add(new Option(item.title + " · " + new Date(item.created * 1000).toLocaleString(), item.name));
  $("project-picker").hidden = !items.length;
}).catch(showError);

function setMedia(player, value) {
  if ((player.getAttribute("src") || "") === (value || "")) return;
  if (player === sourcePlayer || player === resultPlayer) pendingSeek = null;
  if (value) player.src = value;
  else player.removeAttribute("src");
  player.load();
}

function inputCard(kind, data, detail) {
  const thumb = $(kind + "-thumb");
  if (data) thumb.src = data.poster;
  else thumb.removeAttribute("src");
  thumb.hidden = !data;
  $(kind + "-name").textContent = data ? data.original_name : (kind === "video" ? "Choose a video" : "Choose a reference");
  $(kind + "-name").title = data?.original_name || "";
  $(kind + "-detail").textContent = detail;
}

function setSource(data) {
  source = data;
  $("clip_end").placeholder = data ? formatSeconds(data.duration) : "End of video";
  sourcePlayer.poster = data?.poster || "";
  setMedia(sourcePlayer, data?.url);
  const detail = data
    ? Math.round(data.width) + "×" + Math.round(data.height) + " · " + formatSeconds(data.duration)
      + (data.fps ? " · " + Number(data.fps.toFixed(2)) + " fps" : "")
    : "MP4, MOV, WebM or MKV";
  inputCard("video", data, detail);
  resetZoom();
  updateSettings();
}

function setReference(data) {
  reference = data;
  inputCard("image", data, data ? data.width + "×" + data.height : "PNG, JPEG or WebP");
  $("reference-hint").textContent = data && Math.min(data.width, data.height) < 768
    ? "For a clearer reference, use at least 768 px on the short side."
    : "Add supporting images in Reference nodes.";
  drawNodes();
  controls();
}

async function upload(kind, file) {
  const attempt = ++uploadCount[kind];
  uploading.add(kind);
  controls();
  notify(kind === "video" ? "Reading source video…" : "Reading character reference…");
  try {
    const data = await request("/upload/" + kind + "?filename=" + encodeURIComponent(file.name), {
      method: "POST", headers: {"Content-Type": "application/octet-stream"}, body: file,
    });
    if (attempt !== uploadCount[kind]) return;
    clearSelection();
    setResult(null);
    if (kind === "video") {
      setMasks([]);
      $("clip_start").value = 0;
      $("clip_end").value = "";
      targetPoint = null;
      setSource(data);
    } else {
      setReference(data);
    }
    setMode("source");
    notify();
  } catch (error) {
    if (attempt === uploadCount[kind]) showError(error);
  } finally {
    if (attempt === uploadCount[kind]) uploading.delete(kind);
    controls();
  }
}

for (const kind of ["video", "image"]) {
  const file = $(kind + "-file");
  file.addEventListener("change", () => {
    if (file.files.length) upload(kind, file.files[0]);
    file.value = "";
  });
}

function uploadDrop(target, getKind) {
  target.addEventListener("dragover", (event) => {
    if (!event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    target.classList.add("dragging");
  });
  target.addEventListener("dragleave", (event) => {
    if (!target.contains(event.relatedTarget)) target.classList.remove("dragging");
  });
  target.addEventListener("drop", (event) => {
    event.preventDefault();
    target.classList.remove("dragging");
    for (const file of [...event.dataTransfer.files].slice(0, 2)) upload(getKind(file), file);
  });
}

for (const target of document.querySelectorAll("[data-upload]")) uploadDrop(target, () => target.dataset.upload);
uploadDrop($("dropzone"), (file) => /\.(png|jpe?g|webp)$/i.test(file.name) ? "image" : "video");
for (const kind of ["dragover", "drop"]) {
  window.addEventListener(kind, (event) => {
    if (event.dataTransfer.types.includes("Files")) event.preventDefault();
  });
}

function videoUrl(record) {
  return "/library/" + encodeURIComponent(record.name);
}

function setResult(record) {
  result = record;
  resultPlayer.poster = record ? videoUrl(record) + "/poster" : "";
  setMedia(resultPlayer, record && videoUrl(record));
  $("download").hidden = !record;
  $("open-repair").hidden = !record;
  if (record) $("open-repair").href = "/repair?base=" + encodeURIComponent(record.name);
  if (record) $("download").href = videoUrl(record) + "?download=1";
  for (const tile of $("history-list").querySelectorAll(".history-item")) {
    tile.classList.toggle("current", tile.dataset.name === record?.name);
  }
  updateModes();
}

function setMasks(samples) {
  masks = samples;
  maskSignature = signature();
  maskSlot = 0;
  $("mask-tools").replaceChildren(...samples.map((sample, index) => {
    const control = button({label: formatSeconds(Number($("clip_start").value) + sample.frame / 24), title: "Mask at excerpt frame " + (sample.frame + 1),
      pressed: index === 0, onClick: () => selectMask(index)});
    return control;
  }));
  if (samples.length) selectMask(0);
  else $("mask-image").removeAttribute("src");
  if (mode === "mask" && !masks.length) setMode("source");
  else updateModes();
}

function selectMask(index) {
  maskSlot = index;
  $("mask-image").src = masks[index].url;
  [...$("mask-tools").children].forEach((item, slot) => item.setAttribute("aria-pressed", slot === maskSlot));
}

function clock() {
  return mode === "source" ? sourcePlayer : resultPlayer;
}

function setMode(next) {
  if ((["result", "compare"].includes(next) && !result) || (next === "mask" && !masks.length)) next = "source";
  const start = result?.settings?.clip_start || 0;
  let time = pendingSeek ?? clock().currentTime ?? 0;
  if (mode === "source" && next !== "source") time = Math.max(0, time - start);
  else if (mode !== "source" && next === "source") time += start;
  sourcePlayer.pause();
  resultPlayer.pause();
  mode = next;
  pendingSeek = null;
  updateModes();
  if (mode !== "mask") seek(time);
  resetZoom();
  updateTransport();
}

function updateModes() {
  const generating = !$("canvas-progress").hidden;
  $("placeholder").hidden = generating || Boolean(source);
  viewport.hidden = generating || !source;
  $("view-tools").hidden = generating || !source;
  $("playback-position").hidden = generating || !source || mode === "mask";
  $("preview-header").hidden = generating;
  stage.dataset.view = mode;
  for (const item of modeButtons) {
    const choice = item.dataset.view;
    item.disabled = choice === "mask" ? !masks.length : ["result", "compare"].includes(choice) && !result;
    item.setAttribute("aria-pressed", choice === mode);
  }
  const compare = mode === "compare";
  sourcePlayer.hidden = !["source", "compare"].includes(mode);
  resultPlayer.hidden = !["result", "compare"].includes(mode);
  $("mask-image").hidden = mode !== "mask";
  $("transport").hidden = mode === "mask";
  $("mask-tools").hidden = mode !== "mask";
  $("wipe").hidden = $("wipe-handle").hidden = document.querySelector(".compare-tags").hidden = !compare;
  sourcePlayer.muted = compare;
  const details = mode === "source" ? source : mode === "mask"
    ? {width: $("mask-image").naturalWidth, height: $("mask-image").naturalHeight}
    : result?.result;
  $("dimensions").hidden = !details?.width;
  if (details?.width) $("dimensions").textContent = Math.round(details.width) + " × " + details.height
    + (mode === "source" ? "" : " · 24 fps");
  resizeStage();
}

function resizeStage() {
  const image = $("mask-image");
  const width = mode === "mask" ? image.naturalWidth : mode === "source" ? source?.width : result?.result.width;
  const height = mode === "mask" ? image.naturalHeight : mode === "source" ? source?.height : result?.result.height;
  if (!width || !height || !viewport.clientWidth || !viewport.clientHeight) return;
  fitScale = Math.min(viewport.clientWidth / width, viewport.clientHeight / height);
  stage.style.setProperty("--stage-width", width * fitScale + "px");
  stage.style.setProperty("--stage-height", height * fitScale + "px");
  applyZoom();
}

function applyZoom() {
  const maxX = Math.max(0, (stage.offsetWidth * zoom - viewport.clientWidth) / 2);
  const maxY = Math.max(0, (stage.offsetHeight * zoom - viewport.clientHeight) / 2);
  pan.x = Math.min(maxX, Math.max(-maxX, pan.x));
  pan.y = Math.min(maxY, Math.max(-maxY, pan.y));
  stage.style.setProperty("--zoom", zoom);
  stage.style.setProperty("--pan-x", pan.x + "px");
  stage.style.setProperty("--pan-y", pan.y + "px");
  $("zoom-level").textContent = zoom === 1 ? "Fit" : Math.round(100 * zoom * fitScale) + "%";
  viewport.classList.toggle("pannable", maxX > 0 || maxY > 0);
}

function resetZoom() {
  zoom = 1;
  pan = {x: 0, y: 0};
  resizeStage();
}

function changeZoom(factor) {
  zoom = Math.max(0.25, Math.min(Math.max(10, 1 / fitScale), zoom * factor));
  applyZoom();
}

new ResizeObserver(resizeStage).observe(viewport);
$("mask-image").addEventListener("load", updateModes);
$("fit").onclick = resetZoom;
$("actual").onclick = () => { zoom = 1 / fitScale; applyZoom(); };
$("zoom-out").onclick = () => changeZoom(0.8);
$("zoom-in").onclick = () => changeZoom(1.25);
viewport.addEventListener("wheel", (event) => {
  event.preventDefault();
  changeZoom(event.deltaY < 0 ? 1.15 : 1 / 1.15);
}, {passive: false});

let drag;
viewport.addEventListener("pointerdown", (event) => {
  if ((event.target === $("wipe") && !event.altKey && event.button !== 1)
      || !viewport.classList.contains("pannable")) return;
  event.preventDefault();
  viewport.setPointerCapture(event.pointerId);
  viewport.classList.add("panning");
  drag = {x: event.clientX - pan.x, y: event.clientY - pan.y};
});
viewport.addEventListener("pointermove", (event) => {
  if (!drag) return;
  pan = {x: event.clientX - drag.x, y: event.clientY - drag.y};
  applyZoom();
});
viewport.addEventListener("lostpointercapture", () => {
  drag = null;
  viewport.classList.remove("panning");
});
$("wipe").addEventListener("input", () => stage.style.setProperty("--wipe", $("wipe").value + "%"));
$("wipe").addEventListener("pointerdown", (event) => {
  if (event.altKey || event.button === 1) return;
  const rect = stage.getBoundingClientRect();
  $("wipe").value = 100 * (event.clientX - rect.left) / rect.width;
  $("wipe").dispatchEvent(new Event("input"));
});
for (const item of modeButtons) item.onclick = () => setMode(item.dataset.view);

function formatTime(seconds) {
  const value = Number.isFinite(seconds) ? Math.max(0, seconds) : 0;
  return Math.floor(value / 60) + ":" + String(Math.floor(value % 60)).padStart(2, "0");
}

function formatSeconds(seconds) {
  return Number.isFinite(seconds) ? Math.max(0, seconds).toFixed(2) + " s" : "—";
}

function seek(time) {
  const player = clock();
  if (!Number.isFinite(player.duration) || (mode === "compare" && !Number.isFinite(sourcePlayer.duration))) {
    pendingSeek = time;
    return;
  }
  pendingSeek = null;
  player.currentTime = Math.max(0, Math.min(time, player.duration));
  if (mode === "compare") {
    sourcePlayer.currentTime = Math.min((result?.settings?.clip_start || 0) + player.currentTime, sourcePlayer.duration);
  }
  updateTransport();
}

function updateTransport() {
  if (mode === "mask") return;
  const player = clock();
  const timeline = $("timeline");
  timeline.disabled = !Number.isFinite(player.duration) || (mode === "compare" && !Number.isFinite(sourcePlayer.duration));
  $("play").disabled = $("previous").disabled = $("next").disabled = timeline.disabled;
  timeline.max = timeline.disabled ? 0 : player.duration;
  timeline.value = player.currentTime || 0;
  const duration = mode === "source" ? source?.duration : result?.result.duration;
  $("timecode").textContent = formatSeconds(player.currentTime) + " / " + formatSeconds(duration ?? player.duration);
  $("play").textContent = player.paused ? "▶" : "❚❚";
  $("play").setAttribute("aria-label", player.paused ? "Play" : "Pause");
}

async function togglePlay() {
  if (mode === "mask" || !source || $("play").disabled) return;
  const player = clock();
  if (!player.paused) {
    player.pause();
    return;
  }
  if (player.ended) seek(0);
  try {
    if (mode === "compare") {
      sourcePlayer.currentTime = (result?.settings?.clip_start || 0) + player.currentTime;
      await Promise.all([player.play(), sourcePlayer.play()]);
      requestAnimationFrame(syncCompare);
    } else {
      await player.play();
    }
  } catch (error) {
    if (mode === "compare") {
      sourcePlayer.pause();
      resultPlayer.pause();
    }
    if (error.name !== "AbortError") showError(error);
  }
}

function syncCompare() {
  if (mode !== "compare" || resultPlayer.paused) return;
  const target = (result?.settings?.clip_start || 0) + resultPlayer.currentTime;
  if (Math.abs(target - sourcePlayer.currentTime) > 0.075) sourcePlayer.currentTime = target;
  requestAnimationFrame(syncCompare);
}

function stepFrame(direction) {
  const player = clock();
  player.pause();
  seek(player.currentTime + direction / (mode === "source" ? source.fps || 24 : 24));
}

for (const player of [sourcePlayer, resultPlayer]) {
  player.addEventListener("loadedmetadata", () => {
    if (pendingSeek !== null) seek(pendingSeek);
  });
  for (const event of ["loadedmetadata", "durationchange", "timeupdate", "play", "pause", "ended"]) {
    player.addEventListener(event, updateTransport);
  }
  player.addEventListener("error", () => {
    if (player.getAttribute("src")) notify("The browser could not play this video.", true);
  });
}
resultPlayer.addEventListener("pause", () => { if (mode === "compare") sourcePlayer.pause(); });
$("timeline").addEventListener("input", () => seek(Number($("timeline").value)));
$("play").onclick = togglePlay;
$("previous").onclick = () => stepFrame(-1);
$("next").onclick = () => stepFrame(1);
document.addEventListener("keydown", (event) => {
  if (!source || !$("canvas-progress").hidden || mode === "mask" || event.altKey || event.ctrlKey || event.metaKey ||
      event.target.closest("input, textarea, select, button, a, summary, [contenteditable], [role='dialog']")) return;
  if (event.code === "Space") {
    event.preventDefault();
    togglePlay();
  } else if (["ArrowLeft", "ArrowRight"].includes(event.key)) {
    event.preventDefault();
    stepFrame(event.key === "ArrowLeft" ? -1 : 1);
  }
});

function rollSeed() {
  $("seed").value = crypto.getRandomValues(new BigUint64Array(1))[0].toString();
  return $("seed").value;
}

$("roll").onclick = rollSeed;
$("apply-prompt").onclick = () => {
  const who = $("build-subject").value.trim() || ($("operation").value === "object" ? "the selected object" : "the selected person");
  const details = $("build-character").value.trim().replace(/[.!?]+$/, "");
  const keep = $("build-keep").value.trim();
  const template = engine.prompts?.[$("operation").value] || originalPrompt;
  $("prompt").value = template.replace(/the selected (person|object)/, who).replace("<Picture 1>.",
    "<Picture 1>." + (details ? " Reference details: " + details + "." : "")) + (keep ? " " + keep : "");
};
form.addEventListener("input", (event) => {
  if (event.target === $("timeline")) return;
  if (event.target.name === "resolution") chosenQuality = true;
  if (["clip_start", "clip_end", "resolution"].includes(event.target.name)) targetPoint = null;
  updateSettings();
});

async function startJob(kind) {
  if (!form.reportValidity() || busy) return;
  if (kind === "swap" && !$("seed").value) rollSeed();
  const versions = kind === "swap" ? Number($("versions").value) : 1;
  const data = {...settings(), source: source.name, reference: reference?.name, versions};
  const submittedDraft = draftState();
  if (versions > 1) data.variant_references = variantImages.slice(0, versions - 1).map(image => image.name);
  busy = true;
  controls();
  notify("Submitting…");
  try {
    const response = await post(versions > 1 ? "/batches" : kind === "mask" ? "/mask" : "/jobs", data);
    const job = versions > 1 ? response.items[0] : response;
    notify(versions > 1 ? versions + " versions queued." : "");
    if (versions > 1) { showHistory(true); setPanel(true); }
    if (source?.name === job.source.name) selectJob(job, false, submittedDraft);
    await loadQueue();
  } catch (error) {
    showError(error);
  } finally {
    busy = false;
    controls();
  }
}
form.addEventListener("submit", (event) => { event.preventDefault(); if (!$("run").disabled) startJob("swap"); });
$("find").onclick = () => startJob("mask");

function clearSelection() {
  activeId = selectedJob = null;
  store.set("swap-active", null);
  if ($("canvas-progress").hidden) return;
  $("canvas-progress").hidden = true;
  renderSource.pause();
  setMedia(renderSource, null);
  renderSourceJob = null;
  updateModes();
}

function selectJob(job, restore = true, submittedDraft) {
  if (restore) {
    setResult(null);
    setMasks([]);
    setSource(job.source);
    applySettings(job.settings);
    setReference(job.reference);
    setMode("source");
  }
  activeId = job.id;
  selectedDraft = submittedDraft ?? draftState();
  store.set("swap-active", activeId);
  showJob(job);
}

function showJob(job) {
  selectedJob = job;
  if (terminal.includes(job.state)) {
    clearSelection();
    if (job.state === "failed") notify(job.error, true);
    if (job.state === "cancelled") notify("Job cancelled.");
    if (job.state === "complete") {
      if (job.kind === "mask") {
        const jobSignature = JSON.stringify([job.source.name, ...maskFields.map((key) => job.settings[key] ?? null)]);
        if (jobSignature !== signature()) {
          notify("Mask ready. Use Preview mask to check the current settings.");
          return;
        }
        setMasks(job.masks);
        setMode("mask");
        notify(job.cached ? "Loaded saved mask preview." : "Mask preview ready.");
      } else {
        if (!uploading.size && selectedDraft === draftState()) openResult(job.output);
        else notify("Swap complete. Open it from History.");
        loadHistory(true);
      }
    }
    return;
  }
  const generation = $("canvas-progress");
  if (generation.hidden) {
    sourcePlayer.pause();
    resultPlayer.pause();
    generation.hidden = false;
    updateModes();
  }
  const sampling = job.state === "running" && job.window > 0 && job.phase.startsWith("Window ");
  const samplingStarted = sampling && !generation.classList.contains("sampling");
  const footageProgress = job.kind === "swap" && job.window && job.windows
    ? (job.window - 1 + (job.step || 0) / 8) / job.windows : 0;
  generation.dataset.state = job.state;
  generation.classList.toggle("sampling", sampling);
  if (renderSourceJob !== job.id) {
    renderSourceJob = job.id;
    previewPausedByUser = false;
    renderSource.poster = job.settings.clip_start ? "" : job.source.poster;
    setMedia(renderSource, job.source.url);
    if (renderSource.readyState >= 1) renderSource.currentTime = job.settings.clip_start || 0;
  }
  if (samplingStarted && !previewPausedByUser && !matchMedia("(prefers-reduced-motion: reduce)").matches) {
    renderSource.play().catch(() => {});
  }
  if (job.state === "cancelling") renderSource.pause();
  $("render-title").textContent = job.kind === "mask" ? "Finding target" : versionLabel(job) + "Creating video";
  $("cancel").disabled = job.state === "cancelling";
  $("render-stage").textContent = job.state === "queued"
    ? (job.ahead ? job.ahead + (job.ahead === 1 ? " job ahead" : " jobs ahead") : "Waiting for engine")
    : sampling ? (job.step ? "Sampling · step " + job.step + " of 8" : "Starting sampling") : job.phase;
  $("render-percent").textContent = job.percent + "%";
  $("render-bar").value = job.percent;
  const progress = job.kind === "mask" ? job.percent : job.percent >= 95 ? 100 : 100 * footageProgress;
  $("render-filmstrip").style.setProperty("--rendered", Math.max(0, Math.min(100, progress)) + "%");
  $("render-window").textContent = job.window ? "Window " + job.window + " of " + job.windows
    : job.kind === "mask" ? "Mask progress" : "Video timeline";
  $("render-duration").textContent = job.estimate?.frames ? "Target " + formatSeconds(job.estimate.frames / 24) : "";
  updateElapsed();
}

function updateRenderPlayback() {
  const label = renderSource.paused ? "Play source preview" : "Pause source preview";
  $("render-play").textContent = renderSource.paused ? "▶" : "❚❚";
  $("render-play").title = label;
  $("render-play").setAttribute("aria-label", label);
}

function keepRenderPreviewInRange() {
  if (!selectedJob || renderSource.readyState < 1 || renderSource.seeking) return;
  const start = selectedJob.settings.clip_start || 0;
  const end = start + selectedJob.estimate.frames / 24;
  if (renderSource.currentTime < start || renderSource.currentTime >= end) renderSource.currentTime = start;
}
for (const event of ["loadedmetadata", "play", "timeupdate"]) renderSource.addEventListener(event, keepRenderPreviewInRange);

for (const event of ["play", "pause", "emptied"]) renderSource.addEventListener(event, updateRenderPlayback);
$("render-play").onclick = async () => {
  if (!renderSource.paused) {
    previewPausedByUser = true;
    renderSource.pause();
    return;
  }
  previewPausedByUser = false;
  try { await renderSource.play(); }
  catch { notify("The source preview could not play.", true); }
};

function updateElapsed() {
  if (!selectedJob) return;
  const elapsed = Math.max(0, Date.now() / 1000 - (selectedJob.started || selectedJob.created));
  $("render-time").textContent = formatTime(elapsed) + (selectedJob.eta_seconds
    ? " elapsed · about " + formatTime(selectedJob.eta_seconds) + " remaining" : " elapsed");
}

async function cancelJob(id) {
  try {
    const job = await post("/jobs/" + id + "/cancel");
    if (activeId === id) showJob(job);
    await loadQueue();
  } catch (error) {
    showError(error);
  }
}
$("cancel").onclick = () => { if (activeId) cancelJob(activeId); };

async function pollSelected() {
  const id = activeId;
  if (!id || pollingJob) return;
  pollingJob = true;
  try {
    const job = await request("/jobs/" + id);
    if (activeId === id) showJob(job);
  } catch (error) {
    if (activeId !== id) return;
    if (error.status === 404) clearSelection();
    showError(error);
  } finally {
    pollingJob = false;
  }
}

async function loadQueue() {
  if (loadingQueue) return;
  loadingQueue = true;
  try {
    const {items} = await request("/jobs");
    $("queue-count").textContent = items.length;
    $("queue-empty").textContent = "No active jobs.";
    $("queue-empty").hidden = Boolean(items.length);
    const snapshot = JSON.stringify(items.map(({id, phase, state}) => [id, phase, state]));
    if (snapshot === observedQueue) return;
    if (observedQueue && JSON.parse(observedQueue).some(([id]) => !items.some(job => job.id === id))) loadHistory(true);
    observedQueue = snapshot;
    $("queue-list").replaceChildren(...items.map((job) => el("li", {},
      button({label: versionLabel(job) + job.source.original_name + " · " + job.phase, title: job.kind === "mask" ? "Open mask job" : "Open swap job",
        onClick: () => { if (job.kind === "repair") location.href = "/repair?base=" + encodeURIComponent(job.base); else { notify(); selectJob(job); } }}),
      button({icon: "x", variant: "ghost icon", title: "Cancel job", disabled: job.state === "cancelling",
        onClick: () => cancelJob(job.id)}),
    )));
  } catch {
    $("queue-empty").textContent = "Queue unavailable.";
  } finally {
    loadingQueue = false;
  }
}

function openResult(item) {
  if (item.kind) {
    const url = videoUrl(item);
    const preview = el("video", {class: "editor-output-preview", controls: true, playsinline: true, src: url});
    const dialog = modal({title: item.kind + " · " + item.source.original_name, wide: true, onClose: () => preview.pause()});
    const route = item.kind === "Sequence" ? "/cut" : "/repair";
    dialog.body.append(preview, el("a", {class: "btn btn--primary", href: url + "?download=1", download: item.name, text: "Download MP4"}));
    if (item.project && item.project_available !== false) {
      dialog.body.append(el("a", {class: "btn btn--outline", href: route + "?base=" + encodeURIComponent(item.project) +
        (item.take ? "&clip=" + encodeURIComponent(item.take) : ""), text: "Open project"}));
    }
    return;
  }
  clearSelection();
  setResult(item);
  setSource(item.source);
  applySettings(item.settings);
  setReference(item.reference);
  setMasks(item.masks);
  setMode("result");
  seek(0);
  notify();
}

function historyTile(item) {
  const url = videoUrl(item);
  const title = versionLabel(item) + (item.kind ? item.kind + " · " : "") + item.source.original_name;
  const poster = el("img", {src: url + "/poster", alt: "", loading: "lazy", onLoad: (event) => event.target.classList.add("loaded")});
  if (poster.complete) poster.classList.add("loaded");
  const video = el("video", {hidden: true, muted: true, loop: true, playsinline: true, "aria-hidden": "true", preload: "none"});
  video.muted = true;
  let hover;
  const open = el("button", {
    type: "button", class: "history-item" + (result?.name === item.name ? " current" : ""),
    title, dataset: {name: item.name}, "aria-label": "Open " + title,
    onClick: () => openResult(item),
    onPointerenter: (event) => {
      if (event.pointerType === "touch") return;
      hover = setTimeout(async () => {
        video.src = url;
        try {
          await video.play();
          if (open.matches(":hover")) video.hidden = false;
        } catch { /* The poster remains available. */ }
      }, 180);
    },
    onPointerleave: () => {
      clearTimeout(hover);
      video.pause();
      video.hidden = true;
      video.removeAttribute("src");
      if (video.readyState) video.load();
    },
  }, poster, video, el("span", {class: "badge", text: formatSeconds(item.result.duration) + " · " + item.settings.resolution}));
  const frame = el("div", {class: "history-frame"}, open);
  frame.append(button({icon: "trash", variant: "ghost icon danger", class: "btn history-delete btn--ghost btn--icon btn--danger",
    title: "Delete " + item.name, onClick: async () => {
      if (!await confirm(frame, {message: item.kind ? "Delete this MP4 from History and the output folder?" : "Delete this swap and its repair timeline permanently?", danger: true})) return;
      try {
        await request(url, {method: "DELETE"});
        if (result?.name === item.name) {
          setResult(null);
          setMasks([]);
          setSource(null);
          setReference(null);
          setMode("source");
        }
        await loadHistory(true);
      } catch (error) { showError(error); }
    }}));
  return el("li", {}, frame, el("span", {class: "history-cap", text: title}));
}

async function loadHistory(reset = false) {
  if (!reset && (loadingHistory || !more)) return;
  const generation = reset ? ++libraryGeneration : libraryGeneration;
  loadingHistory = true;
  if (reset) {
    offset = 0;
    more = true;
  }
  try {
    const data = await request("/library?offset=" + offset);
    if (generation !== libraryGeneration) return;
    updateSourceShelf(data.items, reset);
    const items = data.items.map(historyTile);
    if (reset) $("history-list").replaceChildren(...items);
    else $("history-list").append(...items);
    offset += data.items.length;
    more = data.more;
    $("history-status").textContent = offset ? "" : "No swaps yet.";
    $("load-more").hidden = !more;
  } catch (error) {
    if (generation === libraryGeneration) $("history-status").textContent = error.message;
  } finally {
    if (generation === libraryGeneration) loadingHistory = false;
  }
}

function setPanel(queue) {
  queueVisible = queue;
  $("queue-tab").setAttribute("aria-pressed", queue);
  $("history-tab").setAttribute("aria-pressed", !queue);
  $("queue-scroll").hidden = !queue;
  $("history-scroll").hidden = queue;
}
$("queue-tab").onclick = () => { setPanel(true); loadQueue(); };
$("history-tab").onclick = () => setPanel(false);
$("refresh").onclick = () => queueVisible ? loadQueue() : loadHistory(true);
$("load-more").onclick = () => loadHistory();
new IntersectionObserver(([entry]) => { if (entry.isIntersecting) loadHistory(); },
  {root: $("history-scroll"), rootMargin: "100px"}).observe($("load-more"));

function showHistory(visible) {
  document.querySelector(".workbench").classList.toggle("no-history", !visible);
  $("history").hidden = !visible;
  $("history-toggle").setAttribute("aria-pressed", visible);
  store.set("swap-history", visible);
}
$("history-toggle").onclick = () => showHistory($("history").hidden);
showHistory(store.get("swap-history", true));

const licence = "https://huggingface.co/akatz-ai/MiniMax-H3-Character-Swap-LoRA/blob/main/LICENSE";
$("first-run").hidden = store.get("swap-licence-dismissed", false);
$("dismiss-licence").onclick = () => {
  store.set("swap-licence-dismissed", true);
  $("first-run").hidden = true;
};
$("about").onclick = () => {
  const {body} = modal({title: "About Xync-swap-character"});
  body.append(el("p", {text: "MiniMax H3 Ref2VA and Character Swap V1.5 run locally in ComfyUI. Results are AI-edited. Use characters and likenesses you have permission to use."}),
    el("a", {href: licence, target: "_blank", rel: "noopener", text: "MiniMax H3 Community License Agreement"}));
};
$("engine-details").onclick = () => {
  const {body} = modal({title: "Engine status"});
  body.append(el("p", {text: engine.message || "Connecting…"}));
  if (engine.gpu) body.append(el("p", {text: engine.gpu + " · " + (engine.vram_bytes / 1024 ** 3).toFixed(1) + " GB"}));
  if (engine.versions) body.append(el("p", {text: "ComfyUI " + engine.versions.comfyui + " · H3 Relay " + engine.versions.h3_relay}));
  if (engine.missing_models?.length) body.append(el("ul", {}, engine.missing_models.map((name) => el("li", {text: name}))));
};

function setOptions(id, choices) {
  if (!choices?.length || (choices.length === $(id).options.length
      && choices.every((choice, index) => $(id).options[index].value === String(choice)))) return;
  const selected = $(id).value;
  $(id).replaceChildren(...choices.map((choice) => el("option", {value: choice, text: choice})));
  if (choices.some(choice => String(choice) === selected)) $(id).value = selected;
}

async function loadEngine() {
  if (loadingEngine) return;
  loadingEngine = true;
  try {
    const status = await request("/status");
    if (!engine.prompts && status.prompts && $("prompt").value === originalPrompt) {
      $("prompt").value = status.prompts[$("operation").value];
    }
    engine = status;
    $("engine").textContent = engine.message;
    $("engine-light").classList.toggle("ready", engine.ready);
    $("vram-hint").hidden = !engine.vram_bytes || engine.vram_bytes >= 20 * 1024**3;
    if (engine.vram_bytes && !chosenQuality) form.elements.namedItem("resolution").value = engine.default_quality;
    setOptions("window_frames", engine.window_frames);
    setOptions("history_frames", engine.history_frames);
    updateSettings();
  } catch {
    engine = {message: "Server offline"};
    $("engine").textContent = engine.message;
    $("engine-light").classList.remove("ready");
    controls();
  } finally {
    loadingEngine = false;
  }
}

async function init() {
  await Promise.all([loadEngine(), loadHistory(true), loadQueue()]);
  const last = store.get("swap-active", null);
  if (last && !activeId) {
    try {
      const job = await request("/jobs/" + last);
      if (!activeId) selectJob(job);
    } catch { store.set("swap-active", null); }
  }
}

setupWorkbench();
init();
window.addEventListener("pageshow", e => { if (e.persisted) loadHistory(true); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) loadHistory(true); });
setInterval(loadEngine, 5500);
setInterval(loadQueue, 2300);
setInterval(pollSelected, 1000);

