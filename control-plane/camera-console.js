const statusNode = document.querySelector("#camera-status");
const indicator = document.querySelector("#camera-indicator");
const passwordInput = document.querySelector("#camera-access-key");
const connectButton = document.querySelector("#camera-connect-button");
const stopButton = document.querySelector("#camera-stop-button");
const rememberPasswordButton = document.querySelector("#camera-remember-password");
const forgetPasswordButton = document.querySelector("#camera-forget-password");
const credentialStatus = document.querySelector("#camera-credential-status");
const feed = document.querySelector("#camera-feed");
const placeholder = document.querySelector("#camera-placeholder");
let connected = false;
let inFlight = false;
let sessionActive = false;
let credentialSaved = false;
let credentialStatusKnown = false;
let heartbeatTimer = null;
let statusTimer = null;
let ptzTimer = null;
let ptzPending = false;
let snapshotUrl = null;
let audioAbort = null;
let audioSourceUrl = null;
let mediaSource = null;
let audioBuffer = null;
let audioQueue = [];
let audioStarting = false;
let audioStartId = 0;

function showState(state, detail) {
  statusNode.textContent = detail || state;
  indicator.className = `camera-dot ${state}`;
  connected = state === "connected";
  stopButton.disabled = !connected && !inFlight;
  connectButton.disabled = inFlight || connected;
  document.querySelector("#camera-snapshot").disabled = !connected;
  document.querySelector("#camera-fullscreen").disabled = !connected;
  document.querySelector("#camera-listen").disabled = !connected || !window.MediaSource?.isTypeSupported?.("audio/mpeg");
  document.querySelector("#camera-volume").disabled = !connected;
  document.querySelector("#camera-mute").disabled = !connected;
  rememberPasswordButton.disabled = !connected;
  forgetPasswordButton.disabled = !credentialSaved;
  if (!connected) {
    stopListening(false);
    stopFeed();
    closeSnapshot();
    feed.hidden = true;
    feed.removeAttribute("src");
    placeholder.hidden = false;
    document.querySelector("#camera-placeholder-title").textContent = state === "error" ? "The signal is veiled" : state === "connecting" ? "The sigil stirs" : "The signal awaits";
    document.querySelector("#camera-placeholder-detail").textContent = detail || "Enter the camera password to open the local view.";
    setPtzAvailability(false, false, "Connect to the camera first");
  }
}

async function request(action, extra = {}) {
  const body = {action, ...extra};
  const response = await fetch("/api/camera/session", {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body), cache: "no-store",
    keepalive: action === "stop" || action === "heartbeat" || action === "ptz_stop",
  });
  const payload = await response.json();
  if (!response.ok || !payload.ok) throw new Error(payload.message || `Camera request failed (HTTP ${response.status}).`);
  return payload;
}

async function refreshCredentialStatus() {
  try {
    const response = await fetch("/api/camera/credential", {cache: "no-store", credentials: "same-origin"});
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.message || `Credential status failed (HTTP ${response.status}).`);
    credentialSaved = Boolean(payload.saved);
    credentialStatusKnown = true;
    credentialStatus.textContent = credentialSaved
      ? "Saved in this Windows account’s Credential Manager. The password is never sent to this page."
      : "Not saved. Remembering is optional and only happens when you choose it.";
  } catch (_) {
    credentialSaved = false;
    credentialStatusKnown = false;
    credentialStatus.textContent = "Saved password status is unavailable. You can still enter the password manually.";
  }
  connectButton.textContent = credentialSaved && !passwordInput.value ? "Connect (saved)" : "Connect";
  forgetPasswordButton.hidden = !credentialSaved;
  forgetPasswordButton.disabled = !credentialSaved;
}

function startFeed() {
  feed.src = `/api/camera/feed?view=${Date.now()}`;
  feed.hidden = false;
  placeholder.hidden = true;
}

function stopFeed() {
  feed.removeAttribute("src");
}

function setPtzAvailability(ptz, home, detail) {
  for (const button of document.querySelectorAll("[data-direction], #ptz-stop")) button.disabled = !connected || !ptz;
  document.querySelector("#camera-home").disabled = !connected || !home;
  document.querySelector("#camera-set-home").disabled = !connected || !home;
  document.querySelector("#ptz-status").textContent = detail || (ptz ? home ? "ONVIF PTZ and home" : "ONVIF PTZ; home unavailable" : "PTZ unavailable");
}

function appendAudioChunk(chunk) {
  if (!audioBuffer || !mediaSource || mediaSource.readyState !== "open") return;
  audioQueue.push(chunk);
  if (audioQueue.length > 12) {
    document.querySelector("#audio-status").textContent = "Audio playback fell behind; listening was stopped to limit memory use.";
    stopListening(true);
    return;
  }
  drainAudioQueue();
}

function drainAudioQueue() {
  if (!audioBuffer || audioBuffer.updating) return;
  const audio = document.querySelector("#camera-audio");
  if (audioBuffer.buffered.length && audio.currentTime > 24) {
    const keepFrom = audio.currentTime - 18;
    if (audioBuffer.buffered.start(0) < keepFrom) {
      try { audioBuffer.remove(0, keepFrom); return; } catch (_) { /* continue appending */ }
    }
  }
  if (!audioQueue.length) return;
  try { audioBuffer.appendBuffer(audioQueue.shift()); }
  catch (error) { document.querySelector("#audio-status").textContent = `Audio playback stopped: ${error.message}`; stopListening(true); }
}

async function startListening() {
  if (!connected || audioStarting || audioAbort) return;
  if (!window.MediaSource?.isTypeSupported?.("audio/mpeg")) {
    document.querySelector("#audio-status").textContent = "This browser cannot play the local audio format.";
    return;
  }
  audioStarting = true;
  const startId = ++audioStartId;
  const audio = document.querySelector("#camera-audio");
  const listenButton = document.querySelector("#camera-listen");
  mediaSource = new MediaSource(); audioQueue = []; audioBuffer = null;
  audio.muted = false; audio.volume = Number(document.querySelector("#camera-volume").value); audio.hidden = false;
  audioSourceUrl = URL.createObjectURL(mediaSource); audio.src = audioSourceUrl;
  audio.play().catch(() => { document.querySelector("#audio-status").textContent = "Use the audio player’s Play control to start listening."; });
  try {
    await new Promise((resolve, reject) => {
      mediaSource.addEventListener("sourceopen", resolve, {once: true});
      mediaSource.addEventListener("error", () => reject(new Error("Browser audio stream could not be opened.")), {once: true});
    });
    audioBuffer = mediaSource.addSourceBuffer("audio/mpeg");
    audioBuffer.addEventListener("updateend", drainAudioQueue);
    const result = await request("audio_start");
    if (startId !== audioStartId) { request("audio_stop").catch(() => {}); return; }
    const codec = result.codec?.codec_name ? ` · source ${result.codec.codec_name}` : "";
    document.querySelector("#audio-status").textContent = `Listening is on${codec}. Audio is not saved.`;
    listenButton.textContent = "Stop Listening"; listenButton.setAttribute("aria-pressed", "true");
    audioAbort = new AbortController();
    const response = await fetch("/api/camera/audio", {
      cache: "no-store", signal: audioAbort.signal,
    });
    if (startId !== audioStartId) return;
    if (!response.ok || !response.body) throw new Error(`Audio stream failed (HTTP ${response.status}).`);
    const reader = response.body.getReader();
    while (true) {
      const {value, done} = await reader.read();
      if (done) break;
      appendAudioChunk(value);
    }
    if (mediaSource.readyState === "open") mediaSource.endOfStream();
    stopListening(false);
    document.querySelector("#audio-status").textContent = "The camera audio stream ended.";
  } catch (error) {
    if (error.name !== "AbortError") document.querySelector("#audio-status").textContent = error.message || "Camera audio is unavailable.";
    stopListening(true);
  } finally { audioStarting = false; }
}

function stopListening(sendStop = true) {
  audioStartId++;
  if (audioAbort) audioAbort.abort();
  audioAbort = null;
  const audio = document.querySelector("#camera-audio");
  audio.pause(); audio.muted = true; audio.removeAttribute("src"); audio.load(); audio.hidden = true;
  if (audioSourceUrl) URL.revokeObjectURL(audioSourceUrl);
  audioSourceUrl = null; mediaSource = null; audioBuffer = null; audioQueue = [];
  const listenButton = document.querySelector("#camera-listen");
  listenButton.textContent = "Enable Listening"; listenButton.setAttribute("aria-pressed", "false");
  if (sendStop && connected) request("audio_stop").catch(() => {});
}

async function refreshCapabilities() {
  const response = await fetch("/api/camera/capabilities", {
    cache: "no-store",
  });
  const payload = await response.json();
  if (!response.ok || !payload.ok) throw new Error(payload.message || "Camera capability check failed.");
  setPtzAvailability(Boolean(payload.ptz), Boolean(payload.home), payload.detail || undefined);
}

async function connectCamera() {
  if (inFlight || connected) return;
  inFlight = true;
  connectButton.disabled = true;
  showState("connecting", "Connecting to the camera…");
  try {
    const password = passwordInput.value;
    const useSaved = password.length === 0 && credentialSaved && credentialStatusKnown;
    passwordInput.value = "";
    const payload = await request("start", {password, use_saved: useSaved});
    sessionActive = true;
    showState(payload.state, payload.detail);
    startFeed();
    refreshCapabilities().catch(error => setPtzAvailability(false, false, error.message));
    heartbeatTimer = setInterval(() => request("heartbeat").then(status => {
      if (status.state !== "connected") {
        showState(status.state, status.detail);
        sessionActive = false;
        clearInterval(heartbeatTimer); clearInterval(statusTimer);
      }
    }).catch(() => {}), 15000);
    statusTimer = setInterval(checkStatus, 5000);
  } catch (error) {
    passwordInput.value = "";
    showState("error", error.message || "Camera could not connect.");
  } finally {
    inFlight = false;
    connectButton.disabled = connected;
    stopButton.disabled = !connected;
  }
}

rememberPasswordButton.addEventListener("click", async () => {
  if (!connected) return;
  rememberPasswordButton.disabled = true;
  credentialStatus.textContent = "Saving to this Windows account’s Credential Manager…";
  try {
    const response = await fetch("/api/camera/credential", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({action: "remember"}), cache: "no-store",
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.message || `Credential save failed (HTTP ${response.status}).`);
    await refreshCredentialStatus();
  } catch (error) {
    credentialStatus.textContent = error.message || "Ariadne could not save the camera password.";
  } finally {
    rememberPasswordButton.disabled = !connected;
  }
});

forgetPasswordButton.addEventListener("click", async () => {
  forgetPasswordButton.disabled = true;
  try {
    const response = await fetch("/api/camera/credential", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({action: "forget"}), cache: "no-store",
    });
    const payload = await response.json();
    if (!response.ok || !payload.ok) throw new Error(payload.message || `Credential removal failed (HTTP ${response.status}).`);
    credentialSaved = false;
    credentialStatusKnown = true;
    connectButton.textContent = "Connect";
    credentialStatus.textContent = "Saved camera password removed from this Windows account.";
    forgetPasswordButton.hidden = true;
  } catch (error) {
    credentialStatus.textContent = error.message || "Ariadne could not remove the saved camera password.";
    forgetPasswordButton.disabled = false;
  }
});

connectButton.addEventListener("click", connectCamera);
passwordInput.addEventListener("input", () => {
  connectButton.textContent = credentialSaved && !passwordInput.value ? "Connect (saved)" : "Connect";
});
passwordInput.addEventListener("keydown", event => {
  if (event.key === "Enter") {
    event.preventDefault();
    connectCamera();
  }
});

feed.addEventListener("error", async () => {
  if (!connected) return;
  try {
    const response = await fetch("/api/camera/status", {cache: "no-store"});
    const payload = await response.json();
    if (response.status === 401 || response.status === 403) {
      showState("error", "Camera session authorization failed. Disconnect and reconnect to establish a fresh session.");
    } else if (payload.state === "error") {
      showState("error", payload.detail || "Camera media processing stopped.");
    } else {
      showState("error", "The camera session is active, but the browser could not render its video feed.");
    }
    sessionActive = false;
    clearInterval(heartbeatTimer);
    clearInterval(statusTimer);
  } catch (_) {
    showState("error", "The camera video request failed. Check the local session connection and retry.");
  }
});

async function checkStatus() {
  try {
    const response = await fetch("/api/camera/status", {
      cache: "no-store",
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(payload.message || `Camera status failed (HTTP ${response.status}).`);
    if (connected && payload.state !== "connected") {
      showState(payload.state, payload.detail);
      clearInterval(heartbeatTimer); clearInterval(statusTimer);
    }
  } catch (_) { /* transient status polling failures do not interrupt the authenticated frame feed */ }
}

async function disconnect() {
  if (inFlight) return;
  inFlight = true; stopButton.disabled = true;
  stopPtz(false);
  try {
    const payload = await request("stop");
    showState(payload.state, payload.detail);
    sessionActive = false;
  } catch (error) {
    showState("error", error.message || "The camera session could not be stopped cleanly.");
  } finally {
    clearInterval(heartbeatTimer); clearInterval(statusTimer);
    stopFeed(); inFlight = false; connectButton.disabled = false;
  }
}

stopButton.addEventListener("click", disconnect);
feed.addEventListener("error", () => {
  if (connected) {
    showState("error", "The live video feed ended. Reconnect to try again.");
    request("stop").then(() => { sessionActive = false; }).catch(() => {});
    clearInterval(heartbeatTimer); clearInterval(statusTimer);
  }
});
for (const button of document.querySelectorAll("[data-direction]")) {
  const direction = button.dataset.direction;
  button.addEventListener("pointerdown", event => {
    if (!connected || button.disabled || ptzTimer) return;
    event.preventDefault();
    button.setPointerCapture?.(event.pointerId);
    const send = async () => {
      if (ptzPending || !connected) return;
      ptzPending = true;
      try { await request("ptz_move", {direction}); }
      catch (error) { stopPtz(false); document.querySelector("#ptz-status").textContent = error.message; }
      finally { ptzPending = false; }
    };
    send(); ptzTimer = setInterval(send, 350);
  });
  const release = () => stopPtz(true);
  button.addEventListener("pointerup", release);
  button.addEventListener("pointercancel", release);
  button.addEventListener("lostpointercapture", release);
  button.addEventListener("click", event => {
    if (event.detail === 0 && connected && !button.disabled) {
      request("ptz_move", {direction}).then(() => setTimeout(() => request("ptz_stop").catch(() => {}), 600))
        .catch(error => { document.querySelector("#ptz-status").textContent = error.message; });
    }
  });
  button.addEventListener("contextmenu", event => event.preventDefault());
}

function stopPtz(sendRequest = true) {
  if (ptzTimer) clearInterval(ptzTimer);
  ptzTimer = null;
  if (sendRequest && connected) request("ptz_stop").catch(() => {});
}
document.querySelector("#ptz-stop").addEventListener("click", () => stopPtz(true));
document.querySelector("#camera-home").addEventListener("click", async () => {
  try { await request("home"); document.querySelector("#ptz-status").textContent = "Returned to saved home position"; }
  catch (error) { document.querySelector("#ptz-status").textContent = error.message; }
});
document.querySelector("#camera-set-home").addEventListener("click", async () => {
  try { await request("set_home"); document.querySelector("#ptz-status").textContent = "Current position saved as home"; }
  catch (error) { document.querySelector("#ptz-status").textContent = error.message; }
});
document.querySelector("#camera-listen").addEventListener("click", () => {
  if (audioAbort || audioStarting) {
    stopListening(true);
    document.querySelector("#audio-status").textContent = "Listening is off.";
  } else startListening();
});
document.querySelector("#camera-volume").addEventListener("input", event => {
  document.querySelector("#camera-audio").volume = Number(event.target.value);
});
document.querySelector("#camera-mute").addEventListener("click", event => {
  const audio = document.querySelector("#camera-audio");
  audio.muted = !audio.muted;
  event.currentTarget.textContent = audio.muted ? "Unmute" : "Mute";
});

document.querySelector("#camera-snapshot").addEventListener("click", async () => {
  const status = document.querySelector("#snapshot-status");
  status.textContent = "Capturing…";
  try {
    const response = await fetch("/api/camera/snapshot", {
      cache: "no-store",
    });
    if (!response.ok) throw new Error(`Snapshot failed (HTTP ${response.status}).`);
    const blob = await response.blob();
    if (snapshotUrl) URL.revokeObjectURL(snapshotUrl);
    snapshotUrl = URL.createObjectURL(blob);
    document.querySelector("#snapshot-image").src = snapshotUrl;
    document.querySelector("#snapshot-save").href = snapshotUrl;
    document.querySelector("#snapshot-preview").hidden = false;
    status.textContent = "Preview ready · not saved";
  } catch (error) { status.textContent = error.message; }
});
function closeSnapshot() {
  document.querySelector("#snapshot-preview").hidden = true;
  if (snapshotUrl) URL.revokeObjectURL(snapshotUrl);
  snapshotUrl = null;
  document.querySelector("#snapshot-image").removeAttribute("src");
}
document.querySelector("#snapshot-close").addEventListener("click", closeSnapshot);
document.querySelector("#snapshot-preview").addEventListener("click", event => {
  if (event.target.id === "snapshot-preview") closeSnapshot();
});
document.querySelector("#camera-fullscreen").addEventListener("click", async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.querySelector("#camera-viewport")?.requestFullscreen();
  } catch (_) { document.querySelector("#camera-fullscreen").textContent = "Full screen unavailable"; }
});

window.addEventListener("pagehide", () => {
  clearInterval(heartbeatTimer); clearInterval(statusTimer); stopPtz(false); stopFeed(); stopListening(false);
  if (sessionActive) {
    const body = new Blob([JSON.stringify({action: "stop"})], {type: "application/json"});
    navigator.sendBeacon("/api/camera/session", body);
  }
  closeSnapshot();
});

showState("offline", "Disconnected");
refreshCredentialStatus();
