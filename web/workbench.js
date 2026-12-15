"use strict";

let supportingNodes = [];
let variantImages = [];
const shelfSources = new Map();
const operationCopy = {
  character: ["Character reference", "Replace a tracked performer using a reference image.", "Swap character"],
  object: ["Object reference", "Track a prop or garment and replace the pixels inside its mask.", "Swap object"],
  motion: ["Subject reference", "Use the full driving clip to guide movement and camera timing.", "Transfer motion"],
};

function versionLabel(item) {
  return item.batch ? "V" + item.batch.version + "/" + item.batch.total + " · " : "";
}

function updateOperation() {
  const operation = $("operation").value;
  const [title, hint, action] = operationCopy[operation];
  const count = Number($("versions").value);
  $("workspace-operation").textContent = $("operation").selectedOptions[0].textContent;
  $("operation-hint").textContent = hint;
  $("reference-title").textContent = title;
  $("target-card").hidden = operation === "motion";
  $("subject").required = operation !== "motion";
  $("builder").hidden = operation === "motion";
  $("multi-start").hidden = operation === "motion";
  $("subject-hint").textContent = operation === "object"
    ? "Describe the visible target, for example “red backpack”." : "Describe the performer, for example “woman in the red jacket”.";
  $("find").textContent = "Preview mask";
  $("run").textContent = count > 1 ? "Generate " + count + " versions" : action;
  $("variants-panel").hidden = count === 1;
  drawVariants();
  drawNodes();
}

function drawVariants() {
  const slots = Number($("versions").value) - 1;
  $("variant-list").replaceChildren(...variantImages.slice(0, slots).map((image, i) =>
    el("button", {type: "button", title: "Remove " + image.original_name, onClick: () => {
      variantImages.splice(i, 1);
      drawVariants();
    }}, el("img", {src: image.poster, alt: ""}), "V" + (i + 2) + " ×")));
}

function uploadReference(file) {
  return request("/upload/image?filename=" + encodeURIComponent(file.name),
    {method: "POST", headers: {"Content-Type": "application/octet-stream"}, body: file});
}

function drawNodes() {
  const primary = el("button", {type: "button", class: "ref-node primary-node", onClick: () => $("image-file").click()},
    reference ? el("img", {src: reference.poster, alt: ""}) : el("b", {text: "+"}),
    el("span", {}, el("small", {text: "Picture 1"}), el("strong", {text: $("reference-title").textContent})));
  const cards = supportingNodes.map((node, i) => {
    const role = el("select", {"aria-label": "Role for picture " + (i + 2), onChange: e => { node.role = e.target.value; }});
    for (const option of $("node-role").options) role.add(new Option(option.value, option.value));
    role.value = node.role;
    return el("div", {class: "ref-node", title: node.label},
      el("img", {src: "/input/" + encodeURIComponent(node.name) + "/poster", alt: node.label}),
      el("span", {}, el("small", {text: "Picture " + (i + 2)}), role),
      el("button", {type: "button", "aria-label": "Remove picture " + (i + 2), text: "×", onClick: () => {
        supportingNodes.splice(i, 1);
        drawNodes();
        controls();
      }}));
  });
  $("node-rail").replaceChildren(primary, ...cards);
}

function updateSourceShelf(items, reset) {
  if (reset) shelfSources.clear();
  for (const {source: clip, project_available} of items) {
    if (project_available === false) continue;
    if (shelfSources.size >= 4) break;
    if (clip?.url && clip.poster) shelfSources.set(clip.name, clip);
  }
  $("recent-sources").hidden = !shelfSources.size;
  $("source-shelf").replaceChildren(...Array.from(shelfSources.values(), clip =>
    el("button", {type: "button", title: clip.original_name, onClick: () => {
      ++uploadCount.video;
      uploading.delete("video");
      clearSelection();
      setResult(null);
      setMasks([]);
      $("clip_start").value = 0;
      $("clip_end").value = "";
      targetPoint = null;
      setSource(clip);
      setMode("source");
      notify();
    }}, el("img", {src: clip.poster, alt: "", loading: "lazy"}), el("span", {text: clip.original_name}))));
}

function setupWorkbench() {
  $("operation").onchange = () => {
    const next = $("operation").value;
    const prompts = engine.prompts || {character: originalPrompt};
    if (!$("prompt").value.trim() || Object.values(prompts).includes($("prompt").value)) {
      $("prompt").value = prompts[next] || originalPrompt;
    }
    if (next === "object" && $("subject").value === "person") $("subject").value = "backpack";
    if (next !== "object" && $("subject").value === "backpack") $("subject").value = "person";
    if (next === "object" && $("expansion_px").value === "64") $("expansion_px").value = 8;
    if (next !== "object" && $("expansion_px").value === "8") $("expansion_px").value = 64;
    setMasks([]);
    updateOperation();
    updateSettings();
  };
  $("versions").onchange = () => { updateOperation(); controls(); };
  $("variant-add").onclick = () => $("variant-file").click();
  $("variant-file").onchange = async e => {
    const files = Array.from(e.target.files);
    e.target.value = "";
    if (!files.length) return;
    if (files.length >= Number($("versions").value)) { notify("Choose one image per additional version.", true); return; }
    uploading.add("variants");
    $("variant-add").disabled = true;
    controls();
    try {
      const images = [];
      for (const file of files) images.push(await uploadReference(file));
      variantImages = images;
      drawVariants();
    } catch (error) { showError(error); }
    finally { uploading.delete("variants"); $("variant-add").disabled = false; controls(); }
  };
  $("add-node").onclick = () => $("node-file").click();
  $("node-file").onchange = async e => {
    const files = Array.from(e.target.files);
    e.target.value = "";
    if (!files.length || uploading.has("nodes")) return;
    if (supportingNodes.length + files.length > 8) { notify("Choose up to eight supporting images.", true); return; }
    const nodes = supportingNodes;
    const role = $("node-role").value;
    uploading.add("nodes");
    controls();
    try {
      for (const file of files) {
        const image = await uploadReference(file);
        if (nodes !== supportingNodes) break;
        nodes.push({name: image.name, label: image.original_name, role});
        drawNodes();
      }
    } catch (error) { showError(error); }
    finally { uploading.delete("nodes"); controls(); }
  };
  updateOperation();
}
