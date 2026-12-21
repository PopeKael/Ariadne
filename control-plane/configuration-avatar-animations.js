// Shared editor for every operational state.
function renderPack(pack) {
  document.querySelector("#pack-summary").textContent = `${pack.detail} · ${pack.directory}`;
  const badge = document.querySelector("#pack-badge");
  badge.textContent = pack.state.toUpperCase();
  setDirectoryStatus(pack);
  const grid = document.querySelector("#avatar-states-grid");
  grid.replaceChildren();
  const element = (tag, cls, text) => {
    const node = document.createElement(tag);
    node.className = cls;
    if (text) node.textContent = text;
    return node;
  };
  for (const item of pack.states || []) {
    const key = item.key;
    const card = element("article", "avatar-state-card");
    card.append(element("h3", "", friendlyLabel(key)), element("code", "avatar-state-key", key));
    const animation = pendingAnimations.has(key) ? pendingAnimations.get(key) : undefined;
    const filename = animation === null ? null : animation?.file.name || item.animation;
    card.append(element("code", "avatar-state-file", "Static: " + (item.filename || "None") + " · " + item.state));
    card.append(element("code", "avatar-state-file", "Saved animation: " + (item.animation_label || item.animation || "None")));
    if (pendingImages.has(key)) card.append(element("span", "avatar-state-source pending", "Selected PNG: " + pendingImages.get(key).filename + " · Save required"));
    if (pendingAnimations.has(key)) card.append(element("span", "avatar-state-source pending", animation ? "Selected: " + animation.file.name + (animation.saveError ? " · Save failed: " + animation.saveError : " · Validation pending until Save") : "Removal selected · Save required"));
    card.append(element("span", "avatar-state-source", `Configured: ${item.playback_mode} · ${item.validation}`));
    const live = element("span", "avatar-state-source", "Host playback: inactive");
    live.dataset.playbackState = key;
    card.append(live);
    const image = element("img", "avatar-thumb");
    image.alt = friendlyLabel(key);
    image.src = pendingImages.get(key)?.previewUrl || `/api/configuration/avatar/asset?state=${key}`;
    card.append(image);
    const video = element("video", "avatar-thumb");
    video.loop = true; video.muted = true; video.playsInline = true; video.hidden = true;
    video.style.display = "none";
    card.append(video);
    const actions = element("div", "avatar-state-buttons");
    actions.style.flexWrap = "wrap";
    const button = (label, action) => {
      const node = element("button", "avatar-preview-button", label);
      node.type = "button"; node.onclick = action; actions.append(node);
      return node;
    };
    const choose = (accept, callback) => {
      const input = element("input", "avatar-file-input");
      input.type = "file"; input.accept = accept;
      input.onchange = () => callback(input.files[0]);
      card.append(input); input.click();
    };
    button("Select PNG", () => choose(".png,image/png", file => selectImage(key, file)));
    button("Select WebM", () => choose(".webm,video/webm", file => {
      if (!file) return;
      if (!file.name.toLowerCase().endsWith(".webm") || file.size > 64 * 1024 * 1024) {
        setStatus("Choose a WebM no larger than 64 MiB.", "error"); return;
      }
      const old = pendingAnimations.get(key);
      if (old) URL.revokeObjectURL(old.url);
      pendingAnimations.set(key, {file, url: URL.createObjectURL(file)});
      dirty = true; renderPack(currentAvatar.pack);
    }));
    button("Play", async () => {
      if (!filename) { setStatus("No animation selected.", "error"); return; }
      video.src = animation?.url || `/api/configuration/avatar/asset?state=${key}&animation=1`;
      video.style.display = "block"; video.hidden = false; image.style.display = "none";
      try { await video.play(); } catch { video.style.display = "none"; image.style.display = ""; setStatus("Animation preview failed.", "error"); }
    });
    button("Stop", () => { video.pause(); video.removeAttribute("src"); video.load(); video.style.display = "none"; image.style.display = ""; });
    button("Remove WebM", () => {
      const old = pendingAnimations.get(key);
      if (old) URL.revokeObjectURL(old.url);
      pendingAnimations.set(key, null); dirty = true; renderPack(currentAvatar.pack);
    });
    const test = button("Test", () => {
      if (pendingAnimations.has(key) || pendingImages.has(key)) {
        setStatus("Save the selected assets before testing the desktop companion.", "error"); return;
      }
      return testOne(key);
    });
    test.className = "avatar-test-button";
    card.append(actions); grid.append(card);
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
