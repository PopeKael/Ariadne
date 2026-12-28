/* Standalone viewer. The caller supplies a full-resolution source and display metadata. */
(() => {
  "use strict";
  const make = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  };
  class Viewer {
    constructor(host, {source, metadata = {}, errorHint = "", actions = []}) {
      if (!source) throw new TypeError("An image source is required.");
      this.host = host;
      this.source = source;
      this.errorHint = errorHint;
      const title = metadata.title || "Image";
      this.scale = 1; this.x = 0; this.y = 0; this.fitMode = true;
      this.root = make("div", "rv-viewer");
      this.root.tabIndex = 0;
      this.root.setAttribute("aria-label", title + " image viewer");
      this.stage = make("div", "rv-stage");
      this.image = make("img", "rv-image");
      this.image.alt = title; this.image.draggable = false; this.image.hidden = true;
      this.status = make("div", "rv-status", "Loading original image…");
      this.status.setAttribute("role", "status");
      this.stage.append(this.image, this.status);
      this.bar = make("div", "rv-controls");
      const button = (label, action) => {
        const b = make("button", "", label); b.type = "button";
        b.addEventListener("click", action); this.bar.append(b); return b;
      };
      this.fitButton = button("Fit", () => this.fit());
      this.actualButton = button("100%", () => this.zoom(1, 0, 0));
      button("−", () => this.zoom(this.scale / 1.25, 0, 0)).setAttribute("aria-label", "Zoom out");
      button("+", () => this.zoom(this.scale * 1.25, 0, 0)).setAttribute("aria-label", "Zoom in");
      this.fullButton = button("Fullscreen", () => this.fullscreen());
      for (const action of actions) {
        if (typeof action.label === "string" && typeof action.run === "function")
          button(action.label, action.run);
      }
      this.readout = make("span", "rv-readout");
      this.bar.append(this.readout);
      this.root.append(this.stage, this.bar);
      const details = [metadata.title, metadata.description, ...Object.entries(metadata.fields || {})
        .map(([label, value]) => label + ": " + String(value))].filter(Boolean);
      if (details.length) this.root.append(make("div", "rv-metadata", details.join(" · ")));
      host.replaceChildren(this.root);
      this.stage.addEventListener("wheel", e => {
        if (!this.image.naturalWidth) return;
        e.preventDefault();
        const r = this.stage.getBoundingClientRect();
        this.zoom(this.scale * Math.exp(-e.deltaY * 0.002),
          e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2);
      }, {passive:false});
      this.stage.addEventListener("pointerdown", e => {
        if (e.button !== 0 || !this.image.naturalWidth) return;
        this.drag = {id:e.pointerId, x:e.clientX, y:e.clientY};
        this.stage.setPointerCapture(e.pointerId); this.stage.classList.add("rv-dragging");
      });
      this.stage.addEventListener("pointermove", e => {
        if (!this.drag || this.drag.id !== e.pointerId) return;
        this.x += e.clientX - this.drag.x; this.y += e.clientY - this.drag.y;
        this.drag.x = e.clientX; this.drag.y = e.clientY; this.paint();
      });
      const end = () => { this.drag = null; this.stage.classList.remove("rv-dragging"); };
      this.stage.addEventListener("pointerup", end);
      this.stage.addEventListener("pointercancel", end);
      this.stage.addEventListener("lostpointercapture", end);
      this.root.addEventListener("keydown", e => {
        if (e.key === "0") this.fit();
        else if (e.key === "1") this.zoom(1, 0, 0);
        else if (e.key === "+" || e.key === "=") this.zoom(this.scale * 1.25, 0, 0);
        else if (e.key === "-") this.zoom(this.scale / 1.25, 0, 0);
        else return;
        e.preventDefault();
      });
      this.resize = new ResizeObserver(() => { if (this.fitMode) this.fit(); else this.paint(); });
      this.resize.observe(this.stage);
      this.load();
    }
    async load() {
      if (this.controller) this.controller.abort();
      this.controller = new AbortController();
      this.status.hidden = false; this.status.textContent = "Loading original image…";
      try {
        let blob;
        if (this.source instanceof Blob) {
          blob = this.source;
        } else {
          const response = await fetch(this.source, {signal:this.controller.signal});
          if (!response.ok) {
            let message = "";
            try { message = (await response.json()).error || ""; } catch (_) {}
            throw Error(message || "Source returned HTTP " + response.status);
          }
          blob = await response.blob();
        }
        if (this.objectURL) URL.revokeObjectURL(this.objectURL);
        this.objectURL = URL.createObjectURL(blob);
        this.image.onload = () => {
          this.image.hidden = false; this.status.hidden = true; this.fit();
        };
        this.image.onerror = () => this.error("The source image could not be decoded.");
        this.image.src = this.objectURL;
      } catch (e) {
        if (e.name !== "AbortError") this.error(e.message);
      }
    }
    error(message) {
      this.status.hidden = false;
      this.status.replaceChildren(make("span", "", "Could not load the image. " + this.errorHint + " " + message + " "));
      const retry = make("button", "", "Retry"); retry.type = "button";
      retry.onclick = () => this.load(); this.status.append(retry);
    }
    fit() {
      const w = this.image.naturalWidth, h = this.image.naturalHeight;
      if (!w || !h) return;
      this.scale = Math.min(1, this.stage.clientWidth / w, this.stage.clientHeight / h) || 1;
      this.x = 0; this.y = 0; this.fitMode = true; this.paint();
    }
    zoom(scale, cx, cy) {
      if (!this.image.naturalWidth) return;
      const next = Math.max(0.01, Math.min(8, scale)), ratio = next / this.scale;
      this.x = cx - (cx - this.x) * ratio;
      this.y = cy - (cy - this.y) * ratio;
      this.scale = next; this.fitMode = false; this.paint();
    }
    paint() {
      const w = this.image.naturalWidth, h = this.image.naturalHeight;
      if (!w || !h) return;
      const mx = Math.max(0, (w * this.scale - this.stage.clientWidth) / 2);
      const my = Math.max(0, (h * this.scale - this.stage.clientHeight) / 2);
      this.x = Math.max(-mx, Math.min(mx, this.x));
      this.y = Math.max(-my, Math.min(my, this.y));
      this.image.style.width = w + "px"; this.image.style.height = h + "px";
      this.image.style.transform = "translate(-50%, -50%) translate(" + this.x + "px," + this.y + "px) scale(" + this.scale + ")";
      this.readout.textContent = Math.round(this.scale * 100) + "% · " + w + " × " + h;
    }
    async fullscreen() {
      try {
        if (document.fullscreenElement === this.root) await document.exitFullscreen();
        else if (this.root.requestFullscreen) await this.root.requestFullscreen();
        else throw Error("Fullscreen is unavailable in this browser.");
      } catch (e) { this.readout.textContent = e.message; }
    }
    destroy() {
      this.controller?.abort(); this.resize.disconnect();
      this.image.onload = this.image.onerror = null;
      if (this.objectURL) URL.revokeObjectURL(this.objectURL);
      this.root.remove();
    }
  }
  function open(options) {
    const previous = document.activeElement;
    const dialog = make("dialog", "rv-dialog");
    const close = make("button", "rv-close", "Close viewer"); close.type = "button";
    const host = make("div", "rv-host"); dialog.append(close, host);
    document.body.append(dialog); dialog.showModal();
    const viewer = new Viewer(host, options);
    close.onclick = () => dialog.close();
    dialog.addEventListener("close", () => {
      viewer.destroy(); dialog.remove(); if (previous?.isConnected) previous.focus();
    }, {once:true});
    return viewer;
  }
  window.ReferenceViewer = {mount:(host, options) => new Viewer(host, options), open};
})();
