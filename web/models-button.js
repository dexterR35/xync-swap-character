/*
  Xync "Download models" button. Shared by every Xync app (identical copy in each).

    <span data-xync-models></span>                 mounts automatically on page load
                                                   (data-status, data-start, data-adapter="camera")
    XyncModels.mount({slot, statusUrl, startUrl, adapt})   or mount by hand (e.g. with an adapter)

  slot      element the button goes into (e.g. the header)
  statusUrl GET  -> model status JSON
  startUrl  POST -> start downloading missing models
  adapt     optional function turning the app's status JSON into
            {state: "idle"|"downloading"|"done"|"error", missing, missing_bytes, done, total, file, message}
*/
(() => {
  // Styles live in models-button.css next to this script (a <link>, so strict CSP pages allow it).
  const stylesheet = (document.currentScript?.src || "").replace(/models-button\.js(\?.*)?$/, "models-button.css");
  const icons = {
    down: '<path d="M12 4v12m0 0-5-5m5 5 5-5M4 20h16"/>',
    ok: '<path d="m5 12 5 5 9-10"/>',
    warn: '<path d="M12 8v5m0 3.5v.5M10.3 3.9 2.6 17.3A2 2 0 0 0 4.3 20h15.4a2 2 0 0 0 1.7-2.7L13.7 3.9a2 2 0 0 0-3.4 0Z"/>',
  };
  const gb = (bytes) => (bytes / 1e9).toFixed(bytes >= 1e10 ? 0 : 1) + " GB";

  function mount({slot, statusUrl = "/models", startUrl = "/models/download", adapt}) {
    adapt ||= (s) => s;
    if (!slot) return;
    if (stylesheet && !document.getElementById("xync-models-css")) {
      const link = document.createElement("link");
      link.id = "xync-models-css";
      link.rel = "stylesheet";
      link.href = stylesheet;
      document.head.append(link);
    }
    const button = document.createElement("button");
    button.type = "button";
    button.className = "xync-models";
    button.hidden = true;
    const bar = document.createElement("span");
    bar.className = "xync-models-bar";
    slot.append(button);
    let timer;

    function render(s) {
      button.hidden = false;
      button.className = "xync-models";
      button.disabled = false;
      let icon = "ok", label = "Models", title = "All models are installed. Click to check again.";
      if (s.state === "downloading") {
        const pct = s.total ? Math.min(99, Math.floor(s.done / s.total * 100)) : null;
        icon = "down";
        label = s.message && s.message.startsWith("Checking") ? s.message : `Downloading${pct == null ? "…" : ` ${pct}%`}`;
        title = s.file ? `Downloading ${s.file}` : "Downloading models";
        button.classList.add("xync-models--busy");
        button.disabled = true;
        bar.style.width = (pct || 0) + "%";
      } else if (s.state === "error") {
        icon = "warn";
        label = "Retry download";
        title = s.message || "The download failed.";
        button.classList.add("xync-models--error");
      } else if (s.missing) {
        icon = "down";
        label = `Download models${s.missing_bytes ? " · " + gb(s.missing_bytes) : ""}`;
        title = `${s.missing} model file${s.missing === 1 ? "" : "s"} missing`;
        button.classList.add("xync-models--missing");
      }
      button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${icons[icon]}</svg><span></span>`;
      button.lastChild.textContent = label;
      button.title = title;
      if (s.state === "downloading") button.append(bar);
    }

    async function refresh() {
      clearTimeout(timer);
      try {
        const response = await fetch(statusUrl, {cache: "no-store"});
        if (!response.ok) throw new Error();
        const s = adapt(await response.json());
        render(s);
        timer = setTimeout(refresh, s.state === "downloading" ? 1500 : 30000);
      } catch {
        button.hidden = true;  // older server without the models route
        timer = setTimeout(refresh, 30000);
      }
    }

    button.addEventListener("click", async () => {
      if (!button.classList.contains("xync-models--missing") && !button.classList.contains("xync-models--error")) {
        refresh();
        return;
      }
      button.disabled = true;
      try {
        await fetch(startUrl, {method: "POST"});
      } finally {
        refresh();
      }
    });
    refresh();
  }

  // Adapters for apps whose status JSON has a different shape (data-adapter="name").
  const adapters = {
    camera: (s) => ({
      state: s.downloading ? "downloading" : s.download_error ? "error" : "idle",
      missing: (s.model_names || []).length, missing_bytes: s.download_bytes || 0, done: 0, total: 0,
      file: (s.download_message || "").replace(/^(Downloading|Verified) /, "").split(" (")[0],
      message: s.download_error ? "The download failed. See models.log." : "",
    }),
  };

  window.XyncModels = {mount, adapters};

  // Auto-mount: <span data-xync-models></span> (optional data-status / data-start URLs).
  const auto = () => document.querySelectorAll("[data-xync-models]").forEach((slot) =>
    mount({slot, statusUrl: slot.dataset.status || "/models", startUrl: slot.dataset.start || "/models/download",
           adapt: adapters[slot.dataset.adapter]}));
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", auto);
  else auto();
})();
