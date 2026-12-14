"use strict";

const pointDialog = $("point-dialog");
const pointVideo = $("point-video");
const pointFrame = $("point-frame");
const pointStage = $("point-stage");
let draftPoint = null;
let pickerRange;

function sourcePlayhead() {
  if (mode === "mask" && masks.length) return clipRange().start + masks[maskSlot].frame / 24;
  if (mode === "result" || mode === "compare") return (result?.settings?.clip_start || 0) + resultPlayer.currentTime;
  return sourcePlayer.currentTime || 0;
}

for (const [id, field] of [["mark-start", "clip_start"], ["mark-end", "clip_end"]]) {
  $(id).onclick = () => {
    if (!source) return;
    $(field).value = Math.min(source.duration, Math.round(sourcePlayhead() * 1000) / 1000);
    $(field).dispatchEvent(new Event("input", {bubbles: true}));
  };
}

function wantedTime() {
  return Math.min(pickerRange.start + (Number(pointFrame.value) + .5) / 24, source.duration - .00001);
}

function refreshPoint() {
  const ready = pointVideo.readyState >= 2 && !pointVideo.seeking && Math.abs(pointVideo.currentTime - wantedTime()) < .005;
  const active = draftPoint?.anchor_frame === Number(pointFrame.value);
  pointStage.disabled = !ready;
  $("point-apply").disabled = !active || !ready;
  const marker = $("point-marker");
  marker.hidden = !active || !ready;
  if (active) {
    marker.style.left = draftPoint.point_x * 100 + "%";
    marker.style.top = draftPoint.point_y * 100 + "%";
  }
}

function seekPoint() {
  if (!pointDialog.open) return;
  const time = pickerRange.start + Number(pointFrame.value) / 24;
  $("point-time").textContent = formatSeconds(time);
  if (pointVideo.readyState >= 1) pointVideo.currentTime = wantedTime();
  refreshPoint();
}

$("pick-point").onclick = () => {
  pickerRange = clipRange();
  if (!pickerRange.valid) return;
  const frame = Math.round((sourcePlayhead() - pickerRange.start) * 24);
  draftPoint = targetPoint && {...targetPoint};
  pointFrame.max = pickerRange.frames - 1;
  pointFrame.value = draftPoint?.anchor_frame ?? Math.max(0, Math.min(Number(pointFrame.max), frame));
  const [w, h] = canvasSize(source, settings().resolution);
  pointStage.style.aspectRatio = w + " / " + h;
  pointStage.style.width = "min(100%, " + (52 * w / h) + "dvh)";
  sourcePlayer.pause();
  resultPlayer.pause();
  pointDialog.showModal();
  setMedia(pointVideo, source.url);
  seekPoint();
};

pointVideo.addEventListener("loadedmetadata", seekPoint);
for (const event of ["loadeddata", "seeking", "seeked"]) {
  pointVideo.addEventListener(event, () => { if (pointDialog.open) refreshPoint(); });
}
pointFrame.addEventListener("input", () => { draftPoint = null; seekPoint(); });
pointStage.addEventListener("click", event => {
  const rect = pointStage.getBoundingClientRect();
  const x = event.detail ? (event.clientX - rect.left) / rect.width : draftPoint?.point_x ?? .5;
  const y = event.detail ? (event.clientY - rect.top) / rect.height : draftPoint?.point_y ?? .5;
  draftPoint = {anchor_frame: Number(pointFrame.value), point_x: Math.max(0, Math.min(1, x)), point_y: Math.max(0, Math.min(1, y))};
  refreshPoint();
});
pointStage.addEventListener("keydown", event => {
  const delta = {ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1]}[event.key];
  if (!delta) return;
  event.preventDefault();
  draftPoint = {anchor_frame: Number(pointFrame.value),
    point_x: Math.max(0, Math.min(1, (draftPoint?.point_x ?? .5) + delta[0] * .01)),
    point_y: Math.max(0, Math.min(1, (draftPoint?.point_y ?? .5) + delta[1] * .01))};
  refreshPoint();
});
$("point-apply").onclick = () => {
  if ($("point-apply").disabled) return;
  targetPoint = draftPoint;
  pointDialog.close();
  updateSettings();
};
$("point-cancel").onclick = () => pointDialog.close();
pointDialog.addEventListener("close", () => { pointVideo.pause(); setMedia(pointVideo, null); });
