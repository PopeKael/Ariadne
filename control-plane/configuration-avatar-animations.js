// Three optional slots per state. Only changed states are submitted.
async function collectAnimationChanges() {
  const changes = {};
  for (const [slotKey] of pendingAnimations) {
    const [state] = slotKey.split(":");
    if (changes[state]) continue;
    const row = currentAvatar.pack.states.find(item => item.key === state);
    changes[state] = await Promise.all(row.animation_slots.map(async (saved, index) => {
      const key = state + ":" + index;
      if (!pendingAnimations.has(key)) return saved.filename ? {saved: saved.filename} : null;
      const selected = pendingAnimations.get(key);
      return selected ? {filename: selected.file.name, content_base64: await readPendingImage(selected.file)} : null;
    }));
  }
  return changes;
}

function renderPack(pack) {
  document.querySelector("#pack-summary").textContent = `${pack.detail} · ${pack.directory}`;
  document.querySelector("#pack-badge").textContent = pack.state.toUpperCase();
  setDirectoryStatus(pack);
  const grid = document.querySelector("#avatar-states-grid");
  const expanded = new Set([...grid.querySelectorAll("details[open]")].map(node => node.dataset.state));
  grid.replaceChildren();
  const el = (tag, cls, text = "") => {
    const node = document.createElement(tag);
    node.className = cls; node.textContent = text;
    return node;
  };
  for (const item of pack.states || []) {
    const state = item.key;
    const card = el("article", "avatar-state-card");
    card.append(el("h3", "", friendlyLabel(state)), el("code", "avatar-state-key", state),
      el("code", "avatar-state-file", "Static: " + (item.filename || "None") + " · " + item.state));
    if (pendingImages.has(state)) card.append(el("span", "avatar-state-source pending", "Selected PNG: " + pendingImages.get(state).filename));
    const image = el("img", "avatar-thumb");
    image.alt = friendlyLabel(state);
    image.src = pendingImages.get(state)?.previewUrl || `/api/configuration/avatar/asset?state=${state}`;
    const video = el("video", "avatar-thumb");
    video.loop = true; video.muted = true; video.playsInline = true; video.style.display = "none";
    card.append(image, video);
    const details = el("details", "avatar-animation-slots");
    details.dataset.state = state;
    details.open = expanded.has(state);
    const slots = item.animation_slots || [];
    const count = slots.filter((slot, index) => pendingAnimations.has(state + ":" + index)
      ? pendingAnimations.get(state + ":" + index) : slot.filename).length;
    const savedCount = slots.filter(slot => slot.status === "available").length;
    card.append(el("span", "avatar-state-source", `Saved mode: ${savedCount ? "Animated" : "Static"} · ${savedCount} WebM${savedCount === 1 ? "" : "s"}`));
    details.append(el("summary", "", `Animations · ${count}/3`));
    slots.forEach((saved, index) => {
      const key = state + ":" + index;
      const changed = pendingAnimations.has(key);
      const selected = pendingAnimations.get(key);
      const name = changed ? selected?.file.name : saved.label || saved.filename;
      const row = el("div", "avatar-animation-slot");
      row.append(el("strong", "", `Slot ${index + 1}`),
        el("code", "avatar-state-file", changed ? `Selected: ${name || "Remove"} · Saved: ${saved.label || saved.filename || "Empty"}` : `Saved: ${name || "Empty"}`),
        el("span", "avatar-state-source", changed ? (selected?.saveError || "Save required") : saved.validation));
      const actions = el("div", "avatar-state-buttons");
      const button = (label, fn) => {
        const node = el("button", "avatar-slot-button", label);
        node.type = "button"; node.onclick = fn; actions.append(node);
      };
      button(name ? "Replace" : "Select", () => {
        const input = el("input", "avatar-file-input");
        input.type = "file"; input.accept = ".webm,video/webm";
        input.onchange = () => {
          const file = input.files[0];
          if (!file) return;
          if (!file.name.toLowerCase().endsWith(".webm") || file.size > 64 * 1024 * 1024) {
            setStatus("Choose a WebM no larger than 64 MiB.", "error"); return;
          }
          if (selected) URL.revokeObjectURL(selected.url);
          pendingAnimations.set(key, {file, url: URL.createObjectURL(file)});
          dirty = true; renderPack(currentAvatar.pack);
        };
        row.append(input); input.click();
      });
      button("Play", async () => {
        if (!name) return;
        video.src = selected?.url || `/api/configuration/avatar/asset?state=${state}&animation=1&slot=${index}`;
        video.style.display = "block"; image.style.display = "none";
        try { await video.play(); } catch { video.style.display = "none"; image.style.display = ""; setStatus("Preview failed.", "error"); }
      });
      button("Remove", () => {
        if (selected) URL.revokeObjectURL(selected.url);
        pendingAnimations.set(key, null); dirty = true; renderPack(currentAvatar.pack);
      });
      row.append(actions); details.append(row);
    });
    card.append(details);
    const actions = el("div", "avatar-state-buttons");
    const button = (label, fn, cls = "avatar-preview-button") => {
      const node = el("button", cls, label); node.type = "button"; node.onclick = fn; actions.append(node);
    };
    button("Select PNG", () => {
      const input = el("input", "avatar-file-input"); input.type = "file"; input.accept = ".png,image/png";
      input.onchange = () => selectImage(state, input.files[0]); card.append(input); input.click();
    });
    button("Stop", () => { video.pause(); video.removeAttribute("src"); video.load(); video.style.display = "none"; image.style.display = ""; });
    button("Test", () => {
      if (pendingImages.has(state) || [...pendingAnimations.keys()].some(key => key.startsWith(state + ":"))) {
        setStatus("Save selected assets before testing the companion.", "error"); return;
      }
      return testOne(state);
    }, "avatar-test-button primary-button");
    card.append(actions);
    const live = el("span", "avatar-state-source", "Host playback: inactive");
    live.dataset.playbackState = state; card.append(live); grid.append(card);
  }
  setTestingControls();
}

async function refreshAvatarPlayback() {
  try {
    const {playback} = await avatarJson("/api/configuration/avatar/playback");
    document.querySelectorAll("[data-playback-state]").forEach(node => {
      node.textContent = playback?.state === node.dataset.playbackState
        ? `Host playback: ${playback.mode}${playback.reason ? " · " + playback.reason : ""}`
        : "Host playback: inactive";
    });
  } catch { /* Host may be restarting. */ }
}
setInterval(refreshAvatarPlayback, 1000);
