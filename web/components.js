/*
  Xync-image-upscale reusable UI components.

  Loaded before studio.js. Everything lives on window.UI:
    UI.icon(name)                    -> <svg> from the shared icon set
    UI.el(tag, props, ...children)   -> element builder (class, text, attrs, dataset, style, on*)
    UI.button({label, icon, variant, title, pressed, onClick})
    UI.confirm(container, {message, confirmLabel, cancelLabel, danger, popover}) -> Promise<boolean>
    UI.historyTile(item, {current, fresh, index, onOpen, onDelete})
    UI.store.get(key, fallback) / UI.store.set(key, value)   -> localStorage under "xync.*"
    UI.modal({title, wide, onClose}) -> {body, close}
    UI.stat(label, value, sub)       -> headline number tile

  In HTML, write <i data-icon="name"></i> and it is replaced with that icon on load.
*/
(() => {
  const SVG = "http://www.w3.org/2000/svg";

  // One place for every icon (24×24, stroked with currentColor).
  const ICONS = {
    x: [["path", {d: "M6 6l12 12M18 6 6 18"}]],
    plus: [["path", {d: "M12 5v14M5 12h14"}]],
    grid: [["rect", {x: 3, y: 3, width: 7, height: 7, rx: 1.5}], ["rect", {x: 14, y: 3, width: 7, height: 7, rx: 1.5}],
           ["rect", {x: 3, y: 14, width: 7, height: 7, rx: 1.5}], ["rect", {x: 14, y: 14, width: 7, height: 7, rx: 1.5}]],
    upload: [["path", {d: "M12 16V4m0 0-5 5m5-5 5 5M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"}]],
    download: [["path", {d: "M12 4v12m0 0-5-5m5 5 5-5M4 20h16"}]],
    arrows: [["path", {d: "m9 6-6 6 6 6M15 6l6 6-6 6"}]],
    search: [["circle", {cx: 10.5, cy: 10.5, r: 6.5}], ["path", {d: "m20 20-4.8-4.8"}]],
    scissors: [["circle", {cx: 6, cy: 6, r: 3}], ["circle", {cx: 6, cy: 18, r: 3}],
               ["path", {d: "M20 4 8.1 15.9M14.5 14.5 20 20M8.1 8.1 12 12"}]],
    chart: [["path", {d: "M4 20V10M10 20V4M16 20v-7M22 20H2"}]],
    power: [["path", {d: "M12 3v8M6.3 6.3a8 8 0 1 0 11.4 0"}]],
    refresh: [["path", {d: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"}]],
    trash: [["path", {d: "M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"}]],
  };

  function icon(name) {
    const svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    svg.classList.add("ui-icon", "ui-icon-" + name);
    for (const [tag, attrs] of ICONS[name] || []) {
      const shape = document.createElementNS(SVG, tag);
      for (const [key, value] of Object.entries(attrs)) shape.setAttribute(key, value);
      svg.append(shape);
    }
    return svg;
  }

  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value == null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key === "style") for (const [prop, v] of Object.entries(value)) node.style.setProperty(prop, v);
      else if (key.startsWith("on")) node.addEventListener(key.slice(2).toLowerCase(), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    node.append(...children.flat().filter((child) => child != null && child !== false));
    return node;
  }

  // variant: "" | "ghost" | "accent" | "danger" | "icon"
  function button({label, icon: iconName, variant = "", title, pressed, onClick, ...rest} = {}) {
    const classes = ["btn", ...variant.split(" ").filter(Boolean).map((v) => "btn--" + v)];
    return el("button", {
      type: "button", class: classes.join(" "), title, "aria-label": !label ? title : null,
      "aria-pressed": pressed == null ? null : String(pressed), onClick, ...rest,
    }, iconName ? icon(iconName) : null, label ? el("span", {text: label}) : null);
  }

  // Inline Yes/No overlay inside `container`. Resolves true on Yes, false on No, Esc or outside click.
  // popover: true draws it as a small panel below `container` instead of covering it.
  function confirm(container, {message, confirmLabel = "Yes", cancelLabel = "No", danger = false, popover = false} = {}) {
    container.querySelector(":scope > .confirm")?.remove();
    return new Promise((resolve) => {
      const done = (answer) => {
        document.removeEventListener("pointerdown", outside, true);
        box.remove();
        resolve(answer);
      };
      const outside = (event) => { if (!box.contains(event.target)) done(false); };
      const no = button({label: cancelLabel, variant: "ghost", onClick: (e) => { e.stopPropagation(); done(false); }});
      const yes = button({label: confirmLabel, variant: danger ? "danger" : "accent", onClick: (e) => { e.stopPropagation(); done(true); }});
      const box = el("div", {class: "confirm" + (popover ? " confirm--popover" : ""), role: "alertdialog", "aria-label": message,
        onKeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); done(false); } }},
        el("p", {text: message}), el("div", {class: "confirm-actions"}, no, yes));
      container.append(box);
      no.focus({preventScroll: true});
      setTimeout(() => document.addEventListener("pointerdown", outside, true));
    });
  }

  function historyTile(item, {current = false, fresh = false, index = 0, onOpen, onDelete} = {}) {
    const edit = {retouched: "Retouched", restored: "Restored", colorized: "Colorized", deblurred: "Deblurred"}[item.kind];
    const open = el("button", {
      type: "button", class: "history-item" + (current ? " current" : "") + (fresh ? " fresh" : ""),
      dataset: {name: item.name},
      title: `${item.source_name || item.name}\n${item.width} × ${item.height}`
        + (item.deblur_order ? "\nDeblur " + item.deblur_order + " upscale" : "") + (item.notes ? "\n" + item.notes : ""),
      "aria-label": `Open ${edit ? edit + " copy of " : ""}${item.source_name || item.name}, ${item.width} by ${item.height}`,
      onClick: () => onOpen?.(item),
    },
      // Native lazy loading: thumbnails are only fetched as the tile scrolls near view.
      item.thumbnail
        ? el("img", {src: `/library/${encodeURIComponent(item.name)}/thumbnail`, alt: "", loading: "lazy", decoding: "async",
            onLoad: (e) => e.target.classList.add("loaded"), onError: (e) => e.target.remove()})
        : el("span", {class: "big", text: `${item.width}×${item.height}`}),
      edit || item.factor ? el("span", {class: "badge", text: edit || item.factor + "×"}) : null,
      item.cutout ? el("span", {class: "badge badge-cut", title: "Has a background-removed copy"}, icon("scissors")) : null);
    const remove = button({icon: "trash", variant: "icon danger", title: "Delete permanently",
      class: "btn btn--icon btn--danger history-delete", onClick: (e) => { e.stopPropagation(); onDelete?.(item, li); }});
    const li = el("li", {style: {"--d": (index * 0.04).toFixed(2) + "s"}},
      el("div", {class: "history-frame"}, open, remove),
      el("span", {class: "history-cap", text: `${item.width} × ${item.height}`}));
    return li;
  }

  function hydrateIcons(root = document) {
    for (const placeholder of root.querySelectorAll("i[data-icon]")) {
      const svg = icon(placeholder.dataset.icon);
      for (const cls of placeholder.classList) svg.classList.add(cls);
      placeholder.replaceWith(svg);
    }
  }

  // localStorage with JSON and safe fallbacks (private mode, full quota, or corrupt data never break the app).
  const store = {
    get(key, fallback = null) {
      try {
        const raw = localStorage.getItem("xync." + key);
        return raw == null ? fallback : JSON.parse(raw);
      } catch {
        return fallback;
      }
    },
    set(key, value) {
      try { localStorage.setItem("xync." + key, JSON.stringify(value)); } catch { /* storage unavailable */ }
    },
  };

  // Centered dialog. Closes on Esc, the close button, or a click outside. Returns {body, close}.
  function modal({title, wide = false, onClose} = {}) {
    const body = el("div", {class: "modal-body"});
    const close = () => {
      document.removeEventListener("keydown", onKey);
      backdrop.remove();
      onClose?.();
    };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    const dialog = el("div", {class: "modal" + (wide ? " modal--wide" : ""), role: "dialog", "aria-modal": "true", "aria-label": title},
      el("header", {class: "modal-head"}, el("h2", {text: title}),
        button({icon: "x", variant: "ghost icon", title: "Close", onClick: close})),
      body);
    const backdrop = el("div", {class: "modal-backdrop", onPointerdown: (e) => { if (e.target === backdrop) close(); }}, dialog);
    document.addEventListener("keydown", onKey);
    document.body.append(backdrop);
    dialog.querySelector("button").focus({preventScroll: true});
    return {body, close};
  }

  // Headline number with a label (and optional sub-line).
  function stat(label, value, sub) {
    return el("div", {class: "stat"}, el("span", {class: "stat-label", text: label}),
      el("strong", {class: "stat-value", text: value ?? "—"}), sub ? el("span", {class: "stat-sub", text: sub}) : null);
  }

  window.UI = {icon, el, button, confirm, historyTile, hydrateIcons, store, modal, stat};
  hydrateIcons();
})();
