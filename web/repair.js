"use strict";
const $ = (id) => document.getElementById(id);
const player = $("player"),
  canvas = $("canvas"),
  ctx = canvas.getContext("2d");
const colors = ["#4bd6a2", "#ac91ff", "#ffba62", "#54baff"];
const fps = 24;
let baseName = new URLSearchParams(location.search).get("base"),
  project,
  people = [],
  selected = 0;
let start = 0,
  end = 0,
  frame = 0,
  tool = "positive",
  jobId,
  busy = false,
  stroke,
  historyMarks = [];
let descriptor,
  intendedFrame = 0,
  playing = false,
  playUntil = null,
  seeking = false;
const uploadedNames = {};
let engineState = null;
async function checkEngine() {
  try { engineState = await api("/status"); }
  catch { engineState = {message: "Connecting to the local engine…"}; }
  if (project && people.length) drawUI();
  if (!engineState.ready) window.setTimeout(checkEngine, 5500);
}
const prefix = () => "/repairs/" + encodeURIComponent(baseName);
const total = () => project.base.result.frames;
const person = () => people[selected];
const photos = (p) => p.reference ? [p.reference, ...(p.extra_references || [])] : [];
const seconds = (f) => (f / fps).toFixed(3).replace(/\.?0+$/, "") || "0";
const clamp = (x, lo, hi) => Math.min(hi, Math.max(lo, x));
const copy = (obj) => JSON.parse(JSON.stringify(obj));
const storeKey = () => "xync-repair-v1:" + baseName + ":" + project.base.created;
const scope = () => ({
  start,
  end,
  people: people.map(({extra_references, prompt, ...p}) => ({
    ...p,
    reference: p.role === "replace" ? p.reference : null,
    ...(p.role === "replace" && p.reference && extra_references?.length ? {extra_references} : {}),
    ...(p.role === "replace" && prompt ? {prompt} : {}),
    keys: p.keys
      .filter((k) => k.frame >= start && k.frame < end)
      .slice()
      .sort((a, b) => a.frame - b.frame),
  })),
});
const ordered = (obj) =>
  Array.isArray(obj)
    ? obj.map(ordered)
    : obj && typeof obj === "object"
      ? Object.fromEntries(
          Object.keys(obj)
            .sort()
            .map((k) => [k, ordered(obj[k])]),
        )
      : obj;
const same = (a, b) => JSON.stringify(ordered(a)) === JSON.stringify(ordered(b));
const makePerson = (i) => ({
  color: colors[i % colors.length],
  negative_color: "#ff6474",
  role: "replace",
  grow: 4,
  reference: i === 0 ? project.base.reference?.name || null : null,
  extra_references: i === 0 ? (project.base.settings.reference_nodes || []).map(n => n.name) : [],
  ...(i === 0 && project.base.settings.operation === "object" ? {target_type: "object"} : {}),
  ...(i === 0 && project.base.settings.subject && project.base.settings.subject !== "person"
    ? {subject: project.base.settings.subject} : {}),
  use_original: false,
  keys: [],
});

function tell(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}
async function api(url, body) {
  const r = await fetch(
    url,
    body === undefined
      ? {}
      : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) },
  );
  if (!r.ok) throw Error((await r.text()).slice(0, 350) || "Request failed.");
  return r.json();
}
function persist() {
  try {
    localStorage.setItem(
      storeKey(),
      JSON.stringify({ revision: project.revision, start, end, people, selected }),
    );
  } catch {}
}
function setSpec(s) {
  start = s.start;
  end = s.end;
  people = copy(s.people);
  selected = Math.min(selected, people.length - 1);
  historyMarks = [];
}
function drawTargetTracks() {
  const tracks = $("target-tracks");
  tracks.replaceChildren(...people.map((target, i) => {
    const row = document.createElement("button");
    const label = document.createElement("span");
    const band = document.createElement("span");
    const ticks = document.createElement("canvas");
    ticks.width = 1200;
    ticks.height = 18;
    const ctx = ticks.getContext("2d");
    const x = f => Math.round(f / total() * ticks.width);
    ctx.fillStyle = target.color;
    ctx.globalAlpha = .18;
    ctx.fillRect(x(start), 0, x(end) - x(start), ticks.height);
    ctx.globalAlpha = 1;
    const marks = target.keys.map(k => k.frame).sort((a, b) => a - b);
    for (const f of marks) ctx.fillRect(Math.min(ticks.width - 3, x(f)), 3, 3, 12);
    label.textContent = target.subject || (target.target_type === "object" ? "Object" : "Person " + (i + 1));
    band.className = "track-band";
    band.append(ticks);
    row.append(label, band);
    row.style.setProperty("--track-color", target.color);
    row.setAttribute("aria-pressed", i === selected);
    row.title = label.textContent + " · " + marks.length + " corrections. Click a mark or use the arrow keys.";
    function activate(f, focus) {
      selected = i;
      seek(f);
      persist();
      drawUI();
      if (focus) tracks.children[i].focus();
    }
    row.onclick = e => {
      if (!e.detail || !band.contains(e.target)) { activate(frame, true); return; }
      const rect = band.getBoundingClientRect();
      const clicked = clamp(Math.floor((e.clientX - rect.left) / rect.width * total()), 0, total() - 1);
      const nearest = marks.reduce((best, f) => Math.abs(f - clicked) < Math.abs(best - clicked) ? f : best, Infinity);
      activate(Math.abs(nearest - clicked) <= Math.max(1, total() * 7 / rect.width) ? nearest : clicked, true);
    };
    row.onkeydown = e => {
      if (!["ArrowLeft", "ArrowRight"].includes(e.key)) return;
      e.preventDefault();
      e.stopPropagation();
      const next = e.key === "ArrowRight" ? marks.find(f => f > frame) : marks.findLast(f => f < frame);
      activate(next ?? frame, true);
    };
    return row;
  }));
}

function drawUI() {
  if (!project) return;
  const p = person(),
    valid = start >= 0 && start < end && end <= total(),
    active = frame >= start && frame < end;
  for (const [id, value] of [["in", seconds(start)], ["out", seconds(end)],
                             ["in-frame", start + 1], ["out-frame", end]]) {
    if (document.activeElement !== $(id)) $(id).value = value;
  }
  $("in-frame").max = $("out-frame").max = total();
  const targets = people.filter(p => p.role !== "protect").length;
  $("range").textContent = valid ? (end - start) + " frames · " + seconds(end - start) + " s · " +
    targets + (targets === 1 ? " target" : " targets") : "Choose Out at or after In frame";
  const strip = prefix() + "/strip/" + project.revision;
  if ($("filmstrip").getAttribute("src") !== strip) $("filmstrip").src = strip;
  $("ruler").replaceChildren(
    ...Array.from({ length: 5 }, (_, i) => {
      const s = document.createElement("span");
      s.textContent = seconds(Math.round((total() * i) / 4)) + " s";
      return s;
    }),
  );
  drawTargetTracks();
  $("selection-band").style.left = (100 * start) / total() + "%";
  $("selection-band").style.width = Math.max(0, (100 * (end - start)) / total()) + "%";
  $("persons").replaceChildren(
    ...people.map((v, i) => {
      const b = document.createElement("button");
      const name = document.createElement("strong"), detail = document.createElement("small");
      name.textContent = (v.subject || "Person") + " " + (i + 1);
      detail.textContent = v.role === "protect" ? "Protect" : v.role === "remove" ? "Background fill" :
        uploadedNames[v.reference] || project.references?.[v.reference] || (v.reference ? "Reference set" : "Choose photo");
      if (v.role === "replace" && v.reference) {
        const thumb = document.createElement("img");
        thumb.alt = ""; thumb.src = "/input/" + encodeURIComponent(v.reference) + "/poster"; b.append(thumb);
      }
      const words = document.createElement("span"); words.append(name,detail); b.append(words);
      b.title = uploadedNames[v.reference] || project.references?.[v.reference] || v.role;
      b.style.setProperty("--person", v.color);
      b.setAttribute("aria-pressed", i === selected);
      b.onclick = () => {
        selected = i;
        drawUI();
        persist();
      };
      return b;
    }),
  );
  $("color").value = p.color;
  $("neg-color").value = p.negative_color || "#ff6474";
  $("role").value = p.role;
  $("grow").value = p.grow;
  $("blend-help").hidden = p.role !== "replace" || Boolean(p.frame_only);
  $("use-original").checked = p.use_original;
  const saved = new Map();
  const maskSources = [...(project.starting_masks || []), ...project.edits, project.candidate, project.mask].filter(Boolean);
  for (const edit of maskSources) {
    if (edit.start > start || edit.end < end) continue;
    edit.spec.people.forEach((v, layer) => {
      const label = edit.token === project.mask?.token ? "Latest preview" : "Saved mask";
      saved.set(edit.token + "/" + layer, new Option(label + " · person " + (layer+1) + " · " + seconds(edit.start) + " s", edit.token + "/" + layer));
    });
  }
  $("saved-wrap").hidden = !saved.size && !p.prior_mask;
  $("saved-mask").replaceChildren(new Option("Draw on source", ""), ...saved.values());
  if (p.prior_mask) {
    const key = p.prior_mask.token + "/" + p.prior_mask.layer;
    if (!saved.has(key)) $("saved-mask").add(new Option("Outside available mask range",key));
    $("saved-mask").value = key;
  }
  $("saved-mask").disabled = busy;
  const m = project.mask;
  $("touch-up").hidden = !m || m.start > start || m.end < end || !m.spec.people[selected];
  $("touch-up").disabled = busy;
  $("use-original").disabled = busy || !project.original_mask;
  $("ref-row").hidden = p.role !== "replace";
  $("mask-method").value = p.frame_only ? "frames" : "track";
  $("subject-label").hidden = Boolean(p.frame_only);
  $("brush-help").textContent = p.frame_only
    ? "Paint each frame you want to change. Unpainted frames keep the starting mask, or stay empty. Use the arrows to step one frame."
    : "Click inside the target and exclude unwanted areas. Tracking fills the frames between corrections. Paint or erase for precise edges.";
  if (p.frame_only && !["paint", "erase"].includes(tool)) tool = "paint";
  $("person-prompt").placeholder = project.base.settings.prompt;
  if (document.activeElement !== $("person-prompt")) $("person-prompt").value = p.prompt || "";
  const refs = photos(p);
  $("reference-list").replaceChildren(...refs.map((name, i) => {
    const b = document.createElement("button"), img = document.createElement("img");
    img.src = "/input/" + encodeURIComponent(name) + "/poster"; img.alt = "";
    b.append(img, "Picture " + (i + 1) + " ×");
    b.title = "Remove " + (uploadedNames[name] || project.references?.[name] || "picture " + (i + 1));
    b.setAttribute("aria-label", b.title); b.disabled = busy;
    b.onclick = () => { const keep = refs.filter((_, n) => n !== i); setPhotos(p, keep); changed(); };
    return b;
  }));
  $("fill-hint").hidden = p.role !== "remove";
  $("mask-subject").value = p.subject || "person";
  $("mask-subject").disabled = busy;
  if (p.reference) $("ref-thumb").src = "/input/" + encodeURIComponent(p.reference) + "/poster";
  else $("ref-thumb").removeAttribute("src");
  $("ref-name").textContent = uploadedNames[p.reference] || project.references?.[p.reference] ||
    (p.reference ? "Selected reference" : "Choose a photo");
  $("add").disabled = busy || people.length >= 4;
  $("add-object").disabled = $("add").disabled || !engineState?.prompts;
  $("remove").disabled = busy || people.length <= 1;
  for (const id of ["color", "neg-color", "role", "grow", "ref-file", "person-prompt", "mask-method", "in", "out", "in-frame", "out-frame", "mark-in", "mark-out", "one-frame", "all-frames"])
    $(id).disabled = busy;
  for (const b of document.querySelectorAll("[data-tool]")) {
    b.setAttribute("aria-pressed", tool === b.dataset.tool);
    b.disabled = busy || (p.frame_only && ["positive", "negative"].includes(b.dataset.tool));
  }
  $("size-wrap").hidden = !["paint", "erase"].includes(tool);
  $("keys").replaceChildren(
    ...p.keys
      .slice()
      .sort((a, b) => a.frame - b.frame)
      .map((k) => {
        const b = document.createElement("button");
        b.textContent = seconds(k.frame) + " s" + (k.absent ? " · absent" : "");
        b.title = "Go to correction";
        b.onclick = () => seek(k.frame);
        return b;
      }),
  );
  $("absent").disabled = busy || !active;
  $("clear-key").disabled = busy || !p.keys.some((k) => k.frame === frame);
  $("undo-mark").disabled = busy || !historyMarks.length;
  const pendingRestart = !project.clips && people.some(p => p.frame_only || p.prompt || p.extra_references?.length);
  const canMask = !pendingRestart && (people.every(p => p.frame_only) ? engineState?.editor_ready : engineState?.mask_ready);
  const replacements = people.filter(p => p.role === "replace");
  const renderReady = replacements.every(p => p.target_type === "object") ? engineState?.creation_ready?.motion :
    (engineState?.replacement_ready ?? engineState?.ready);
  const canGenerate = canMask && (!replacements.length || renderReady);
  const missingMask = people.findIndex(p => !p.prior_mask && !p.use_original && !p.keys.some(k => start <= k.frame && k.frame < end));
  const missingPhoto = people.findIndex(p => p.role === "replace" && !p.reference);
  const onlyProtect = people.every(p => p.role === "protect");
  $("track").disabled = busy || !valid || !canMask || missingMask >= 0;
  $("generate").disabled = busy || !valid || !canGenerate || missingMask >= 0 || missingPhoto >= 0 || onlyProtect;
  $("engine-status").textContent = pendingRestart ? "Restart Xync Swap after the current render to use these editor settings."
    : !valid ? "Set Out after In."
    : missingMask >= 0 ? "Mark person " + (missingMask + 1) + " on a frame inside the selected range."
    : missingPhoto >= 0 ? "Add a reference photo for person " + (missingPhoto + 1) + " to generate."
    : onlyProtect ? "Choose Replace or Remove for at least one person to generate."
    : canGenerate ? "" : engineState?.message || "Checking the local engine…";
  $("original-mask").disabled = busy || (!project.original_mask && !engineState?.mask_ready);
  const hasOriginalTarget = !project.base.source_project && project.base.settings.operation !== "motion";
  $("original-mask").hidden = !hasOriginalTarget;
  $("use-original").closest("label").hidden = !hasOriginalTarget;
  $("generate").textContent = valid ? "Generate " + (end - start) + " frames · " + targets +
    (targets === 1 ? " target" : " targets") : "Check selected range";
  $("original-mask").textContent = project.original_mask ? "Show original mask" : "Load original mask";
  $("undo").disabled = busy || !project.edits.length;
  $("place-range").hidden = !project.base.parent_edit || !project.edits.length || project.edits.at(-1).auto_place;
  $("place-range").disabled = busy;
  $("take").hidden = !project.candidate;
  $("accept").disabled = busy || !project.candidate;
  $("accept").textContent = "Apply latest clip to timeline";
  $("accept").title = "Use the latest generated pixels at their original In and Out points";
  $("preview").disabled = busy || !project.candidate;
  $("view").querySelector('[value="original"]').disabled = !project.original_mask;
  $("view").querySelector('[value="masks"]').disabled = !project.mask && !project.edits.length;
  $("view").querySelector('[value="review"]').disabled = !project.candidate;
  $("edit-list").replaceChildren(
    ...project.edits.map((e, i) => {
      const b = document.createElement("button");
      b.textContent = i + 1 + ". " + seconds(e.start) + "–" + seconds(e.end) + " s";
      b.title = "Load this repair's range and corrections";
      b.disabled = busy;
      b.onclick = () => {
        setSpec(e.spec);
        $("view").value = "timeline";
        seek(e.start);
        changed();
      };
      return b;
    }),
  );
  if (!project.edits.length) $("edit-list").textContent = "No accepted edits yet.";
  $("segments").replaceChildren(
    ...project.edits.map((e) => {
      const i = document.createElement("i");
      i.style.left = (100 * e.start) / total() + "%";
      i.style.width = (100 * (e.end - e.start)) / total() + "%";
      return i;
    }),
  );
  $("export").href = project.export;
  $("export").textContent = project.edits.length ? "Download full timeline" : "Download original swap";
  $("export").hidden = !project.edits.length && Boolean(project.base.source_project);
  drawClipOutput();
  drawMarks();
}
function drawClipOutput() {
  const clips = project.clips || [...project.edits, project.candidate].filter(Boolean), menu = $("clip-choice");
  $("view").querySelector('[value="clip"]').disabled = !clips.length;
  $("clip-output").hidden = !clips.length;
  if (!clips.length) return;
  const requested = menu.value || new URLSearchParams(location.search).get("clip");
  const active = clips.find(c => c.id === requested) || clips.find(c => c.id === project.candidate?.id) || clips.at(-1);
  if (menu.options.length !== clips.length || menu.options[0]?.value !== clips.at(-1).id) {
    menu.replaceChildren(...clips.map((c, i) => new Option("Clip " + (i + 1) + " · " +
      seconds(c.start) + "–" + seconds(c.end) + " s", c.id)).reverse());
  }
  menu.value = active.id;
  $("take").hidden = active.id !== project.candidate?.id;
  const url = prefix() + "/take/" + active.id + "/patch";
  if ($("view").value === "clip") {
    $("export").href = url;
    $("export").textContent = "Download generated range";
    $("export").hidden = false;
  } else {
    $("export").href = project.export;
    $("export").textContent = project.edits.length ? "Download full timeline" : "Download original swap";
    $("export").hidden = !project.edits.length && Boolean(project.base.source_project);
  }
  if ($("clip-player").getAttribute("src") !== url) $("clip-player").src = url;
  $("download-clip").href = url;
  $("download-clip").download = "clip-" + active.id + ".mp4";
  const sequence = project.base.parent_edit?.name || baseName;
  $("use-clip").textContent = project.base.parent_edit ? "Use clip in parent sequence" : "Use clip in sequence";
  $("use-clip").href = "/cut?base=" + encodeURIComponent(sequence) + "&clip=" + active.id;
}
$("clip-choice").onchange = () => {
  $("view").value = "clip";
  drawClipOutput();
  const clip = project.clips.find(c => c.id === $("clip-choice").value);
  if (clip) seek(clip.start);
};
$("use-clip").onclick = async e => {
  const parent = project.base.parent_edit?.name;
  if (!parent) return;
  e.preventDefault();
  if (busy) return;
  busy = true;
  const next = $("use-clip").href, clip = $("clip-choice").value;
  drawUI();
  try {
    const url = "/sequences/" + encodeURIComponent(parent), s = await api(url);
    await api(url + "/import-clip", {version: s.version, revision: s.revision, child: baseName, clip});
    location.assign(next);
  } catch (err) { tell(err.message, true); }
  finally { busy = false; drawUI(); }
};
$("clip-player").onplay = () => stop();
function changed() {
  persist();
  drawUI();
  if (project.candidate && !same(scope(), project.candidate.spec))
    tell("Settings changed. Generate again to see them in a new clip.");
}

function mediaFor(f) {
  const main = { url: project.current, lo: 0, hi: total(), offset: 0 };
  const source = { ...main, url: "/sequences/" + encodeURIComponent(baseName) + "/original" };
  const mode = $("view").value;
  if (mode === "clip") {
    const clip = project.clips?.find(c => c.id === $("clip-choice").value);
    if (clip && clip.start <= f && f < clip.end) {
      return {lo: clip.start, hi: clip.end, offset: 0, url: prefix() + "/take/" + clip.id + "/patch"};
    }
  }
  if (mode === "source") return source;
  if (mode === "original" && project.original_mask)
    return { ...main, url: prefix() + "/mask/" + project.original_mask };
  if (mode === "masks") {
    const m = [project.mask, ...project.edits.slice().reverse()].find((e) => e && e.start <= f && f < e.end);
    if (m) return { lo: m.start, hi: m.end, url: prefix() + "/mask/" + m.token, offset: 0 };
    return project.original_mask ? { ...main, url: prefix() + "/mask/" + project.original_mask } : source;
  }
  const c = project.candidate;
  if (mode === "review" && c && f >= c.review_start && f < c.review_end)
    return { lo: c.review_start, hi: c.review_end, url: prefix() + "/take/" + c.id + "/review", offset: 0 };
  return main;
}
function resize() {
  if (!project) return;
  const box = $("screen").getBoundingClientRect(),
    r = project.base.result.width / project.base.result.height;
  const w = Math.min(box.width, box.height * r);
  $("picture").style.width = w + "px";
  $("picture").style.height = w / r + "px";
  canvas.width = Math.max(1, Math.round(w * devicePixelRatio));
  canvas.height = Math.max(1, Math.round((w / r) * devicePixelRatio));
  drawMarks();
}
function drawMarks() {
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  if (!people.length) return;
  const w = canvas.width,
    h = canvas.height,
    unit = devicePixelRatio;
  for (const [i, p] of people.entries()) {
    const k = p.keys.find((k) => k.frame === frame);
    if (!k) continue;
    ctx.globalAlpha = i === selected ? 1 : 0.65;
    for (const s of [...k.strokes, ...(i === selected && stroke ? [stroke] : [])]) {
      ctx.beginPath();
      ctx.strokeStyle = s.include ? p.color : p.negative_color || "#ff6474";
      ctx.fillStyle = ctx.strokeStyle;
      ctx.lineWidth = s.radius * 2 * Math.min(w, h);
      ctx.lineJoin = ctx.lineCap = "round";
      ctx.globalAlpha = 0.6;
      s.path.forEach(([x, y], j) => (j ? ctx.lineTo(x * w, y * h) : ctx.moveTo(x * w, y * h)));
      ctx.stroke();
      if (s.path.length === 1) {
        const [x, y] = s.path[0];
        ctx.beginPath();
        ctx.arc(x * w, y * h, ctx.lineWidth / 2, 0, Math.PI * 2);
        ctx.fill();
      }
    }
    for (const type of ["positive", "negative"])
      for (const [x, y] of k[type]) {
        ctx.globalAlpha = 1;
        ctx.beginPath();
        ctx.arc(x * w, y * h, 8 * unit, 0, Math.PI * 2);
        ctx.fillStyle = type === "positive" ? p.color : p.negative_color || "#ff6474";
        ctx.fill();
        ctx.fillStyle = "#141019";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.font = "bold " + 13 * unit + "px sans-serif";
        ctx.fillText(type === "positive" ? "+" : "−", x * w, y * h);
      }
  }
  ctx.globalAlpha = 1;
}
function showFrame(f) {
  frame = clamp(f, 0, total() - 1);
  $("scrub").value = frame;
  $("target-tracks").style.setProperty("--playhead", (100 * frame / total()) + "%");
  const clip = $("view").value === "clip" ? project.clips?.find(c => c.id === $("clip-choice").value) : null;
  $("time").textContent = clip ? seconds(frame - clip.start) + " / " + seconds(clip.end - clip.start) + " s"
    : seconds(frame) + " s";
  $("frame-num").textContent = clip ? "Frame " + (frame - clip.start + 1) + " / " + (clip.end - clip.start) +
    " · source frame " + (frame + 1) : "Frame " + (frame + 1) + " / " + total();
  drawMarks();
  $("absent").disabled = busy || frame < start || frame >= end;
  $("clear-key").disabled = busy || !person().keys.some((k) => k.frame === frame);
}
function position() {
  if (!descriptor || player.readyState < 1) return;
  const t = descriptor.offset + (intendedFrame - descriptor.lo + 0.45) / fps;
  if (Math.abs(player.currentTime - t) > 0.002) {
    seeking = true;
    player.currentTime = t;
  } else {
    seeking = false;
    if (playing) player.play().catch(() => stop());
  }
}
function display(f) {
  showFrame(f);
  intendedFrame = frame;
  const media = mediaFor(frame),
    newFile = !descriptor || descriptor.url !== media.url;
  descriptor = media;
  if (newFile) {
    seeking = true;
    player.src = media.url;
    player.load();
  } else position();
}
function stop() {
  playing = false;
  playUntil = null;
  player.pause();
  $("play").textContent = "Play";
}
function seek(f) {
  stop();
  if ($("view").value === "clip") {
    const clip = project.clips?.find(c => c.id === $("clip-choice").value);
    if (clip && (f < clip.start || f >= clip.end)) {
      $("view").value = "timeline";
      drawClipOutput();
    }
  }
  display(f);
}
player.addEventListener("loadedmetadata", position);
player.addEventListener("seeked", () => {
  seeking = false;
  if (playing) player.play().catch(() => stop());
});
player.addEventListener("error", () => {
  stop();
  tell("This preview could not be opened. Reload the current timeline.", true);
});
function tick() {
  if (!playing || !descriptor) return;
  if (!seeking && !player.seeking && !player.paused) {
    const f = Math.floor((player.currentTime - descriptor.offset) * fps + 0.0001) + descriptor.lo;
    if (playUntil !== null && f >= playUntil) { seek(playUntil-1); return; }
    if (f >= total()) {
      stop();
      showFrame(total() - 1);
      return;
    }
    if (f >= descriptor.hi || mediaFor(clamp(f, 0, total() - 1)).url !== descriptor.url) display(f);
    else showFrame(f);
  }
  requestAnimationFrame(tick);
}
player.addEventListener("ended", () => {
  if (playUntil !== null && descriptor.hi >= playUntil) { seek(playUntil-1); return; }
  if (playing && descriptor.hi < total()) {
    display(descriptor.hi);
  } else stop();
});
$("play").onclick = () => {
  if (playing) {
    stop();
    return;
  }
  const clip = $("view").value === "clip" ? project.clips?.find(c => c.id === $("clip-choice").value) : null;
  if (clip && (frame < clip.start || frame >= clip.end - 1)) seek(clip.start);
  else if (frame >= total() - 1) seek(0);
  $("clip-player").pause();
  playing = true;
  if (clip) playUntil = clip.end;
  $("play").textContent = "Pause";
  if (!seeking)
    player.play().catch((e) => {
      stop();
      tell(e.message, true);
    });
  requestAnimationFrame(tick);
};
$("prev").onclick = () => seek(frame - 1);
$("next").onclick = () => seek(frame + 1);
$("scrub").oninput = () => seek(Number($("scrub").value));
$("view").onchange = () => {
  drawClipOutput();
  const clip = $("view").value === "clip" ? project.clips?.find(c => c.id === $("clip-choice").value) : null;
  seek(clip ? clamp(frame, clip.start, clip.end - 1) : frame);
};
new ResizeObserver(resize).observe($("screen"));
function bounds() {
  persist();
  drawUI();
}
$("mark-in").onclick = () => {
  start = frame;
  if (end <= start) end = start + 1;
  bounds();
};
$("one-frame").onclick = () => { start = frame; end = frame + 1; bounds(); };
$("all-frames").onclick = () => { start = 0; end = total(); bounds(); };
$("mark-out").onclick = () => {
  end = frame + 1;
  if (start >= end) start = end - 1;
  bounds();
};
for (const id of ["in", "out", "in-frame", "out-frame"])
  $(id).oninput = () => {
    const n = Number($(id).value);
    if ($(id).value === "" || !Number.isFinite(n)) return;
    if (id === "in-frame") start = clamp(Math.round(n) - 1, 0, total() - 1);
    else if (id === "out-frame") end = clamp(Math.round(n), 1, total());
    else if (id === "in") start = clamp(Math.round(n * fps), 0, total() - 1);
    else end = clamp(Math.round(n * fps), 1, total());
    bounds();
  };
function remember() {
  historyMarks.push({ i: selected, keys: copy(person().keys) });
  if (historyMarks.length > 50) historyMarks.shift();
}
function keyAt(create = false) {
  let k = person().keys.find((k) => k.frame === frame);
  if (!k && create) {
    k = { frame, positive: [], negative: [], strokes: [], absent: false };
    person().keys.push(k);
  }
  return k;
}
function xy(e) {
  const r = canvas.getBoundingClientRect();
  return [clamp((e.clientX - r.left) / r.width, 0, 1), clamp((e.clientY - r.top) / r.height, 0, 1)].map(
    (v) => Math.round(v * 10000) / 10000,
  );
}
canvas.onpointerdown = (e) => {
  if (busy || !project || e.button !== 0) return;
  if (frame < start || frame >= end) {
    tell("Move inside the marked range to correct this frame.", true);
    return;
  }
  if (seeking || player.seeking || player.readyState < 2) {
    tell("Wait for the selected frame to load.");
    return;
  }
  stop();
  remember();
  const k = keyAt(true);
  k.absent = false;
  if (tool === "paint" || tool === "erase") {
    stroke = { include: tool === "paint", radius: Number($("size").value) / 100, path: [xy(e)] };
    canvas.setPointerCapture(e.pointerId);
    drawMarks();
  } else {
    k[tool].push(xy(e));
    changed();
  }
};
canvas.onpointermove = (e) => {
  if (!stroke || stroke.path.length >= 1024) return;
  const p = xy(e),
    last = stroke.path.at(-1);
  if (Math.hypot(p[0] - last[0], p[1] - last[1]) > 0.0015) {
    stroke.path.push(p);
    drawMarks();
  }
};
canvas.onpointerup = () => {
  if (stroke) {
    keyAt(true).strokes.push(stroke);
    stroke = null;
    changed();
  }
};
canvas.onpointercancel = () => {
  if (stroke) {
    stroke = null;
    const snapshot = historyMarks.pop();
    person().keys = snapshot.keys;
    drawUI();
  }
};
for (const b of document.querySelectorAll("[data-tool]"))
  b.onclick = () => {
    tool = b.dataset.tool;
    drawUI();
  };
$("undo-mark").onclick = () => {
  const m = historyMarks.pop();
  if (m) {
    selected = m.i;
    person().keys = m.keys;
    changed();
  }
};
$("clear-key").onclick = () => {
  remember();
  person().keys = person().keys.filter((k) => k.frame !== frame);
  changed();
};
$("absent").onclick = () => {
  remember();
  const k = keyAt(true);
  Object.assign(k, { absent: true, positive: [], negative: [], strokes: [] });
  changed();
};
function addTarget(object) {
  const p = makePerson(people.length);
  if (object) {
    p.subject = "object";
    p.target_type = "object";
    p.prompt = "Replace the selected object in <Video 1> with the object in <Picture 1>. Match its position, scale and movement.";
  }
  p.color = colors.find((c) => !people.some((o) => o.color === c)) || p.color;
  people.push(p);
  selected = people.length - 1;
  historyMarks = [];
  changed();
}
$("add").onclick = () => addTarget(false);
$("add-object").onclick = () => addTarget(true);
$("remove").onclick = () => {
  people.splice(selected, 1);
  selected = Math.min(selected, people.length - 1);
  historyMarks = [];
  changed();
};
$("role").onchange = () => {
  person().role = $("role").value;
  changed();
};
$("person-prompt").oninput = () => {
  const value = $("person-prompt").value.trim();
  if (value) person().prompt = value;
  else delete person().prompt;
  persist();
};
$("mask-method").onchange = () => {
  if ($("mask-method").value === "frames") {
    if (person().keys.some(k => k.positive.length || k.negative.length)) {
      tell("Clear the include and exclude points before switching this person to brush-only masks.", true);
      drawUI();
      return;
    }
    person().frame_only = true;
  } else delete person().frame_only;
  changed();
};
$("mask-subject").onchange = () => {
  const value = $("mask-subject").value.trim();
  if (!value || value === "person") delete person().subject;
  else person().subject = value;
  changed();
};
$("color").oninput = () => {
  person().color = $("color").value;
  changed();
};
$("neg-color").oninput = () => {
  person().negative_color = $("neg-color").value;
  changed();
};
$("grow").onchange = () => {
  person().grow = clamp(Math.round(Number($("grow").value) || 0), 0, 256);
  changed();
};
$("use-original").onchange = () => {
  person().use_original = $("use-original").checked;
  if (person().use_original) delete person().prior_mask;
  changed();
};
$("saved-mask").onchange = () => {
  const [token, layer] = $("saved-mask").value.split("/");
  const edit = [project.mask, project.candidate, ...project.edits, ...(project.starting_masks || [])].find(e => e?.token === token);
  if (edit) {
    person().prior_mask = {token, layer: Number(layer), start: edit.start};
    person().use_original = false;
    person().grow = 0;
  } else delete person().prior_mask;
  changed();
};
$("touch-up").onclick = () => {
  const p = person(), m = project.mask;
  p.prior_mask = {token: m.token, layer: selected, start: m.start};
  p.use_original = false;
  p.frame_only = true;
  p.grow = 0;
  p.keys = p.keys.filter(k => k.frame < start || k.frame >= end);
  historyMarks = [];
  $("view").value = "masks";
  seek(clamp(frame, start, end - 1));
  changed();
  tell("Paint or erase on the selected frame. Other frames keep this tracked mask. Preview masks to check the correction.");
};
function setPhotos(p, names) {
  p.reference = names[0] || null;
  if (names.length > 1) p.extra_references = names.slice(1);
  else delete p.extra_references;
}
$("ref-file").onchange = async (e) => {
  const files = Array.from(e.target.files);
  if (!files.length) return;
  const p = person();
  const supporting = p.extra_references || [];
  if (Number(Boolean(p.reference)) + supporting.length + files.length > 9) {
    tell("Each person can use up to nine photos. Remove a photo or choose fewer files.", true);
    e.target.value = "";
    return;
  }
  busy = true;
  drawUI();
  try {
    for (const file of files) {
      const r = await fetch("/upload/image?filename=" + encodeURIComponent(file.name), {
        method: "POST",
        body: file,
      });
      if (!r.ok) throw Error(await r.text());
      const rec = await r.json();
      // The source editor can receive supporting photos before the main reference.
      if (p.reference) setPhotos(p, [...photos(p), rec.name]);
      else p.reference = rec.name;
      uploadedNames[rec.name] = rec.original_name;
    }
    tell("Reference selected for person " + (people.indexOf(p) + 1) + ".");
  } catch (err) {
    tell(err.message, true);
  } finally {
    busy = false;
    e.target.value = "";
    persist();
    drawUI();
  }
};
async function refresh() {
  project = await api(prefix());
  drawUI();
}
async function watch(id) {
  jobId = id;
  busy = true;
  $("cancel").hidden = false;
  $("progress").hidden = false;
  drawUI();
  try {
    while (true) {
      const j = await api("/jobs/" + id);
      $("progress").value = j.percent;
      tell(j.phase + " · " + j.percent + "%");
      if (j.state === "failed") throw Error(j.error);
      if (j.state === "cancelled") {
        tell("Repair cancelled.");
        break;
      }
      if (j.state === "complete") {
        await refresh();
        if (j.action === "generate") {
          if (j.placed_sequence) {
            location.assign("/cut?base=" + encodeURIComponent(j.placed_sequence) + "&placed=" + encodeURIComponent(j.id));
            return;
          }
          const placed = project.edits.find(e => e.id === j.id);
          const c = placed || project.candidate;
          $("clip-choice").value = j.id;
          $("view").value = "clip";
          drawClipOutput();
          seek(c?.start ?? frame);
          persist();
          tell(j.placement_message || (placed ? "Generated range ready with " + c.spec.people.filter(p => p.role !== "protect").length +
            " targets. Playing and downloading this view uses only the generated range."
            : "Your clip is ready. Apply it to the timeline to see it in context."), Boolean(j.placement_message));
        } else if (j.action === "masks") {
          $("view").value = "masks";
          seek(clamp(frame, project.mask.start, project.mask.end - 1));
          tell("Corrected masks are ready. Scrub or play the marked range.");
        } else {
          $("view").value = "original";
          seek(frame);
          tell("Original swap mask is ready across the full timeline.");
        }
        break;
      }
      await new Promise((resolve) => setTimeout(resolve, 900));
    }
  } catch (err) {
    tell(err.message, true);
  } finally {
    jobId = null;
    busy = false;
    $("cancel").hidden = true;
    $("progress").hidden = true;
    drawUI();
  }
}
async function submit(action) {
  if (busy) return;
  busy = true;
  stop();
  drawUI();
  tell("Queuing " + (action === "generate" ? "repair" : "mask preview") + "…");
  try {
    const data = await api(prefix() + "/" + action, { revision: project.revision, ...scope() });
    await watch(data.id);
  } catch (err) {
    tell(err.message, true);
  } finally {
    busy = false;
    drawUI();
  }
}
$("track").onclick = () => submit("masks");
$("generate").onclick = () => submit("generate");
$("original-mask").onclick = () => {
  if (project.original_mask) {
    $("view").value = "original";
    seek(frame);
  } else submit("inspect");
};
$("cancel").onclick = async () => {
  if (jobId)
    try {
      await api("/jobs/" + jobId + "/cancel", {});
    } catch (err) {
      tell(err.message, true);
    }
};
$("preview").onclick = () => {
  $("view").value = "review";
  seek(project.candidate.review_start);
  $("play").click();
  playUntil = project.candidate.review_end;
};
async function edit(action) {
  if (busy) return;
  busy = true;
  stop();
  drawUI();
  tell(action === "accept" ? "Placing the repair on the full timeline…" : "Restoring the previous edit…");
  try {
    const old = project.candidate;
    project = await api(prefix() + "/" + action, { revision: project.revision, id: old?.id });
    if (action === "undo" && project.candidate) setSpec(project.candidate.spec);
    $("view").value = "timeline";
    seek(action === "accept" ? old.start : frame);
    persist();
    tell(action === "accept" ? "Clip applied. The full timeline is ready to play or export." : "Last edit undone.");
  } catch (err) {
    tell(err.message, true);
  } finally {
    busy = false;
    drawUI();
  }
}
$("accept").onclick = () => edit("accept");
$("undo").onclick = () => edit("undo");
$("place-range").onclick = async () => {
  if(busy) return;
  const parent = project.base.parent_edit.name;
  const url = "/sequences/"+encodeURIComponent(parent);
  busy = true; drawUI();
  try {
    const sequence = await api(url);
    await api(url+"/place", {version:sequence.version,revision:sequence.revision,child:baseName,child_revision:project.revision});
    location.assign("/cut?base="+encodeURIComponent(parent));
  } catch(err) { tell(err.message,true); }
  finally { busy = false; drawUI(); }
};
document.addEventListener("keydown", (e) => {
  if (!project || e.target.closest("input,select,button,textarea,a,video")) return;
  if (e.code === "Space") {
    e.preventDefault();
    $("play").click();
  }
  if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
    e.preventDefault();
    seek(frame + (e.key === "ArrowRight" ? 1 : -1));
  }
  if (!busy && !e.ctrlKey && !e.metaKey && !e.altKey && ["i", "o"].includes(e.key.toLowerCase())) {
    e.preventDefault();
    $(e.key.toLowerCase() === "i" ? "mark-in" : "mark-out").click();
  }
});
async function latestProject() {
  let offset = 0;
  while (true) {
    const {items, more} = await api("/library?offset=" + offset);
    const item = items.find(entry => !entry.kind || (entry.project && entry.project_available !== false));
    if (item) return item.project || item.name;
    if (!more || !items.length) break;
    offset += items.length;
  }
  const projects = await api("/studio/projects");
  return projects[0]?.name;
}

async function init() {
  if (!baseName) {
    baseName = await latestProject();
    if (!baseName) {
      $("loading").textContent = "Choose a source video and open the character and mask editor, or open a swap from History.";
      return;
    }
    history.replaceState(null, "", "/repair?base=" + encodeURIComponent(baseName));
  }
  project = await api(prefix());
  $("base-name").textContent = project.base.source.original_name;
  if (project.base.source_project) {
    document.title = "Multi-person swap · Xync Swap";
    document.querySelector("h1").textContent = "Multi-person swap";
    $("accept").textContent = "Place on timeline";
    $("view").querySelector('[value="timeline"]').textContent = "Full swap timeline";
    $("view").querySelector('[value="review"]').textContent = "Generated preview";
    $("undo").previousElementSibling.textContent = "Accepted generations";
    $("undo").textContent = "Undo last generation";
    $("track").textContent = "Preview masks";
    if (!project.edits.length && !project.candidate) tell("Select each person above, click them in the picture and choose their reference photo.");
  }
  $("cut-editor").hidden = false;
  $("cut-editor").href = "/cut?base=" + encodeURIComponent(baseName);
  if(project.base.parent_edit) {
    document.querySelector("h1").textContent = "Mask sequence range";
    $("cut-editor").href = "/cut?base=" + encodeURIComponent(project.base.parent_edit.name);
    $("cut-editor").textContent = "Back to parent sequence";
    $("accept").textContent = "Accept range edit";
  }
  $("editor").hidden=false;
  $("loading").hidden=true;
  $("export").hidden=false;
  $("total").textContent = seconds(total()) + " s · 24 fps";
  $("scrub").max = total() - 1;
  end = total();
  people = [makePerson(0)];
  let stored;
  try {
    stored = JSON.parse(localStorage.getItem(storeKey()) || "null");
  } catch {}
  const initial =
    stored?.revision === project.revision ? stored : project.candidate?.spec || project.mask?.spec;
  if (initial && Array.isArray(initial.people) && initial.people.length) {
    setSpec(initial);
    selected = clamp(initial.selected || 0, 0, people.length - 1);
  }
  drawUI();
  resize();
  const clip = !project.active && project.clips?.find(c => c.id === $("clip-choice").value);
  if (clip) {
    $("view").value = "clip";
    drawClipOutput();
  }
  seek(clip?.start ?? 0);
  if (project.active) watch(project.active);
}
init().catch((err) => { $("loading").hidden=false; $("loading").textContent=err.message; });
checkEngine();
