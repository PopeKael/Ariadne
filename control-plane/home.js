const ARTICLE_FETCH_WATCHDOG_MS = 240000;
const TLDR_PROMPT = "Give me a clear, plain-English summary of this article in 200 to 300 words. Focus on what happened, why it matters, and any important uncertainty.";
const CHAT_PAGE = document.body.classList.contains("chat-page");
const state = {sessionId: null, chatId: null, messages: [], attachments: [], tools: [], selectedToolIds: new Set(), heartbeat: null, requestTimer: null, activityTimer: null, lastActivitySequence: 0, requestAbortController: null, requestStarted: 0, processing: false, contextMutationInFlight: false, articleTldrPending: false, addArticleMode: false, signalArticleBusy: new Set(), signalArticlePollers: new Map(), signalExpandedSections: new Set(), signalView: "discover", coordinates: null};
const responseFeedbackQueues = new Map();
let discoverViewSnapshot = null;
let followingRequestSequence = 0;

function chatUrl({chatId = "", prompt = "", signalId = "", tldrStartedAt = "", articleId = "", articleAction = "", articleStartedAt = "", vaultMode = "", toolIds = []} = {}) {
  const url = new URL("/chat", window.location.origin);
  if (chatId) url.searchParams.set("chat_id", chatId);
  if (prompt) url.searchParams.set("prompt", prompt);
  if (signalId) url.searchParams.set("signal_id", signalId);
  if (tldrStartedAt) url.searchParams.set("tldr_started_at", tldrStartedAt);
  if (articleId) url.searchParams.set("article_id", articleId);
  if (articleAction) url.searchParams.set("article_action", articleAction);
  if (articleStartedAt) url.searchParams.set("article_started_at", articleStartedAt);
  if (vaultMode) url.searchParams.set("vault_mode", vaultMode);
  if (toolIds.length) url.searchParams.set("tools", toolIds.join(","));
  return url.pathname + url.search;
}

async function openFreshChat({prompt = "", signalId = "", tldrStartedAt = "", articleId = "", articleAction = "", articleStartedAt = "", newTabWindow = null} = {}) {
  if (!state.sessionId && !(await startSession())) {
    if (newTabWindow && !newTabWindow.closed) newTabWindow.close();
    return false;
  }
  const result = await postWithSessionRecovery("/api/home/chat/new", {session_id: state.sessionId, chat_id: state.chatId});
  const chatId = result.chat && result.chat.chat_id;
  if (!chatId) throw new Error("The local service did not return a new chat.");
  rememberChat(chatId);
  const vaultMode = document.querySelector("#knowledge-mode")?.value || "all";
  const toolIds = Array.from(state.selectedToolIds);
  const destination = chatUrl({chatId, prompt, signalId, tldrStartedAt, articleId, articleAction, articleStartedAt, vaultMode, toolIds});
  // A popup chat is a second live Ariadne page, not a replacement for Home.
  // Keep Home's heartbeat/session alive so last-session cleanup does not run
  // during the handoff. Same-tab navigation still closes this session before
  // leaving Home.
  if (!newTabWindow) closeSession();
  if (newTabWindow) newTabWindow.location.replace(destination);
  else window.location.assign(destination);
  return true;
}

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}
function localServiceError(error) {
  const message = String(error && error.message || error || "");
  if (/failed to fetch|networkerror|load failed/i.test(message)) {
    return new Error("Ariadne's local service is unavailable. Start the Rust host from the Start menu or system tray, then try again.");
  }
  return error instanceof Error ? error : new Error(message || "The local service request failed.");
}
async function getJson(url) {
  let response;
  try {
    response = await fetch(url, {cache: "no-store"});
  } catch (error) {
    throw localServiceError(error);
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.message || ("HTTP " + response.status));
  return data;
}
async function postJson(url, payload, options = {}) {
  let response;
  try {
    response = await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload), signal: options.signal});
  } catch (error) {
    throw localServiceError(error);
  }
  const raw = await response.text();
  let data = {};
  try { data = raw ? JSON.parse(raw) : {}; } catch (_) {
    throw new Error(response.ok ? "The local service returned an invalid response." : ("HTTP " + response.status));
  }
  if (!response.ok) throw new Error(data.message || ("HTTP " + response.status));
  return data;
}
function renderTools(tools) {
  state.tools = Array.isArray(tools) ? tools : [];
  const root = document.querySelector("#tools-palette");
  if (!root) return;
  root.replaceChildren();
  const available = state.tools.filter(tool => tool && tool.enabled !== false && tool.tool_id !== "external-research");
  if (!available.length) {
    root.append(el("small", "quiet", "No additional tools are currently available."));
    updateWebSearchControl();
    return;
  }
  for (const tool of available) {
    const label = el("label", "tool-option");
    const checkbox = el("input");
    checkbox.type = "checkbox";
    checkbox.value = tool.tool_id;
    checkbox.checked = state.selectedToolIds.has(tool.tool_id);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) state.selectedToolIds.add(tool.tool_id);
      else state.selectedToolIds.delete(tool.tool_id);
      syncChatLaunchStateToUrl();
      const palette = document.querySelector("#tools-palette");
      const button = document.querySelector("#tools-button");
      if (palette && button) {
        palette.hidden = true;
        button.setAttribute("aria-expanded", "false");
      }
    });
    const copy = el("span");
    copy.append(el("strong", "", tool.display_name || tool.tool_id), el("small", "", tool.description || ""));
    label.append(checkbox, copy);
    root.append(label);
  }
  updateWebSearchControl();
}

function updateWebSearchControl() {
  const button = document.querySelector("#web-search-toggle");
  if (!button) return;
  const sourceMode = document.querySelector("#knowledge-mode")?.value || "all";
  const restricted = sourceMode === "local";
  button.disabled = state.processing;
  button.setAttribute("aria-pressed", String(restricted));
  button.classList.toggle("selected", restricted);
  button.textContent = "Local only";
  button.title = restricted
    ? "Local only is active. Turn this off to restore All Sources."
    : "All Sources is the default. Turn on Local only to restrict this chat to Vault and attachments.";
}

function syncChatLaunchStateToUrl() {
  if (!CHAT_PAGE) return;
  const url = new URL(window.location.href);
  if (state.chatId) url.searchParams.set("chat_id", state.chatId);
  const mode = document.querySelector("#knowledge-mode")?.value || "all";
  if (mode) url.searchParams.set("vault_mode", mode);
  else url.searchParams.delete("vault_mode");
  const toolIds = Array.from(state.selectedToolIds);
  if (toolIds.length) url.searchParams.set("tools", toolIds.join(","));
  else url.searchParams.delete("tools");
  window.history.replaceState({}, "", url.pathname + url.search + url.hash);
}
function renderAttachments(documents) {
  state.attachments = Array.isArray(documents) ? documents : [];
  const root = document.querySelector("#attachment-list");
  if (!root) return;
  root.replaceChildren();
  for (const document of state.attachments) {
    const metadata = document.metadata && typeof document.metadata === "object" ? document.metadata : {};
    const inferredSignalId = metadata.signal_id || String(document.filename || "").match(/__(signal-[A-Za-z0-9_-]+)\.md$/)?.[1] || "";
    const isArticle = metadata.type === "source-article" || Boolean(inferredSignalId);
    const chip = el("span", "attachment-chip" + (isArticle ? " source-article-chip" : ""));
    chip.title = isArticle ? (metadata.title || document.title || document.filename || "Source article") : (document.title || document.filename || "Attached document");
    const articleStatus = metadata.article_status === "loading" ? " · reading" : metadata.article_status === "unavailable" ? " · unavailable" : "";
    const interactionLabel = metadata.interaction_action === "tldr_opened" ? "TLDR · Hera cache"
      : metadata.interaction_action === "discussion_opened" ? "Discussion · Hera cache" : "";
    const timingLabel = Number.isFinite(Number(metadata.cache_retrieval_ms))
      ? ` · ${Number(metadata.cache_retrieval_ms).toFixed(1)} ms cache · ready ${Math.round(Number(metadata.click_ready_ms))} ms` : "";
    const articleTitle = metadata.title || document.title || document.filename || "Source article";
    const articleCaption = [interactionLabel, articleTitle + articleStatus].filter(Boolean).join(" · ") + timingLabel;
    chip.append(el("span", "", isArticle ? articleCaption : (document.filename || document.title || "Attached document")));
    const remove = el("button", "attachment-remove", "×");
    remove.type = "button";
    remove.disabled = state.processing;
    remove.title = isArticle ? "Remove article context" : "Remove temporary attachment";
    remove.addEventListener("click", () => removeAttachment(document.document_id));
    chip.append(remove);
    root.append(chip);
  }
  const addArticle = el("button", "add-article-button", "+ Add article");
  addArticle.type = "button";
  addArticle.disabled = state.processing;
  addArticle.classList.toggle("selected", state.addArticleMode);
  addArticle.title = state.addArticleMode ? "Select a Discover article to add to the current context" : "Keep the current article context and add another Discover article";
  addArticle.addEventListener("click", beginArticleAdd);
  root.append(addArticle);
}
function replaceSignalArticleDocument(document) {
  if (!document || !document.document_id) return;
  renderAttachments(state.attachments.map(item => item.document_id === document.document_id ? document : item));
}
function loadingSourceArticles() {
  return state.attachments.filter(document => {
    const metadata = document && typeof document.metadata === "object" ? document.metadata : {};
    const inferredSignalId = metadata.signal_id || String(document.filename || "").match(/__(signal-[A-Za-z0-9_-]+)\.md$/)?.[1] || "";
    const isArticle = metadata.type === "source-article" || Boolean(inferredSignalId);
    return isArticle && metadata.article_status === "loading";
  });
}
function beginArticleAdd() {
  const status = document.querySelector("#ask-status");
  if (state.processing) {
    status.textContent = "Finish the current Ariadne response before changing article context.";
    return;
  }
  state.addArticleMode = true;
  status.textContent = "Select a Discover article to add to the current context.";
  renderAttachments(state.attachments);
}
function setContextMutationState(processing) {
  state.processing = processing;
  document.querySelectorAll(".think-button, .attachment-remove, .add-article-button").forEach(button => {
    button.disabled = processing;
  });
  updateWebSearchControl();
}
async function loadTools() {
  try {
    const result = await getJson("/api/home/tools");
    renderTools(result.tools || []);
  } catch (error) {
    renderTools([]);
    const status = document.querySelector("#ask-status");
    if (status) status.textContent = "Tools unavailable: " + error.message;
  }
}
async function attachFile(file) {
  const status = document.querySelector("#ask-status");
  if (state.processing) {
    status.textContent = "Finish the current Ariadne response before changing article context.";
    return;
  }
  if (!file || !state.sessionId) return;
  if (!/\.(md|txt)$/i.test(file.name)) {
    status.textContent = "Only Markdown and text attachments are supported.";
    return;
  }
  if (file.size > 6000000) {
    status.textContent = "Keep each attachment below 6 MB.";
    return;
  }
  status.textContent = "Reading " + file.name + " locally…";
  try {
    const content = await file.text();
    const result = await postWithSessionRecovery("/api/home/documents/attach", {
      session_id: state.sessionId, chat_id: state.chatId, filename: file.name, content
    });
    renderAttachments([...state.attachments, result.document]);
    status.textContent = "Attached " + file.name + " as temporary working context.";
  } catch (error) {
    status.textContent = "Could not attach " + file.name + ": " + error.message;
  }
}
async function removeAttachment(documentId) {
  if (state.processing) {
    document.querySelector("#ask-status").textContent = "Finish the current Ariadne response before changing article context.";
    return;
  }
  try {
    const result = await postWithSessionRecovery("/api/home/documents/remove", {
      session_id: state.sessionId, chat_id: state.chatId, document_id: documentId
    });
    renderAttachments(result.documents || []);
    document.querySelector("#ask-status").textContent = "Temporary attachment removed.";
  } catch (error) {
    document.querySelector("#ask-status").textContent = "Could not remove attachment: " + error.message;
  }
}
let lastHealthSnapshot = null;
function renderHealth(payload) {
  if (!payload) return;
  lastHealthSnapshot = payload;
  const root = document.querySelector("#header-health");
  if (!root) return;
  const deployment = payload.deployment || {};
  const modeBadge = document.querySelector("#deployment-mode-badge");
  if (modeBadge) {
    modeBadge.textContent = deployment.display || "RUN · HERA";
    modeBadge.title = deployment.transition_detail || "";
    modeBadge.classList.toggle("dev-mode", deployment.mode === "DEV");
  }
  root.replaceChildren();
  const compactNames = {"Ariadne backend":"Backend", "Knowledge Vault":"Vault", "MCP / retrieval":"MCP", "Ollama":"Ollama", "Semantic index":"Vault index", "Signal Service":"Signals"};
  for (const [index, service] of (payload.services || []).entries()) {
    const stateName = service.state || "attention";
    const stateLabel = stateName.charAt(0).toUpperCase() + stateName.slice(1);
    const detail = service.detail || "No detail reported.";
    const description = `${service.name}. ${stateLabel}. ${detail}`;
    const indicator = el("button", "health-indicator " + stateName);
    indicator.type = "button";
    indicator.setAttribute("aria-label", description);
    indicator.setAttribute("aria-describedby", "health-tooltip-" + index);
    indicator.title = description;
    const dot = el("span", "health-dot");
    dot.setAttribute("aria-hidden", "true");
    indicator.append(dot, el("span", "health-label", compactNames[service.name] || service.name));
    const tooltip = el("span", "health-tooltip");
    tooltip.id = "health-tooltip-" + index;
    tooltip.setAttribute("role", "tooltip");
    tooltip.append(el("strong", "", service.name), el("span", "", stateLabel), el("small", "", detail));
    indicator.append(tooltip);
    root.append(indicator);
  }
  document.querySelector("#health-updated").textContent = "Updated " + new Date(payload.timestamp).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"});
  const homeRoute = payload.inference?.routes?.home_chat || {};
  const modelLabel = payload.canonical_model || homeRoute.model_id || payload.resident_model || "No Home model selected";
  const contextLabel = `${Math.round((payload.context_tokens || 32768) / 1024)}K context · ${homeRoute.provider_id || "unconfigured"} · ${homeRoute.location || "—"}`;
  const modelName = document.querySelector("#model-name");
  const modelContext = document.querySelector("#model-context");
  if (modelName) modelName.textContent = modelLabel;
  if (modelContext) modelContext.textContent = contextLabel;
}
function formatInformationNumber(value, digits = 1) {
  const number = Number(value);
  return Number.isFinite(number) ? number.toLocaleString([], {maximumFractionDigits: digits}) : "—";
}
function formatInformationDate(value, options) {
  const date = new Date(String(value) + "T12:00:00");
  return Number.isNaN(date.getTime()) ? String(value || "—") : date.toLocaleDateString([], options);
}
function renderInformationChart(card, colour = "#69d5d2") {
  const points = Array.isArray(card.points) ? card.points : [];
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "market-chart");
  svg.setAttribute("viewBox", "0 0 220 54");
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", `${card.label || "Market"} last seven sessions`);
  const values = points.map(point => Number(point.value)).filter(Number.isFinite);
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  const spread = Math.max(0.0001, maximum - minimum);
  const coordinates = points.map((point, index) => {
    const x = points.length <= 1 ? 110 : 4 + (index * 212 / (points.length - 1));
    const y = 48 - ((Number(point.value) - minimum) / spread * 42);
    return {x, y, point};
  });
  const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  line.setAttribute("points", coordinates.map(item => `${item.x},${item.y}`).join(" "));
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", colour);
  line.setAttribute("stroke-width", "2");
  line.setAttribute("stroke-linecap", "round");
  line.setAttribute("stroke-linejoin", "round");
  svg.append(line);
  coordinates.forEach(item => {
    const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    dot.setAttribute("cx", String(item.x));
    dot.setAttribute("cy", String(item.y));
    dot.setAttribute("r", "3");
    dot.setAttribute("fill", colour);
    const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
    title.textContent = `${item.point.date}: ${formatInformationNumber(item.point.value, 2)}`;
    dot.append(title);
    svg.append(dot);
  });
  return svg;
}
function renderMultiInformationChart(cards) {
  const width = 220;
  const height = 54;
  const padding = 4;
  const allPoints = cards.flatMap(card => Array.isArray(card.points) ? card.points : []);
  const values = allPoints.map(point => Number(point.value)).filter(Number.isFinite);
  const minimum = Math.min(...values);
  const maximum = Math.max(...values);
  const spread = Math.max(0.0001, maximum - minimum);
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "market-chart oil-combined-chart");
  svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "WTI and Brent crude last seven sessions");
  cards.forEach((card, cardIndex) => {
    const colour = cardIndex === 0 ? "#69d5d2" : "#e1b879";
    const points = Array.isArray(card.points) ? card.points : [];
    const coordinates = points.map((point, index) => ({
      x: points.length <= 1 ? width / 2 : padding + (index * (width - padding * 2) / (points.length - 1)),
      y: height - padding - ((Number(point.value) - minimum) / spread * (height - padding * 2)),
      point,
    }));
    const line = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
    line.setAttribute("points", coordinates.map(item => `${item.x},${item.y}`).join(" "));
    line.setAttribute("fill", "none");
    line.setAttribute("stroke", colour);
    line.setAttribute("stroke-width", "2");
    line.setAttribute("stroke-linecap", "round");
    line.setAttribute("stroke-linejoin", "round");
    svg.append(line);
    coordinates.forEach(item => {
      const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("cx", String(item.x));
      dot.setAttribute("cy", String(item.y));
      dot.setAttribute("r", "3");
      dot.setAttribute("fill", colour);
      const title = document.createElementNS("http://www.w3.org/2000/svg", "title");
      title.textContent = `${card.label} · ${item.point.date}: ${formatInformationNumber(item.point.value, 2)}`;
      dot.append(title);
      svg.append(dot);
    });
  });
  return svg;
}
function renderMarketCard(card, colour = "#69d5d2") {
  const wrapper = el("article", "market-card");
  if (!card || !card.available) {
    wrapper.append(el("strong", "market-card-title", card?.label || "Market"), el("span", "information-state", "Unavailable"));
    return wrapper;
  }
  const heading = el("div", "market-card-heading");
  heading.append(el("strong", "market-card-title", card.label));
  const change = Number(card.change_percent);
  const changeLabel = Number.isFinite(change) ? `${change >= 0 ? "↑" : "↓"} ${Math.abs(change).toFixed(2)}%` : "—";
  heading.append(el("span", "market-change " + (change >= 0 ? "positive" : "negative"), changeLabel));
  wrapper.append(heading);
  const value = el("div", "market-card-value", `${card.currency || ""} ${formatInformationNumber(card.last, 2)}`.trim());
  wrapper.append(value, renderInformationChart(card, colour));
  return wrapper;
}
function renderOilCard(cards) {
  const root = document.querySelector("#oil-card");
  if (!root) return;
  root.replaceChildren();
  const available = (Array.isArray(cards) ? cards : []).filter(card => card && card.available);
  if (available.length < 1) {
    root.hidden = false;
    root.append(el("strong", "oil-heading", "Crude oil"), el("span", "information-state", "Unavailable"));
    return;
  }
  root.hidden = false;
  const heading = el("div", "oil-heading");
  heading.append(el("strong", "", "Crude oil"), el("span", "oil-legend", "WTI · Brent"));
  root.append(heading);
  const chart = el("div", "oil-chart-row");
  const labels = el("div", "oil-series-labels");
  available.forEach((card, index) => {
    const label = el("span", "oil-series-label", `${card.label}: ${card.currency || "USD"} ${formatInformationNumber(card.last, 2)}`);
    label.style.setProperty("--series-colour", index === 0 ? "#69d5d2" : "#e1b879");
    labels.append(label);
  });
  chart.append(labels, renderMultiInformationChart(available));
  root.append(chart);
}
function renderInformation(payload) {
  const weather = payload?.weather || {};
  const weatherState = document.querySelector("#weather-state");
  const currentRoot = document.querySelector("#weather-current");
  const forecastRoot = document.querySelector("#weather-forecast");
  const weatherProvenance = document.querySelector("#weather-provenance");
  const weatherSource = document.querySelector("#weather-source");
  const weatherMapLink = document.querySelector("#weather-map-link");
  if (weatherState && currentRoot && forecastRoot) {
    currentRoot.replaceChildren();
    forecastRoot.replaceChildren();
    if (!weather.available) {
      weatherState.hidden = false;
      weatherState.textContent = weather.message || "Weather is unavailable right now.";
      currentRoot.hidden = true;
      forecastRoot.hidden = true;
    } else {
      weatherState.hidden = true;
      currentRoot.hidden = false;
      const current = weather.current || {};
      const temperature = el("strong", "weather-temperature", `${formatInformationNumber(current.temperature, 0)}°C`);
      const summary = el("div", "weather-summary");
      summary.append(el("strong", "", current.label || "Conditions unavailable"), el("span", "", `Feels like ${formatInformationNumber(current.apparent_temperature, 0)}° · Humidity ${formatInformationNumber(current.humidity, 0)}%`));
      currentRoot.append(temperature, summary);
      const forecast = Array.isArray(weather.forecast) ? weather.forecast : [];
      forecast.forEach(day => {
        const item = el("div", "forecast-day");
        item.append(el("strong", "", formatInformationDate(day.date, {weekday: "short"})), el("span", "", `${formatInformationNumber(day.high, 0)}° / ${formatInformationNumber(day.low, 0)}°`), el("small", "", day.label || "—"));
        forecastRoot.append(item);
      });
      forecastRoot.hidden = !forecast.length;
    }
  }
  if (weatherProvenance && weatherSource && weatherMapLink) {
    const location = weather.location || {};
    const latitude = Number(location.latitude);
    const longitude = Number(location.longitude);
    const accuracy = Number(weather.accuracy_m);
    const hasLocation = weather.available && Number.isFinite(latitude) && Number.isFinite(longitude);
    const updatedAt = payload?.updated_at ? new Date(payload.updated_at) : null;
    const updatedLabel = updatedAt && !Number.isNaN(updatedAt.getTime())
      ? `Updated ${updatedAt.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}`
      : "Updated —";
    const accuracyLabel = Number.isFinite(accuracy) ? `±${Math.round(accuracy)} m` : "accuracy unavailable";
    const providerLabel = weather.provider ? `${weather.provider}${weather.cached ? " · cached" : ""}` : "Weather provider unavailable";
    weatherSource.textContent = hasLocation
      ? `Lat ${latitude.toFixed(3)} · Lon ${longitude.toFixed(3)} · ${accuracyLabel} · ${providerLabel} · ${updatedLabel}`
      : "";
    weatherProvenance.hidden = !hasLocation;
    weatherMapLink.hidden = !hasLocation;
    if (hasLocation) {
      const mapUrl = new URL("https://www.openstreetmap.org/");
      const lat = latitude.toFixed(3);
      const lon = longitude.toFixed(3);
      mapUrl.searchParams.set("mlat", lat);
      mapUrl.searchParams.set("mlon", lon);
      mapUrl.hash = `map=12/${lat}/${lon}`;
      weatherMapLink.href = mapUrl.toString();
    } else {
      weatherMapLink.removeAttribute("href");
    }
  }
  const markets = payload?.markets || {};
  const cardsRoot = document.querySelector("#market-cards");
  if (cardsRoot) {
    cardsRoot.replaceChildren();
    const cards = Array.isArray(markets.cards) ? markets.cards : [];
    if (!cards.length) cardsRoot.append(el("div", "information-state", markets.message || "Market data is unavailable right now."));
    else cards.forEach(card => cardsRoot.append(renderMarketCard(card)));
  }
  renderOilCard(markets.oil);
  const source = document.querySelector("#market-source");
  if (source) {
    source.hidden = !markets.provider;
    source.textContent = markets.provider ? `${markets.provider}${markets.cached ? " · cached" : ""}` : "";
  }
  const updated = document.querySelector("#market-updated");
  if (updated && payload?.updated_at) updated.textContent = new Date(payload.updated_at).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}
async function loadInformation(force = false) {
  const query = new URLSearchParams();
  if (state.coordinates) {
    query.set("latitude", String(state.coordinates.latitude));
    query.set("longitude", String(state.coordinates.longitude));
    if (Number.isFinite(state.coordinates.accuracy)) query.set("accuracy", String(state.coordinates.accuracy));
  }
  if (force) query.set("refresh", "true");
  try {
    renderInformation(await getJson("/api/home/information?" + query.toString()));
  } catch (error) {
    renderInformation({weather: {available: false, message: "Information is unavailable right now."}, markets: {cards: [], oil: [], message: error.message}});
  }
}
function requestLocalWeather() {
  if (!navigator.geolocation) {
    loadInformation();
    return;
  }
  navigator.geolocation.getCurrentPosition(position => {
    state.coordinates = {latitude: position.coords.latitude, longitude: position.coords.longitude, accuracy: position.coords.accuracy};
    loadInformation();
  }, () => loadInformation(), {enableHighAccuracy: false, maximumAge: 900000, timeout: 6000});
}
const SIGNAL_SECTIONS = [
  ["Main News Feed", "Main News Feed", "The wider world, distilled locally."],
  ["Thailand Focus", "Thailand Focus", "Thailand news and local-interest signals from the existing producer path."],
  ["AI Watch", "AI Watch", "AI, automation, models and the tools changing the workshop."],
  ["Watchlist", "Watchlist", "Topics you are monitoring for future local collection."]
];
const SIGNAL_CATEGORY_NAMES = new Set(SIGNAL_SECTIONS.map(section => section[0]));
const MAX_SIGNALS_PER_SECTION = 20;
const INITIAL_SIGNALS_PER_SECTION = 10;

function inferSignalCategory(item) {
  const declared = String(item?.category || "").trim();
  if (SIGNAL_CATEGORY_NAMES.has(declared)) return declared;
  const text = `${item?.label || ""} ${item?.summary || ""} ${item?.source || ""}`.toLowerCase();
  if (/thailand|thai|bangkok|phuket|pattaya|immigration|visa|baht|expat/.test(text)) return "Thailand Focus";
  if (/artificial intelligence|\bai\b|machine learning|llm|openai|anthropic|google deepmind|hacker news|ars technica|automation|robot/.test(text)) return "AI Watch";
  return "Main News Feed";
}

function displaySignalSummary(value) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  if (text.length <= 240) return text;
  const sentences = text.match(/[^.!?]+[.!?](?:\s|$)/g) || [];
  let result = "";
  for (const sentence of sentences) {
    if ((result + sentence).trim().length > 240) break;
    result += sentence;
  }
  if (result.trim()) return result.trim();
  return text.slice(0, 237).replace(/\s+\S*$/, "").trim() + "…";
}

function positionSignalDetails(anchor, popover) {
  if (!anchor.isConnected) return false;
  const anchorRect = anchor.getBoundingClientRect();
  if (!anchorRect.width || !anchorRect.height) return false;
  const viewport = window.visualViewport || {};
  const viewportWidth = Number(viewport.width) || window.innerWidth;
  const viewportHeight = Number(viewport.height) || window.innerHeight;
  const popoverRect = popover.getBoundingClientRect();
  const positioner = window.calculateSignalPopoverPosition;
  if (typeof positioner !== "function") return false;
  const position = positioner(
    anchorRect,
    {width: popoverRect.width, height: popoverRect.height},
    {width: viewportWidth, height: viewportHeight},
    {margin: 12, gap: 8},
  );
  popover.style.width = `${position.width}px`;
  popover.style.maxHeight = `${position.maxHeight}px`;
  popover.style.left = `${position.left}px`;
  popover.style.top = `${position.top}px`;
  popover.style.right = "auto";
  popover.style.bottom = "auto";
  popover.style.transform = "none";
  return true;
}

function renderSignalCard(item) {
  const card = el("article", "signal-card " + (item.tone || "quiet"));
  card.dataset.signalId = item.signal_id || "";
  if (item.article_id) card.dataset.articleId = item.article_id;
  const validUrl = item.url && /^https?:\/\//i.test(item.url);
  const body = el("div", "signal-card-body");
  const title = el("h3", "signal-card-title", item.label || "Signal");
  const summary = el("p", "signal-summary", displaySignalSummary(item.summary || item.detail || ""));
  const discovery = item.provenance && typeof item.provenance === "object" ? item.provenance.discovery : null;
  const sourceCount = Number(discovery && discovery.source_count || 0);
  const watchlistTopics = Array.isArray(item.watchlist_matches)
    ? item.watchlist_matches.map(match => typeof match === "string" ? match : match && match.topic).filter(Boolean)
    : [];
  const semanticMatches = Array.isArray(item.semantic_matches) ? item.semantic_matches.filter(match => match && match.interest) : [];
  const sourceNames = Array.isArray(discovery && discovery.source_names)
    ? discovery.source_names.filter(Boolean)
    : [];
  const rankScore = Number(discovery && discovery.rank_score != null ? discovery.rank_score : item.rank_score);
  const category = item.category || (discovery && discovery.discovery_category) || "";
  const published = item.published_at ? new Date(item.published_at) : null;
  const collected = item.collected_at || (discovery && discovery.first_seen_at);
  const lastSeen = discovery && discovery.last_seen_at;
  const formatDate = value => {
    const date = value ? new Date(value) : null;
    return date && !Number.isNaN(date.getTime())
      ? date.toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"})
      : "";
  };
  const details = el("div", "signal-details-popover");
  details.hidden = true;
  details.setAttribute("role", "tooltip");
  const addDetail = (label, value, className = "") => {
    if (!value) return;
    const row = el("div", "signal-detail-row" + (className ? " " + className : ""));
    row.append(el("strong", "", label), el("span", "", value));
    details.append(row);
  };
  const why = semanticMatches.length
    ? semanticMatches.slice(0, 2).map(match => `${match.interest} · semantic ${Number(match.semantic_score || 0).toFixed(2)}`).join(" · ")
    : item.why_appeared;
  addDetail("Why this appeared", why);
  if (!item.article_id && Number.isFinite(rankScore)) addDetail("Rank score", rankScore.toFixed(3));
  addDetail("Original source", sourceNames.join(", ") || item.source || "Ariadne Discovery Engine");
  if (item.article_id) addDetail("Article reference", item.article_id);
  if (Number.isFinite(sourceCount) && sourceCount > 0) addDetail("Coverage", `${sourceCount} source${sourceCount === 1 ? "" : "s"}`);
  if (watchlistTopics.length) addDetail("Watchlist", watchlistTopics.join(", "), "signal-watchlist-match");
  if (formatDate(collected)) addDetail("Collected", formatDate(collected));
  if (formatDate(published)) addDetail("Published", formatDate(published));
  if (formatDate(lastSeen)) addDetail("Last seen", formatDate(lastSeen));
  if (category) addDetail("Discovery category", category);
  addDetail("Cache status", item.stale ? "Cached" : "Current");
  if (item.content_status || item.article_status) addDetail("Content status", item.content_status || item.article_status);
  const info = el("div", "signal-info");
  const infoButton = el("button", "signal-info-button", "i");
  infoButton.type = "button";
  infoButton.setAttribute("aria-label", "Show signal details");
  infoButton.setAttribute("aria-expanded", "false");
  let hideDetailsTimer = null;
  const repositionDetails = () => {
    if (!details.hidden) positionSignalDetails(infoButton, details);
  };
  const showDetails = () => {
    if (hideDetailsTimer) window.clearTimeout(hideDetailsTimer);
    if (details.parentElement !== document.body) document.body.append(details);
    details.classList.add("signal-details-floating", "signal-details-positioning");
    details.hidden = false;
    if (!positionSignalDetails(infoButton, details)) {
      details.hidden = true;
      details.classList.remove("signal-details-floating", "signal-details-positioning");
      if (details.parentElement !== info) info.append(details);
      return;
    }
    details.classList.remove("signal-details-positioning");
    infoButton.setAttribute("aria-expanded", "true");
    window.addEventListener("resize", repositionDetails);
    window.addEventListener("scroll", repositionDetails, true);
  };
  const scheduleHideDetails = () => {
    if (hideDetailsTimer) window.clearTimeout(hideDetailsTimer);
    hideDetailsTimer = window.setTimeout(() => {
      window.removeEventListener("resize", repositionDetails);
      window.removeEventListener("scroll", repositionDetails, true);
      details.hidden = true;
      details.classList.remove("signal-details-floating", "signal-details-positioning");
      details.style.removeProperty("width");
      details.style.removeProperty("max-height");
      details.style.removeProperty("left");
      details.style.removeProperty("top");
      details.style.removeProperty("right");
      details.style.removeProperty("bottom");
      details.style.removeProperty("transform");
      if (details.parentElement !== info) info.append(details);
      infoButton.setAttribute("aria-expanded", "false");
    }, 160);
  };
  info.addEventListener("mouseenter", showDetails);
  info.addEventListener("mouseleave", scheduleHideDetails);
  details.addEventListener("mouseenter", showDetails);
  details.addEventListener("mouseleave", scheduleHideDetails);
  infoButton.addEventListener("focus", showDetails);
  infoButton.addEventListener("blur", scheduleHideDetails);
  info.append(infoButton, details);
  body.append(title, summary);
  const fallback = () => el("div", "signal-image signal-image-placeholder", "✦");
  const imageUrl = item.image_url && /^https?:\/\//i.test(item.image_url) ? item.image_url : "";
  if (imageUrl) {
    const image = el("img", "signal-image");
    image.src = imageUrl;
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    image.addEventListener("error", () => image.replaceWith(fallback()), {once: true});
    card.append(image);
  } else card.append(fallback());
  card.append(body);
  if (validUrl) {
    const sourceLabel = item.source && item.source !== "Ariadne Discovery Engine"
      ? item.source
      : sourceNames.join(", ") || "Original source";
    const sourceLink = el("a", "signal-source-link", `${sourceLabel} ↗`);
    sourceLink.href = item.url;
    sourceLink.target = "_blank";
    sourceLink.rel = "noopener noreferrer";
    sourceLink.title = "Open original source";
    body.append(sourceLink);
  }
  const newsArticleCard = item.article_context === "news" || (!item.signal_id && item.article_id);
  if (newsArticleCard) {
    const actions = el("div", "signal-card-actions news-card-actions");
    const feedback = el("div", "signal-feedback");
    const feedbackValues = [["useful", "Useful", "👍"], ["interesting", "More like this", "❤️"], ["not_useful", "Not interested", "👎"]];
    for (const [value, label, emoji] of feedbackValues) {
      const button = el("button", "feedback-button news-reaction", emoji);
      button.type = "button";
      button.dataset.value = value;
      button.setAttribute("aria-label", `${label} article`);
      button.title = `${label} · click again to remove`;
      button.setAttribute("aria-pressed", String(item.feedback?.value === value));
      if (item.feedback && item.feedback.value === value) button.classList.add("selected");
      button.addEventListener("click", () => {
        submitNewsFeedback(item.article_id, button.classList.contains("selected") ? "" : value, card, feedback);
      });
      feedback.append(button);
    }
    feedback.append(el("span", "feedback-status"));

    const tldrButton = el("button", "feedback-button tldr-button", "TLDR");
    tldrButton.type = "button";
    tldrButton.setAttribute("aria-label", `Open a 200 to 300 word summary of ${item.label || "this article"}`);
    tldrButton.addEventListener("click", () => openNewsArticle(item.article_id, "tldr_opened", tldrButton, feedback, TLDR_PROMPT));
    feedback.append(tldrButton);

    const discussion = el("div", "signal-promotion");
    const discussButton = el("button", "think-button", "Think with Ariadne");
    discussButton.type = "button";
    discussButton.setAttribute("aria-label", `Discuss ${item.label || "this article"} with Ariadne`);
    const discussionStatus = el("span", "promotion-status");
    discussButton.addEventListener("click", () => openNewsArticle(item.article_id, "discussion_opened", discussButton, discussionStatus));
    discussion.append(discussButton, discussionStatus);
    actions.append(feedback, info, discussion);
    card.append(actions);
  } else if (item.signal_id) {
    const actions = el("div", "signal-card-actions");
    const feedback = el("div", "signal-feedback");
    feedback.append(el("span", "feedback-label", "Your take"));
    const feedbackValues = [["useful", "Useful"], ["interesting", "Interesting"]];
    for (const [value, label] of feedbackValues) {
      const button = el("button", "feedback-button", label);
      button.type = "button";
      button.dataset.value = value;
      button.setAttribute("aria-label", `${label} signal`);
      if (item.feedback && item.feedback.value === value) button.classList.add("selected");
      button.addEventListener("click", () => {
        if (button.classList.contains("selected")) return;
        submitSignalFeedback(item.signal_id, value, card, feedback);
      });
      feedback.append(button);
    }
    feedback.append(el("span", "feedback-status"));

    const tldrButton = el("button", "feedback-button tldr-button", "TLDR");
    tldrButton.type = "button";
    tldrButton.setAttribute("aria-label", `Open a 200 to 300 word summary of ${item.label || "this signal"}`);
    tldrButton.addEventListener("click", () => openSignalTldr(item.signal_id, tldrButton, feedback));
    feedback.append(tldrButton);

    const promotion = el("div", "signal-promotion");
    const thinkButton = el("button", "think-button", "Think with Ariadne");
    thinkButton.type = "button";
    thinkButton.setAttribute("aria-label", `Promote ${item.label || "this signal"} into the Knowledge Vault`);
    thinkButton.disabled = state.signalArticleBusy.has(item.signal_id);
    const promotionStatus = el("span", "promotion-status");
    if (thinkButton.disabled) promotionStatus.textContent = "Reading source article…";
    thinkButton.addEventListener("click", () => promoteSignalToVault(item.signal_id, thinkButton, promotionStatus));
    promotion.append(thinkButton, promotionStatus);
    actions.append(feedback, info, promotion);
    card.append(actions);
  }
  return card;
}

function renderToday(items) {
  if (typeof state !== "undefined" && state.newsHistoryView && !state.renderingHistory) return;
  if (state.signalView === "following") return;
  const root = document.querySelector("#today-list");
  const count = document.querySelector("#signal-count");
  const scrollTop = root.scrollTop;
  const cards = (items || []).filter(item => item && typeof item === "object" && item.content_ready === 1).map(item => ({
    ...item,
    // Home cards are the local NewsBriefingCache projection.  Keep the
    // article_id contract explicit so ordinary reading cannot fall through to
    // the legacy signal promotion path.
    signal_id: "",
    article_id: item.article_id || "",
    article_context: item.article_id ? "news" : (item.article_context || "news"),
    label: item.label || item.title || "Article",
    url: item.url || item.canonical_url || "",
    source: item.source || item.source_name || "",
  }));
  // Keep the reading session stable: polling only appends unseen articles.
  // A page reload creates a new grid and applies the latest server ranking.
  let grid = root.querySelector(".signal-section-grid");
  if (!grid) {
    root.querySelector(".loading-row")?.remove?.();
    grid = el("div", "signal-section-grid");
    root.append(grid);
  }
  const seen = new Set(Array.from(grid.children, card => card.dataset.discoveryKey));
  cards.forEach(item => {
    const key = item.article_id || item.url;
    if (!key || seen.has(key)) return;
    const card = renderSignalCard(item);
    card.dataset.discoveryKey = key;
    grid.append(card);
    seen.add(key);
  });
  if (count) count.textContent = `${grid.children.length} cached articles`;
  root.scrollTop = Math.min(scrollTop, Math.max(0, root.scrollHeight - root.clientHeight));
}

function renderFollowingPublication(item, destinationNames) {
  const card = el("article", "signal-card following-card");
  const imageUrl = item.image_url && /^https:\/\//i.test(item.image_url) ? item.image_url : "";
  const image = imageUrl ? el("img", "signal-image") : el("div", "signal-image signal-image-placeholder", "✦");
  if (imageUrl) {
    image.src = imageUrl;
    image.alt = "";
    image.loading = "lazy";
    image.referrerPolicy = "no-referrer";
    image.addEventListener("error", () => image.replaceWith(el("div", "signal-image signal-image-placeholder", "✦")), {once: true});
  }
  const body = el("div", "signal-card-body");
  const title = el("h3", "signal-card-title", item.title || "Untitled video");
  const destination = destinationNames.get(item.destination) || item.destination || "News Service";
  const creator = item.creator || "YouTube creator";
  const summary = item.summary || "";
  const meta = el("p", "following-publication-meta", `${creator} · ${destination}`);
  body.append(title, meta);
  if (summary) body.append(el("p", "signal-summary", summary));
  const date = item.published_at ? new Date(item.published_at) : null;
  if (date && !Number.isNaN(date.getTime())) {
    body.append(el("p", "following-publication-date", date.toLocaleString([], {month:"short", day:"numeric", year:"numeric", hour:"2-digit", minute:"2-digit"})));
  }
  if (item.original_url && /^https:\/\//i.test(item.original_url)) {
    const link = el("a", "signal-source-link", "Watch on YouTube ↗");
    link.href = item.original_url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.title = "Open original YouTube video";
    body.append(link);
  }
  if (item.discord_status) body.append(el("p", "following-publication-status", `Discord: ${item.discord_status}`));
  card.append(image, body);
  return card;
}

async function renderFollowingPublications() {
  const requestSequence = ++followingRequestSequence;
  const root = document.querySelector("#today-list");
  const count = document.querySelector("#signal-count");
  const select = document.querySelector("#following-destination");
  root.replaceChildren(el("div", "loading-row", "Reading cached publications…"));
  try {
    const destinationResult = await getJson("/api/news-service/destinations");
    if (state.signalView !== "following" || requestSequence !== followingRequestSequence) return;
    const destinationNames = new Map((destinationResult.destinations || []).map(item => [item.id, item.name]));
    const previous = select.value || "all";
    select.replaceChildren(el("option", "", "All destinations"));
    select.options[0].value = "all";
    for (const item of destinationResult.destinations || []) {
      const option = el("option", "", item.name || item.id);
      option.value = item.id;
      select.append(option);
    }
    select.value = Array.from(select.options).some(option => option.value === previous) ? previous : "all";
    const result = await getJson("/api/news-service/publications?category=" + encodeURIComponent(select.value));
    if (state.signalView !== "following" || requestSequence !== followingRequestSequence) return;
    const publications = Array.isArray(result.publications) ? result.publications : [];
    const list = el("div", "following-publication-list");
    if (publications.length) {
      publications.forEach(item => list.append(renderFollowingPublication(item, destinationNames)));
      count.textContent = `${publications.length} cached videos`;
    } else {
      list.append(el("p", "signal-section-empty", "No cached videos for this destination yet."));
      count.textContent = "0 cached videos";
    }
    root.replaceChildren(list);
  } catch (error) {
    if (state.signalView !== "following" || requestSequence !== followingRequestSequence) return;
    root.replaceChildren(el("p", "signal-section-empty", `Cached publications are unavailable: ${error.message}`));
    count.textContent = "Cache unavailable";
  }
}

async function switchSignalView(view) {
  if (view === state.signalView) return;
  const root = document.querySelector("#today-list");
  const heading = document.querySelector("#today-heading");
  const description = document.querySelector("#signal-description");
  const count = document.querySelector("#signal-count");
  const discoverButton = document.querySelector("#signal-view-discover");
  const followingButton = document.querySelector("#signal-view-following");
  const following = view === "following";
  if (following) {
    const content = document.createDocumentFragment();
    while (root.firstChild) content.append(root.firstChild);
    discoverViewSnapshot = {content, heading: heading.textContent, description: description.textContent, count: count.textContent, scrollTop: root.scrollTop};
  }
  state.signalView = following ? "following" : "discover";
  if (!following) followingRequestSequence += 1;
  discoverButton.classList.toggle("selected", !following);
  discoverButton.setAttribute("aria-pressed", String(!following));
  followingButton.classList.toggle("selected", following);
  followingButton.setAttribute("aria-pressed", String(following));
  document.querySelector("#news-seen").hidden = following;
  document.querySelector("#following-destination-wrap").hidden = !following;
  document.querySelector("#following-manage").hidden = !following;
  if (following) {
    heading.textContent = "Following";
    description.textContent = "Latest videos collected from your followed YouTube sources. These cards are read from Ariadne’s local News Service cache.";
    await renderFollowingPublications();
    return;
  }
  heading.textContent = discoverViewSnapshot?.heading || "Discover";
  description.textContent = discoverViewSnapshot?.description || "Curated from your connected sources. Click any article to open a full analysis in a new chat.";
  count.textContent = discoverViewSnapshot?.count || count.textContent;
  if (discoverViewSnapshot) {
    root.replaceChildren(discoverViewSnapshot.content);
    root.scrollTop = discoverViewSnapshot.scrollTop;
  }
  discoverViewSnapshot = null;
}
function renderAdaptive(payload) {
  const root = document.querySelector("#adaptive-summary");
  if (!root) return;
  const profile = payload?.learned_preferences || {};
  const interests = Array.isArray(payload?.interests) ? payload.interests : [];
  const entries = [
    ...(Array.isArray(profile.sources) ? profile.sources : []).slice(0, 3),
    ...(Array.isArray(profile.interests) ? profile.interests : []).slice(0, 3),
  ];
  root.replaceChildren();
  if (payload?.semantic?.state && payload.semantic.state !== "healthy") root.append(el("p", "adaptive-warning", `Semantic matching ${payload.semantic.state}: ${payload.semantic.error || "raw signals remain available"}.`));
  if (entries.length) {
    for (const entry of entries) {
      const row = el("div", "adaptive-row");
      row.append(el("strong", "", entry.label || "Preference"), el("span", "", `${entry.state || "evidence"} · ${entry.evidence_count || 0} signal${entry.evidence_count === 1 ? "" : "s"}`));
      root.append(row);
    }
  } else root.append(el("p", "quiet", interests.length ? `${interests.length} active interest${interests.length === 1 ? "" : "s"}; reactions will build the evidence profile.` : "No learned preferences yet. Your news reactions will teach Ariadne gradually."));
  const response = payload?.response_preferences || {};
  const ratings = response.ratings || {};
  const ratingTotal = Object.values(ratings).reduce((total, value) => total + Number(value || 0), 0);
  const commentTotal = Number(response.comment_count || 0) + Number(response.tag_comment_count || 0);
  if (ratingTotal || commentTotal) root.append(el("p", "adaptive-response-evidence", `Answer-style evidence: ${ratingTotal} response rating${ratingTotal === 1 ? "" : "s"} · ${commentTotal} comment${commentTotal === 1 ? "" : "s"}.`));
  const tagCounts = response.tag_counts || {};
  const tagSummary = Object.entries({like: "Like", insightful: "Insightful", clear: "Clear", engaging: "Engaging", dry: "Dry", repetitive: "Repetitive", overreaching: "Overreaching"})
    .filter(([tag]) => Number(tagCounts[tag] || 0) > 0)
    .map(([tag, label]) => `${label} ${Number(tagCounts[tag])}`);
  if (tagSummary.length) root.append(el("p", "adaptive-response-evidence", `Response signals: ${tagSummary.join(" · ")} · ${Number(response.tag_response_count || 0)} rated responses.`));
  const memories = Array.isArray(payload?.interaction_memories)
    ? payload.interaction_memories.filter(item => ["candidate", "approved"].includes(item?.status)) : [];
  root.append(el("strong", "adaptive-memory-heading", "Interaction memories"));
  if (!memories.length) root.append(el("p", "quiet", "No behavioral lessons are approved. Propose one from response feedback, then review it here."));
  for (const memory of memories.slice(0, 8)) {
    const card = el("div", "adaptive-memory");
    card.append(el("p", "adaptive-memory-lesson", memory.lesson || ""));
    const source = memory.source || {};
    const provenance = Array.isArray(source.evidence)
      ? `feedback pattern from ${source.evidence.length} responses`
      : `source ${String(source.chat_id || "").slice(0, 8)}/${String(source.message_id || "").slice(0, 8)}`;
    card.append(el("span", "adaptive-memory-meta", `${memory.status} · ${memory.scope || "general"} · ${provenance}`));
    const actions = el("div", "adaptive-memory-actions");
    if (memory.status === "candidate") {
      actions.append(memoryActionButton("Approve", () => updateInteractionMemory({action: "approve", memory_id: memory.memory_id})),
        memoryActionButton("Remove", () => updateInteractionMemory({action: "remove", memory_id: memory.memory_id})));
    } else if (memory.status === "approved") {
      actions.append(memoryActionButton("Correct", async () => {
        const lesson = window.prompt("Correct this interaction memory. The correction will wait for review.", memory.lesson || "");
        if (lesson && lesson.trim()) await updateInteractionMemory({action: "correct", memory_id: memory.memory_id, lesson: lesson.trim(), scope: memory.scope || "general"});
      }), memoryActionButton("Remove", () => updateInteractionMemory({action: "remove", memory_id: memory.memory_id})));
    }
    card.append(actions);
    root.append(card);
  }
}
function memoryActionButton(label, action) {
  const button = el("button", "adaptive-memory-action", label);
  button.type = "button";
  button.addEventListener("click", () => { void action(); });
  return button;
}
async function updateInteractionMemory(payload) {
  const result = await postWithSessionRecovery("/api/home/interaction-memories", {session_id: state.sessionId, ...payload});
  if (!result.ok) throw new Error(result.message || "Interaction memory was not saved.");
  renderAdaptive(await getJson("/api/home/adaptive"));
  return result;
}
async function submitNewsFeedback(articleId, value, card, feedbackRoot) {
  if (!state.sessionId && !(await startSession())) return;
  const buttons = Array.from(feedbackRoot.querySelectorAll("button"));
  const status = feedbackRoot.querySelector(".feedback-status");
  buttons.forEach(button => { button.disabled = true; });
  if (status) status.textContent = "Saving…";
  try {
    const result = await postWithSessionRecovery("/api/home/news/feedback", {
      session_id: state.sessionId, article_id: articleId, feedback: value, event_id: crypto.randomUUID(),
    });
    if (!result.ok || !result.persisted_locally) throw new Error(result.message || "The local journal did not confirm saving.");
    buttons.filter(button => button.dataset.value).forEach(button => {
      const selected = button.dataset.value === result.feedback;
      button.classList.toggle("selected", selected);
      button.setAttribute("aria-pressed", String(selected));
    });
    feedbackRoot.title = "";
    if (status) status.textContent = result.feedback ? "Seen · saved" : "Removed · still seen";
    void getJson("/api/home/adaptive").then(renderAdaptive).catch(() => {});
  } catch (error) {
    if (status) status.textContent = "Not saved";
    feedbackRoot.title = error.message || "Feedback could not be saved locally.";
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}
function showArticleLaunchState(newTabWindow, title = "Preparing article · Ariadne") {
  if (!newTabWindow || newTabWindow.closed) return;
  const launchDocument = newTabWindow.document;
  launchDocument.title = title;
  launchDocument.documentElement.innerHTML = `
    <head>
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <title>${title}</title>
      <link rel="icon" href="/favicon.svg" type="image/svg+xml">
      <style>
        :root { color-scheme: dark; }
        * { box-sizing: border-box; }
        html, body { min-height: 100%; margin: 0; }
        body {
          display: grid;
          place-items: center;
          padding: 24px;
          color: #edf7f7;
          font: 16px/1.5 "Segoe UI", Inter, system-ui, sans-serif;
          background: linear-gradient(rgba(3,10,24,.78), rgba(3,8,18,.9)), url("/ariadne-network-backdrop.png") center/cover fixed, #030712;
        }
        .launch-card {
          width: min(680px, 100%);
          padding: 32px;
          border: 1px solid rgba(105,213,210,.3);
          border-radius: 18px;
          background: linear-gradient(145deg, rgba(16,38,51,.94), rgba(8,23,32,.96));
          box-shadow: 0 24px 80px rgba(0,0,0,.45);
        }
        .launch-brand { display: flex; align-items: center; gap: 12px; color: #69d5d2; font-weight: 800; letter-spacing: 2px; text-transform: uppercase; font-size: 11px; }
        .launch-mark { width: 38px; height: 38px; display: grid; place-items: center; border: 1px solid #69d5d2; border-radius: 12px; background: rgba(105,213,210,.08); font-size: 22px; }
        h1 { margin: 24px 0 8px; font-size: clamp(24px, 4vw, 34px); line-height: 1.15; }
        p { margin: 0; color: #a9c0ca; }
        .launch-progress { height: 7px; margin-top: 26px; overflow: hidden; border-radius: 99px; background: #142936; }
        .launch-progress span { display: block; width: 38%; height: 100%; border-radius: inherit; background: linear-gradient(90deg, #d8a86e, #69d5d2, #d8a86e); background-size: 220% 100%; animation: move 1.8s ease-in-out infinite; }
        .launch-note { display: block; margin-top: 12px; color: #78919d; font-size: 12px; }
        @keyframes move { 0% { transform: translateX(-120%); background-position: 0 0; } 100% { transform: translateX(300%); background-position: 220% 0; } }
      </style>
    </head>
    <body>
      <main class="launch-card" aria-live="polite">
        <div class="launch-brand"><span class="launch-mark">✦</span><span>Ariadne</span></div>
        <h1>Preparing article…</h1>
        <p>Opening the local Ariadne chat and checking Hera’s article cache.</p>
        <div class="launch-progress" aria-hidden="true"><span></span></div>
        <small class="launch-note">This window will continue automatically.</small>
      </main>
    </body>`;
}
async function openNewsArticle(articleId, action, button, statusRoot, prompt = "") {
  if (!articleId || button.disabled) return;
  const articleStartedAt = Date.now();
  const status = statusRoot.querySelector(".feedback-status, .promotion-status");
  const newTabWindow = window.open("about:blank", "_blank");
  if (!newTabWindow) {
    if (status) status.textContent = "Could not open chat";
    button.title = "The browser blocked the new chat tab.";
    return;
  }
  showArticleLaunchState(newTabWindow, action === "tldr_opened" ? "Preparing TLDR · Ariadne" : "Preparing article · Ariadne");
  if (!state.sessionId && !(await startSession())) {
    if (!newTabWindow.closed) newTabWindow.close();
    return;
  }
  button.disabled = true;
  if (status) status.textContent = action === "tldr_opened" ? "Opening TLDR…" : "Opening discussion…";
  try {
    await openFreshChat({articleId, articleAction: action, articleStartedAt, prompt, newTabWindow});
  } catch (error) {
    if (!newTabWindow.closed) newTabWindow.close();
    button.disabled = false;
    if (status) status.textContent = "Could not open chat";
    button.title = error.message || "The article chat could not be opened.";
  }
}
async function submitSignalFeedback(signalId, value, card, feedbackRoot) {
  if (!state.sessionId) return;
  const buttons = Array.from(feedbackRoot.querySelectorAll("button"));
  const status = feedbackRoot.querySelector(".feedback-status");
  buttons.forEach(button => { button.disabled = true; });
  if (status) status.textContent = "Saving…";
  try {
    const result = await postWithSessionRecovery("/api/home/signals/feedback", {session_id: state.sessionId, signal_id: signalId, feedback: value});
    if (!result.ok) throw new Error(result.message || "Signal feedback was not saved.");
    buttons.forEach(button => button.classList.toggle("selected", button.dataset.value === value));
    if (status) status.textContent = "Saved";
  } catch (error) {
    if (status) status.textContent = "Not saved";
  } finally {
    buttons.forEach(button => { button.disabled = false; });
  }
}
async function openSignalTldr(signalId, button, feedbackRoot) {
  if (!signalId || button.disabled) return;
  const tldrStartedAt = Date.now();
  const status = feedbackRoot.querySelector(".feedback-status");
  const newTabWindow = window.open("about:blank", "_blank");
  if (!newTabWindow) {
    if (status) status.textContent = "Could not open chat";
    button.title = "The browser blocked the new chat tab.";
    return;
  }
  showArticleLaunchState(newTabWindow, "Preparing TLDR · Ariadne");
  if (!state.sessionId && !(await startSession())) {
    if (!newTabWindow.closed) newTabWindow.close();
    return;
  }
  button.disabled = true;
  if (status) status.textContent = "Opening TLDR…";
  try {
    const result = await postWithSessionRecovery("/api/home/signals/interaction", {
      session_id: state.sessionId,
      signal_id: signalId,
      interaction: "tldr",
    });
    if (!result.ok) throw new Error(result.message || "The TLDR interaction was not recorded.");
  } catch (error) {
    // Tracking should not prevent the user from reaching the article chat.
    button.title = error.message || "TLDR tracking was unavailable.";
  }
  try {
    if (status) status.textContent = "Opening article chat…";
    await openFreshChat({signalId, prompt: TLDR_PROMPT, tldrStartedAt, newTabWindow});
  } catch (error) {
    if (!newTabWindow.closed) newTabWindow.close();
    button.disabled = false;
    if (status) status.textContent = "Could not open chat";
    button.title = error.message || "The TLDR chat could not be opened.";
  }
}
async function promoteSignalToVault(signalId, button, status, options = {}) {
  if (!CHAT_PAGE) {
    button.disabled = true;
    status.textContent = "Opening discussion…";
    const newTabWindow = window.open("about:blank", "_blank");
    if (!newTabWindow) {
      button.disabled = false;
      status.textContent = "Could not open chat";
      button.title = "The browser blocked the new chat tab.";
      return;
    }
    showArticleLaunchState(newTabWindow, "Preparing article · Ariadne");
    try {
      await openFreshChat({signalId, newTabWindow});
    } catch (error) {
      if (!newTabWindow.closed) newTabWindow.close();
      button.disabled = false;
      status.textContent = "Could not open chat";
      button.title = error.message || "The signal discussion could not be opened.";
    }
    return;
  }
  if (state.processing) {
    status.textContent = "Finish the current Ariadne response before changing article context.";
    return;
  }
  if (!state.sessionId || button.disabled) return;
  const mode = state.addArticleMode ? "add" : "replace";
  state.contextMutationInFlight = true;
  setContextMutationState(true);
  button.disabled = true;
  state.signalArticleBusy.add(signalId);
  status.textContent = "Opening discussion…";
  document.querySelector("#ask-status").textContent = "Opening discussion…";
  openAskAriadne();
  try {
    const result = await postWithSessionRecovery("/api/home/signals/promote", {session_id: state.sessionId, signal_id: signalId, mode});
    if (!result.ok) throw new Error(result.message || "The signal was not promoted.");
    if (!result.document) throw new Error("The source article was saved, but could not be attached to this conversation.");
    state.addArticleMode = false;
    renderAttachments(result.documents || [result.document]);
    button.classList.add("promoted");
    status.textContent = "Reading source article…";
    document.querySelector("#ask-status").textContent = "Reading source article… Signal context is ready; the full article is loading in the background.";
    if (options.monitor !== false) {
      watchSignalArticle(signalId, result.document.document_id, button, status);
    }
    return true;
  } catch (error) {
    state.signalArticleBusy.delete(signalId);
    status.textContent = "Not promoted";
    button.title = error.message || "The signal could not be promoted.";
    document.querySelector("#ask-status").textContent = "Could not read that source article: " + (error.message || "promotion failed");
    return false;
  } finally {
    state.contextMutationInFlight = false;
    setContextMutationState(false);
    button.disabled = state.signalArticleBusy.has(signalId);
  }
}
function watchSignalArticle(signalId, documentId, button, status) {
  const existing = state.signalArticlePollers.get(signalId);
  if (existing) window.clearTimeout(existing);
  const poll = async () => {
    try {
      const result = await postWithSessionRecovery("/api/home/signals/promote/status", {session_id: state.sessionId, chat_id: state.chatId, signal_id: signalId, document_id: documentId});
      const job = result.job || {};
      if (job.status === "loading") {
        status.textContent = job.message || "Reading source article…";
        document.querySelector("#ask-status").textContent = job.message || "Reading source article…";
        const timer = window.setTimeout(poll, 500);
        state.signalArticlePollers.set(signalId, timer);
        return;
      }
      state.signalArticleBusy.delete(signalId);
      state.signalArticlePollers.delete(signalId);
      replaceSignalArticleDocument(result.document);
      button.disabled = false;
      if (job.status === "ready") {
        status.textContent = job.message || "Source article ready.";
        button.title = job.article_cache && job.article_cache.status === "hit"
          ? "Source article loaded from Hera article cache."
          : "Source article cached in the Knowledge Vault.";
        document.querySelector("#ask-status").textContent = job.message || "Source article ready. Ask Ariadne has the Signal context and article evidence.";
      } else {
        status.textContent = "Signal context attached; article unavailable";
        button.title = job.message || "The source article was unavailable.";
        document.querySelector("#ask-status").textContent = job.message || "Source article unavailable; the stored Signal context remains available.";
      }
    } catch (error) {
      state.signalArticleBusy.delete(signalId);
      state.signalArticlePollers.delete(signalId);
      button.disabled = false;
      status.textContent = "Article status unavailable";
      document.querySelector("#ask-status").textContent = "Signal context remains attached, but article status could not be checked: " + error.message;
    }
  };
  const timer = window.setTimeout(poll, 200);
  state.signalArticlePollers.set(signalId, timer);
}
async function waitForSignalArticleReady(signalId) {
  const tldrStartedAt = Number(new URLSearchParams(window.location.search).get("tldr_started_at")) || 0;
  const started = Date.now();
  while (Date.now() - started < ARTICLE_FETCH_WATCHDOG_MS) {
    const result = await postWithSessionRecovery("/api/home/signals/promote/status", {
      session_id: state.sessionId,
      chat_id: state.chatId,
      signal_id: signalId,
    });
    replaceSignalArticleDocument(result.document);
    const job = result.job || {};
    if (job.status === "ready") {
      state.signalArticleBusy.delete(signalId);
      if (tldrStartedAt && Number.isFinite(Number(job.document_ready_at_ms))) {
        const elapsed = Math.max(0, Number(job.document_ready_at_ms) - tldrStartedAt);
        const cache = job.article_cache || {};
        document.querySelector("#ask-status").textContent = cache.status === "hit"
          ? `Cached article loaded · ${cache.retrieval_ms} ms (document ready ${elapsed} ms after TLDR click).`
          : job.message || `Source article ready ${elapsed} ms after TLDR click.`;
      }
      return true;
    }
    if (job.status === "unavailable") {
      state.signalArticleBusy.delete(signalId);
      const documentStatus = result.document && result.document.metadata && result.document.metadata.article_status;
      if (documentStatus === "unavailable") {
        document.querySelector("#ask-status").textContent = "The full source was unavailable; summarizing the published signal context instead.";
        return true;
      }
      document.querySelector("#ask-status").textContent = job.message || "The source article was unavailable.";
      return false;
    }
    document.querySelector("#ask-status").textContent = job.message || "Reading source article…";
    await new Promise(resolve => window.setTimeout(resolve, 500));
  }
  document.querySelector("#ask-status").textContent = "The source article took too long to load; the chat is ready when it finishes.";
  return false;
}
async function attachNewsArticleContext(articleId, action, articleStartedAt) {
  const status = document.querySelector("#ask-status");
  const prompt = new URLSearchParams(window.location.search).get("prompt") || "";
  if (status) status.textContent = action === "tldr_opened"
    ? "TLDR · Loading cached article from Hera…"
    : "Article discussion · Loading cached article from Hera…";
  try {
    const result = await postWithSessionRecovery("/api/home/news/article-context", {
      session_id: state.sessionId, article_id: articleId, action,
    });
    if (!result.ok || !result.document) throw new Error(result.message || "Hera returned no cached article.");
    const clickElapsed = articleStartedAt ? Math.max(0, Date.now() - articleStartedAt) : null;
    const retrievalMs = Number(result.retrieval && result.retrieval.retrieval_ms);
    const readyMs = Number(result.document_ready_ms);
    state.attachments = result.documents || [...state.attachments, result.document];
    const activeDocument = state.attachments.find(item => item.metadata && item.metadata.article_id === articleId);
    if (activeDocument) {
      activeDocument.metadata = {...activeDocument.metadata, interaction_action: action,
        cache_retrieval_ms: retrievalMs, click_ready_ms: clickElapsed ?? readyMs};
    }
    renderAttachments(state.attachments);
    const timing = Number.isFinite(retrievalMs) && Number.isFinite(readyMs)
      ? `Cached article loaded · ${retrievalMs} ms (document ready ${clickElapsed == null ? readyMs : clickElapsed} ms after click).`
      : "Cached article loaded and attached.";
    const actionLabel = action === "tldr_opened" ? "TLDR ready · " : "Article ready · ";
    const interactionNote = result.interaction_queued
      ? " Interaction recording is running in the background."
      : result.interaction_persisted === false ? " Interaction history could not be saved." : "";
    if (status) status.textContent = actionLabel + timing + interactionNote;
    return true;
  } catch (error) {
    if (status) status.textContent = `Article unavailable · ${error.message || "Hera cache retrieval failed"}. No publisher fetch was attempted.`;
    return false;
  }
}
function openAskAriadne() {
  document.body.classList.add("chat-expanded");
  const collapse = document.querySelector("#collapse-chat");
  if (collapse) collapse.hidden = false;
  const panel = document.querySelector(".ask-panel");
  if (panel) panel.scrollIntoView({block: "start", inline: "nearest", behavior: "smooth"});
  const input = document.querySelector("#ask-input");
  if (input) window.setTimeout(() => input.focus({preventScroll: true}), 0);
}
function renderActivity(items) {
  const root = document.querySelector("#activity-list");
  root.replaceChildren();
  const empty = document.querySelector("#activity-empty");
  if (!items || !items.length) { empty.hidden = false; return; }
  empty.hidden = true;
  const labels = {
    planner_fallback: "Planning fallback",
    vault_retrieval_performed: "Vault retrieval completed",
    document_analysis_performed: "Document analysis completed",
    chat_saved_to_inbox: "Saved to Inbox",
    signal_promoted_to_vault: "Signal promoted to Vault",
    chat_exported: "Chat exported",
    significant_error: "Ariadne needs attention",
  };
  for (const item of items) {
    const row = el("div", "activity-item");
    row.append(el("span", "signal-icon"), el("div", "activity-copy"));
    const timestamp = item.timestamp ? new Date(item.timestamp).toLocaleTimeString([], {hour:"2-digit", minute:"2-digit"}) : "";
    const source = item.source && item.source !== "Ariadne Home" ? " · " + item.source : "";
    row.lastChild.append(
      el("strong", "", labels[item.kind] || item.kind.replaceAll("_", " ")),
      el("span", "", (item.summary || "") + (timestamp ? " · " + timestamp : "") + source)
    );
    root.append(row);
  }
}
function localDateKey(value) {
  const date = new Date(value || 0);
  return Number.isNaN(date.getTime()) ? "older" : date.toLocaleDateString();
}

function parseQuickCaptureSubjectTags(raw, existing = []) {
  const tags = [...existing];
  const seen = new Set(tags.map(tag => tag.toLocaleLowerCase()));
  for (const item of String(raw || "").split(",")) {
    const value = item.trim().replace(/^#+/, "").trim();
    if (!value) continue;
    if (value.length > 80) return {tags: existing, error: "Each subject tag must be 80 characters or fewer."};
    const key = value.toLocaleLowerCase();
    if (seen.has(key)) continue;
    tags.push(value);
    seen.add(key);
  }
  return {tags, error: ""};
}

function initializeQuickCapture() {
  const form = document.querySelector("#quick-capture-form");
  if (!form) return;
  const tagInput = document.querySelector("#capture-tag-input");
  const tagList = document.querySelector("#capture-tags");
  const submit = document.querySelector("#capture-submit");
  const status = document.querySelector("#capture-status");
  const subjectTags = [];
  const renderTags = () => {
    tagList.replaceChildren();
    for (const [index, value] of subjectTags.entries()) {
      const chip = el("span", "capture-tag-chip", value);
      const remove = el("button", "capture-tag-remove", "×");
      remove.type = "button";
      remove.setAttribute("aria-label", `Remove ${value} tag`);
      remove.addEventListener("click", () => { subjectTags.splice(index, 1); renderTags(); });
      chip.append(remove);
      tagList.append(chip);
    }
  };
  const addTag = () => {
    const parsed = parseQuickCaptureSubjectTags(tagInput.value, subjectTags);
    if (parsed.error) { status.textContent = parsed.error; return false; }
    subjectTags.splice(0, subjectTags.length, ...parsed.tags);
    tagInput.value = "";
    status.textContent = "Ready.";
    renderTags();
    return true;
  };
  document.querySelector("#capture-tag-add")?.addEventListener("click", addTag);
  tagInput.addEventListener("keydown", event => {
    if (event.key === "Enter" || event.key === ",") { event.preventDefault(); addTag(); }
  });
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (tagInput.value.trim() && !addTag()) return;
    const content = document.querySelector("#capture-content").value;
    if (!content.trim()) { status.textContent = "Enter a note before saving."; return; }
    const payload = {
      title: document.querySelector("#capture-title").value,
      content,
      source_url: document.querySelector("#capture-source-url").value,
      purpose_tags: Array.from(form.querySelectorAll('input[name="purpose_tags"]:checked'), input => input.value),
      subject_tags: [...subjectTags]
    };
    submit.disabled = true;
    status.textContent = "Saving to Inbox…";
    try {
      const result = await postJson("/api/home/quick-capture", payload);
      if (!result.ok || !result.inbox_path) throw new Error("Ariadne did not confirm the Inbox file.");
      form.reset();
      subjectTags.splice(0, subjectTags.length);
      renderTags();
      status.textContent = `Saved to ${result.inbox_path}`;
    } catch (error) {
      status.textContent = "Could not save: " + error.message;
    } finally {
      submit.disabled = false;
    }
  });
}

function recentGroupLabel(value) {
  const date = new Date(value || 0);
  if (Number.isNaN(date.getTime())) return "Older";
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  if (localDateKey(date) === localDateKey(today)) return "Today";
  if (localDateKey(date) === localDateKey(yesterday)) return "Yesterday";
  return date.toLocaleDateString([], {day: "numeric", month: "short", year: "numeric"});
}
function recentTime(value) {
  const date = new Date(value || 0);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
}
function renderRecentChats(chats) {
  const root = document.querySelector("#recent-chat-list");
  if (!root) return;
  root.replaceChildren();
  if (!chats || !chats.length) {
    root.append(el("p", "recent-chat-empty", "No temporary chats yet. Start a conversation and it will appear here."));
    return;
  }
  let currentGroup = null;
  let groupRoot = null;
  for (const chat of chats) {
    const group = recentGroupLabel(chat.last_activity_at || chat.started_at);
    if (group !== currentGroup) {
      currentGroup = group;
      groupRoot = el("section", "recent-group");
      groupRoot.append(el("span", "recent-group-label", group));
      root.append(groupRoot);
    }
    const item = el("button", "recent-chat-item" + (chat.chat_id === state.chatId ? " selected" : ""));
    item.type = "button";
    item.dataset.chatId = chat.chat_id;
    item.setAttribute("aria-pressed", chat.chat_id === state.chatId ? "true" : "false");
    item.title = chat.title || "Ariadne Home chat";
    item.append(el("span", "recent-chat-title", chat.title || "Ariadne Home chat"));
    const meta = el("span", "recent-chat-meta");
    meta.append(el("span", "", recentTime(chat.last_activity_at || chat.started_at)));
    const turnCount = Math.max(0, Number(chat.turn_count || 0));
    meta.append(el("span", "", `${turnCount} turn${turnCount === 1 ? "" : "s"}`));
    if (chat.status === "closed") meta.append(el("span", "recent-chat-status", "Archived"));
    if (chat.inbox_path) meta.append(el("span", "recent-chat-badge", "Inbox"));
    if (chat.has_interrupted) meta.append(el("span", "recent-chat-status", "Interrupted"));
    item.append(meta);
    item.addEventListener("click", () => selectRecentChat(chat.chat_id));
    groupRoot.append(item);
  }
}
async function loadRecentChats() {
  try {
    const result = await getJson("/api/home/chats");
    renderRecentChats(result.chats || []);
  } catch (error) {
    const root = document.querySelector("#recent-chat-list");
    if (root) root.replaceChildren(el("p", "recent-chat-empty", "Recent chats unavailable: " + error.message));
  }
}
function rememberChat(chatId) {
  state.chatId = chatId;
  try { localStorage.setItem("ariadne.home.chat_id", chatId); } catch (_) {}
}
async function selectRecentChat(chatId) {
  if (!CHAT_PAGE) {
    closeSession();
    window.location.assign(chatUrl({chatId}));
    return;
  }
  if (!state.sessionId || chatId === state.chatId) return;
  try {
    const result = await postWithSessionRecovery("/api/home/chat/select", {session_id: state.sessionId, chat_id: chatId});
    rememberChat(result.chat.chat_id);
    restoreMessages(result.chat.messages || []);
    renderAttachments(result.documents || []);
    await refreshChatActivity();
    renderRecentChats((await getJson("/api/home/chats")).chats || []);
  } catch (error) {
    const status = document.querySelector("#ask-status") || document.querySelector("#capture-status");
    if (status) status.textContent = "Could not restore that chat: " + error.message;
  }
}
async function startNewChat() {
  if (!CHAT_PAGE) {
    try {
      await openFreshChat();
    } catch (error) {
      document.querySelector("#ask-status").textContent = "Could not start a new chat: " + error.message;
    }
    return;
  }
  const status = document.querySelector("#ask-status");
  if (!state.sessionId && !(await startSession())) return;
  const button = document.querySelector("#new-chat");
  button.disabled = true;
  status.textContent = "Starting a fresh durable chat…";
  try {
    const result = await postWithSessionRecovery("/api/home/chat/new", {session_id: state.sessionId, chat_id: state.chatId});
    rememberChat(result.chat.chat_id);
    restoreMessages(result.chat.messages || []);
    renderAttachments(result.documents || []);
    const sourceMode = document.querySelector("#knowledge-mode");
    if (sourceMode) sourceMode.value = "all";
    state.selectedToolIds.clear();
    updateWebSearchControl();
    syncChatLaunchStateToUrl();
    status.textContent = "New chat started. The previous conversation was archived.";
    await loadRecentChats();
  } catch (error) {
    status.textContent = "Could not start a new chat: " + error.message;
  } finally {
    button.disabled = false;
  }
}
async function saveCurrentChat() {
  if (!state.sessionId || !state.chatId) return;
  try {
    const result = await postWithSessionRecovery("/api/home/chat/save", {session_id: state.sessionId, chat_id: state.chatId});
    document.querySelector("#ask-status").textContent = "Saved to Inbox: " + result.inbox_path;
    await loadRecentChats();
  } catch (error) {
    document.querySelector("#ask-status").textContent = "Save to Inbox failed: " + error.message;
  }
}
async function exportCurrentChat() {
  if (!state.sessionId || !state.chatId) return;
  try {
    const result = await postWithSessionRecovery("/api/home/chat/export", {session_id: state.sessionId, chat_id: state.chatId});
    const blob = new Blob([result.markdown], {type: "text/markdown;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = result.filename || "ariadne-chat.md";
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    document.querySelector("#ask-status").textContent = "Markdown export downloaded.";
  } catch (error) {
    document.querySelector("#ask-status").textContent = "Export failed: " + error.message;
  }
}
async function purgeCurrentChat() {
  if (!state.sessionId || !state.chatId) return;
  if (!window.confirm("Purge this temporary chat? Its archive and any Inbox copy will remain.")) return;
  try {
    const result = await postWithSessionRecovery("/api/home/chat/purge", {session_id: state.sessionId, chat_id: state.chatId, confirm: true});
    if (result.chat) {
      rememberChat(result.chat.chat_id);
      restoreMessages(result.chat.messages || []);
      renderAttachments(result.documents || []);
    }
    document.querySelector("#ask-status").textContent = "Temporary chat purged. Permanent archive and Inbox copies were preserved.";
    await loadRecentChats();
  } catch (error) {
    document.querySelector("#ask-status").textContent = "Purge failed: " + error.message;
  }
}
function applyResponseFeedbackState(root, feedback) {
  const selected = new Set(Array.isArray(feedback?.ratings) ? feedback.ratings : (feedback?.rating === "good" ? ["like"] : []));
  root.querySelectorAll(".response-feedback-button").forEach(button => {
    const active = selected.has(button.dataset.ratingTag);
    button.classList.toggle("selected", active);
    button.setAttribute("aria-pressed", active ? "true" : "false");
  });
  const input = root.querySelector(".response-feedback-comment-input");
  if (input && feedback && typeof feedback.comment === "string") input.value = feedback.comment;
}
function responseFeedbackKey(metadata) {
  return `${state.chatId || ""}:${metadata.message_id || metadata.turn_id || ""}`;
}
async function saveResponseFeedbackTags(metadata, root, ratings, revision) {
  const key = responseFeedbackKey(metadata);
  const previous = responseFeedbackQueues.get(key) || Promise.resolve();
  const request = previous.catch(() => {}).then(() => postWithSessionRecovery("/api/home/feedback", {
    session_id: state.sessionId,
    chat_id: state.chatId,
    message_id: metadata.message_id || metadata.turn_id,
    active_source_signal_ids: Array.isArray(metadata.active_source_signal_ids) ? metadata.active_source_signal_ids : [],
    action: "set_tags", ratings,
  }));
  responseFeedbackQueues.set(key, request);
  try {
    const result = await request;
    metadata.persistedFeedback = result.feedback;
    if (metadata.feedbackRevision === revision) {
      metadata.feedback = result.feedback;
      applyResponseFeedbackState(root, result.feedback);
      root.querySelector(".response-feedback-status").textContent = "Saved";
    }
  } catch (error) {
    if (metadata.feedbackRevision === revision) {
      metadata.feedback = metadata.persistedFeedback || {ratings: []};
      applyResponseFeedbackState(root, metadata.feedback);
      root.querySelector(".response-feedback-status").textContent = "Not saved: " + (error.message || "service unavailable");
    }
  } finally {
    if (responseFeedbackQueues.get(key) === request) responseFeedbackQueues.delete(key);
  }
}
function toggleResponseFeedbackTag(metadata, root, tag) {
  const current = new Set(Array.isArray(metadata.feedback?.ratings) ? metadata.feedback.ratings : []);
  if (current.has(tag)) current.delete(tag); else current.add(tag);
  const ratings = ["like", "insightful", "clear", "engaging", "dry", "repetitive", "overreaching"].filter(value => current.has(value));
  metadata.feedback = {...(metadata.feedback || {}), ratings};
  metadata.feedbackRevision = Number(metadata.feedbackRevision || 0) + 1;
  const revision = metadata.feedbackRevision;
  applyResponseFeedbackState(root, metadata.feedback);
  root.querySelector(".response-feedback-status").textContent = "Saving…";
  void saveResponseFeedbackTags(metadata, root, ratings, revision);
}
async function saveResponseFeedbackComment(metadata, root) {
  const status = root.querySelector(".response-feedback-status");
  const input = root.querySelector(".response-feedback-comment-input");
  const key = responseFeedbackKey(metadata);
  const previous = responseFeedbackQueues.get(key) || Promise.resolve();
  const request = previous.catch(() => {}).then(() => postWithSessionRecovery("/api/home/feedback", {
    session_id: state.sessionId, chat_id: state.chatId,
    message_id: metadata.message_id || metadata.turn_id,
    action: "save_comment", comment: input.value,
  }));
  responseFeedbackQueues.set(key, request);
  try {
    const result = await request;
    metadata.persistedFeedback = result.feedback;
    metadata.feedback = {...result.feedback, ratings: metadata.feedback?.ratings || []};
    applyResponseFeedbackState(root, metadata.feedback);
    status.textContent = "Saved";
  } catch (error) {
    status.textContent = "Not saved: " + (error.message || "service unavailable");
  } finally {
    if (responseFeedbackQueues.get(key) === request) responseFeedbackQueues.delete(key);
  }
}
function buildResponseFeedback(metadata) {
  metadata.persistedFeedback = {...(metadata.feedback || {})};
  const root = el("div", "response-feedback");
  root.append(el("span", "response-feedback-label", "Response feedback"));
  const actions = el("div", "response-feedback-actions");
  const ratings = [
    ["like", "👍 Like", "Overall approval"], ["insightful", "Insightful", "The answer added useful understanding"],
    ["clear", "Clear", "The answer was easy to follow"], ["engaging", "Engaging", "The answer held your interest"],
    ["dry", "Dry", "The answer felt flat"], ["repetitive", "Repetitive", "The answer repeated itself or known information"],
    ["overreaching", "Overreaching", "The answer went beyond its evidence or your request"],
  ];
  for (const [tag, label, description] of ratings) {
    const button = el("button", "response-feedback-button", label);
    button.type = "button";
    button.dataset.ratingTag = tag;
    button.title = description;
    button.setAttribute("aria-label", `${label}: ${description}`);
    button.setAttribute("aria-pressed", "false");
    button.addEventListener("click", () => toggleResponseFeedbackTag(metadata, root, tag));
    actions.append(button);
  }
  root.append(actions);
  root.append(el("span", "response-feedback-status"));
  const optional = document.createElement("details");
  optional.className = "response-feedback-more";
  optional.append(el("summary", "", "Written feedback or reusable lesson (optional)"));
  const comment = el("div", "response-feedback-comment");
  const label = el("label", "response-feedback-comment-label", "Tell Ariadne why");
  const input = el("textarea", "response-feedback-input response-feedback-comment-input");
  input.rows = 2;
  input.maxLength = 2_000;
  input.placeholder = "Add context to these signals";
  label.append(input);
  const save = el("button", "response-feedback-save", "Save comment");
  save.type = "button";
  save.addEventListener("click", () => { void saveResponseFeedbackComment(metadata, root); });
  comment.append(label, save);
  optional.append(comment);
  const proposal = el("div", "response-memory-proposal");
  const proposalLabel = el("label", "response-memory-label", "Propose a reusable lesson (review required)");
  const lessonInput = el("textarea", "response-feedback-input");
  lessonInput.rows = 2;
  lessonInput.maxLength = 800;
  lessonInput.placeholder = "Write the general interaction lesson Ariadne should consider next time";
  proposalLabel.append(lessonInput);
  const propose = el("button", "response-feedback-save", "Propose learning candidate");
  propose.type = "button";
  const proposalStatus = el("span", "response-feedback-status");
  propose.addEventListener("click", async () => {
    propose.disabled = true;
    proposalStatus.textContent = "Saving candidate…";
    try {
      await updateInteractionMemory({action: "candidate", source_chat_id: state.chatId,
        source_message_id: metadata.message_id || metadata.turn_id, lesson: lessonInput.value.trim(), scope: "general"});
      proposalStatus.textContent = "Candidate saved for review";
      lessonInput.value = "";
    } catch (error) {
      proposalStatus.textContent = "Not saved: " + (error.message || "error");
    } finally { propose.disabled = false; }
  });
  proposal.append(proposalLabel, propose, proposalStatus);
  optional.append(proposal);
  root.append(optional);
  applyResponseFeedbackState(root, metadata.feedback);
  return root;
}
function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>\"']/g, character => ({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&#39;"}[character]));
}
function safeMarkdownUrl(value) {
  try {
    const url = new URL(String(value || ""), window.location.origin);
    return ["http:", "https:"].includes(url.protocol) ? url.href : "";
  } catch (_) {
    return "";
  }
}
const SUPERSCRIPT_DIGITS = {"0":"⁰","1":"¹","2":"²","3":"³","4":"⁴","5":"⁵","6":"⁶","7":"⁷","8":"⁸","9":"⁹"};
function superscriptNumber(value) {
  return String(value).replace(/\d/g, digit => SUPERSCRIPT_DIGITS[digit]);
}
function citationSourceNumberMap(sources) {
  const numbers = new Map();
  let displayNumber = 0;
  for (const source of Array.isArray(sources) ? sources : []) {
    if (!source || typeof source !== "object") continue;
    displayNumber += 1;
    const type = String(source.source_type || "").toLowerCase();
    const number = Number(source.source_number || 0);
    if (["vault", "live"].includes(type) && number > 0) numbers.set(`${type}:${number}`, displayNumber);
  }
  return numbers;
}
function renderInlineMarkdown(value, codeBlocks, citationNumbers = new Map()) {
  let text = escapeHtml(value);
  const inlineCode = [];
  text = text.replace(/`([^`\n]+)`/g, (_, code) => {
    const token = `\u0000INLINE${inlineCode.length}\u0000`;
    inlineCode.push(`<code>${code}</code>`);
    return token;
  });
  text = text.replace(/!\[([^\]]*)\]\(([^)\s]+)(?:\s+&quot;([^&]*)&quot;)?\)/g, (_, alt, url, title) => {
    const safe = safeMarkdownUrl(url);
    return safe ? `<img src="${escapeHtml(safe)}" alt="${alt}"${title ? ` title="${title}"` : ""}>` : alt;
  });
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_, label, url) => {
    const safe = safeMarkdownUrl(url);
    return safe ? `<a href="${escapeHtml(safe)}" target="_blank" rel="noreferrer">${label}</a>` : label;
  });
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/__([^_]+)__/g, "<strong>$1</strong>");
  text = text.replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  text = text.replace(/_([^_\n]+)_/g, "<em>$1</em>");
  text = text.replace(/\[(Vault|Live) Source (\d+)\]/gi, (_, type, number) => {
    const key = `${String(type).toLowerCase()}:${number}`;
    return superscriptNumber(citationNumbers.get(key) || number);
  });
  text = text.replace(/\[(\d+)\](?!\()/g, (_, number) => superscriptNumber(number));
  text = text.replace(/\u0000INLINE(\d+)\u0000/g, (_, index) => inlineCode[Number(index)] || "");
  text = text.replace(/\u0000CODE(\d+)\u0000/g, (_, index) => codeBlocks[Number(index)] || "");
  return text;
}
function markdownTableCells(line) {
  return String(line || "").trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map(cell => cell.trim());
}
function renderMarkdown(markdown, sources = []) {
  const codeBlocks = [];
  const citationNumbers = citationSourceNumberMap(sources);
  const source = String(markdown || "").replace(/```([\w+-]*)\s*\n?([\s\S]*?)```/g, (_, language, code) => {
    const className = language ? ` class="language-${escapeHtml(language)}"` : "";
    const token = `\u0000CODE${codeBlocks.length}\u0000`;
    codeBlocks.push(`<pre><code${className}>${escapeHtml(code.replace(/\n$/, ""))}</code></pre>`);
    return token;
  });
  const lines = source.replace(/\r\n?/g, "\n").split("\n");
  const blocks = [];
  let paragraph = [];
  const flushParagraph = () => {
    if (paragraph.length) {
      blocks.push(`<p>${renderInlineMarkdown(paragraph.join("\n"), codeBlocks, citationNumbers).replace(/\n/g, "<br>")}</p>`);
      paragraph = [];
    }
  };
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index];
    if (!line.trim()) { flushParagraph(); continue; }
    const heading = line.match(/^#{1,3}\s+(.+)$/);
    if (heading) { flushParagraph(); blocks.push(`<h${heading[0].indexOf(" ")}>${renderInlineMarkdown(heading[1], codeBlocks, citationNumbers)}</h${heading[0].indexOf(" ")}>`); continue; }
    if (line.startsWith(">")) { flushParagraph(); blocks.push(`<blockquote>${renderInlineMarkdown(line.replace(/^>\s?/, ""), codeBlocks, citationNumbers)}</blockquote>`); continue; }
    if (/^\s*[-*+]\s+/.test(line) || /^\s*\d+[.)]\s+/.test(line)) {
      flushParagraph();
      const ordered = /^\s*\d+[.)]\s+/.test(line);
      const items = [];
      while (index < lines.length && (ordered ? /^\s*\d+[.)]\s+/.test(lines[index]) : /^\s*[-*+]\s+/.test(lines[index]))) {
        items.push(lines[index].replace(ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/, "")); index += 1;
      }
      index -= 1;
      blocks.push(`<${ordered ? "ol" : "ul"}>${items.map(item => `<li>${renderInlineMarkdown(item, codeBlocks, citationNumbers)}</li>`).join("")}</${ordered ? "ol" : "ul"}>`);
      continue;
    }
    if (line.includes("|") && index + 1 < lines.length && /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[index + 1])) {
      flushParagraph();
      const headers = markdownTableCells(line); index += 2; const rows = [];
      while (index < lines.length && lines[index].includes("|") && lines[index].trim()) { rows.push(markdownTableCells(lines[index])); index += 1; }
      index -= 1;
      blocks.push(`<table><thead><tr>${headers.map(cell => `<th>${renderInlineMarkdown(cell, codeBlocks, citationNumbers)}</th>`).join("")}</tr></thead><tbody>${rows.map(row => `<tr>${headers.map((_, column) => `<td>${renderInlineMarkdown(row[column] || "", codeBlocks, citationNumbers)}</td>`).join("")}</tr>`).join("")}</tbody></table>`);
      continue;
    }
    if (/^\u0000CODE\d+\u0000$/.test(line.trim())) { flushParagraph(); blocks.push(renderInlineMarkdown(line.trim(), codeBlocks, citationNumbers)); continue; }
    paragraph.push(line);
  }
  flushParagraph();
  return blocks.join("");
}
function updateChatLayout() {
  if (!CHAT_PAGE) return;
  const meaningful = Boolean(document.querySelector("#chat-log .message"));
  document.body.classList.toggle("chat-active", meaningful);
  document.body.classList.toggle("chat-empty", !meaningful);
}
function showChatActivity() {
  const details = document.querySelector("#chat-activity");
  if (!details) return;
  details.hidden = false;
  details.open = true;
}
function applyChatActivity(activity, {record = false} = {}) {
  if (!activity || typeof activity !== "object") return;
  const sequence = Number(activity.sequence || 0);
  if (sequence < state.lastActivitySequence) return;
  const changed = sequence > state.lastActivitySequence;
  state.lastActivitySequence = Math.max(state.lastActivitySequence, sequence);
  const label = String(activity.message || activity.label || "Idle");
  const changedAt = Number(activity.changed_at || 0) * 1000;
  const elapsed = changedAt ? formatClock(Math.max(0, Date.now() - changedAt)) : "0.0s";
  const status = document.querySelector("#ask-status");
  if (status) status.textContent = label + " · " + elapsed;
  const pendingBody = document.querySelector("#chat-log .message.assistant.activity-placeholder .message-body");
  if (pendingBody && pendingBody.dataset.responseStreaming !== "true") {
    pendingBody.textContent = label;
    pendingBody.dataset.activitySequence = String(sequence);
  }
  const list = document.querySelector("#chat-activity-list");
  const summary = document.querySelector("#chat-activity-summary");
  if (changed && record && list) {
    list.querySelector(".quiet")?.remove();
    list.querySelectorAll(".current").forEach(item => { item.classList.remove("current"); item.classList.add("complete"); });
    const item = el("div", "chat-activity-item current", label);
    item.dataset.sequence = String(sequence);
    item.dataset.state = String(activity.state || "");
    list.append(item);
  }
  if (summary) summary.textContent = label;
}
function pushChatActivity(activity) {
  applyChatActivity(activity, {record: true});
}
async function refreshChatActivity() {
  if (!state.sessionId || !state.chatId) return;
  try {
    const query = new URLSearchParams({session_id: state.sessionId, chat_id: state.chatId});
    const payload = await getJson("/api/home/activity-state?" + query.toString());
    applyChatActivity(payload.activity, {record: true});
  } catch (_) {
    // Status polling must never delay or fail the chat request.
  }
}
function finishChatActivity() {
  const details = document.querySelector("#chat-activity");
  if (details) details.open = false;
}
async function streamHomeChat(payload, onEvent, options = {}) {
  const response = await fetch("/api/home/chat/stream", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload), signal:options.signal});
  if (!response.ok) {
    const raw = await response.text();
    let data = {};
    try { data = raw ? JSON.parse(raw) : {}; } catch (_) {}
    throw new Error(data.message || `HTTP ${response.status}`);
  }
  if (!response.body) throw new Error("The local service did not provide a response stream.");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResult = null;
  const consume = block => {
    const data = block.split("\n").filter(line => line.startsWith("data:")).map(line => line.slice(5).trim()).join("\n");
    if (!data) return;
    const event = JSON.parse(data);
    if (event.type === "error") throw new Error(event.message || "The local response failed.");
    if (event.type === "final") finalResult = event;
    if (onEvent) onEvent(event);
  };
  while (true) {
    const {value, done} = await reader.read();
    buffer += decoder.decode(value || new Uint8Array(), {stream:!done});
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() || "";
    blocks.forEach(consume);
    if (done) break;
  }
  if (buffer.trim()) consume(buffer);
  if (!finalResult) throw new Error("The local response stream ended before completion.");
  return finalResult;
}
function codeFileExtension(language) {
  const known = {bash:"sh", sh:"sh", shell:"sh", powershell:"ps1", ps:"ps1", python:"py", py:"py", javascript:"js", js:"js", typescript:"ts", ts:"ts", jsx:"jsx", tsx:"tsx", html:"html", css:"css", json:"json", yaml:"yml", yml:"yml", rust:"rs", rs:"rs", sql:"sql", markdown:"md", md:"md", xml:"xml", java:"java", csharp:"cs", cs:"cs", go:"go", ruby:"rb", rb:"rb"};
  const key = String(language || "").trim().toLowerCase().replace(/[^a-z0-9+#.-]/g, "");
  return known[key] || "txt";
}

function showCodeWorkbench(blocks, title = "Generated code") {
  const root = document.querySelector("#workbench-content");
  if (!root || !blocks.length) return false;
  const workspace = el("div", "code-workspace");
  workspace.append(el("div", "workbench-output-heading", title));
  const toolbar = el("div", "code-workspace-toolbar");
  const select = el("select");
  select.setAttribute("aria-label", "Code block");
  const filename = el("input");
  filename.type = "text";
  filename.setAttribute("aria-label", "Download filename");
  const copy = el("button", "", "Copy");
  copy.type = "button";
  const download = el("button", "", "Download");
  download.type = "button";
  toolbar.append(select, filename, copy, download);
  const editor = el("textarea", "code-workspace-editor");
  editor.setAttribute("aria-label", "Editable generated code");
  editor.spellcheck = false;
  editor.autocapitalize = "off";
  editor.wrap = "off";
  const status = el("div", "code-workspace-status");
  status.setAttribute("role", "status");
  const stateForEditor = {index: 0};
  const safeFilename = (index) => {
    const extension = codeFileExtension(blocks[index]?.language);
    const suggested = `ariadne-${index + 1}.${extension}`;
    const value = filename.value.trim();
    return value && /^[\w .()-]+\.[A-Za-z0-9]{1,10}$/.test(value) ? value.replace(/[ .]+$/g, "") : suggested;
  };
  const saveCurrentBlock = () => {
    if (blocks[stateForEditor.index]) blocks[stateForEditor.index].code = editor.value;
  };
  const loadBlock = (index) => {
    saveCurrentBlock();
    stateForEditor.index = index;
    const block = blocks[index];
    editor.value = block?.code || "";
    filename.value = `ariadne-${index + 1}.${codeFileExtension(block?.language)}`;
    status.textContent = `${block?.language || "text"} · ${editor.value.split("\n").length} lines`;
  };
  blocks.forEach((block, index) => {
    const option = el("option", "", `${index + 1}. ${block.language || "code"}`);
    option.value = String(index);
    select.append(option);
  });
  select.addEventListener("change", () => loadBlock(Number(select.value)));
  editor.addEventListener("input", () => {
    saveCurrentBlock();
    status.textContent = `Edited · ${editor.value.split("\n").length} lines`;
  });
  copy.addEventListener("click", async () => {
    saveCurrentBlock();
    try {
      await navigator.clipboard.writeText(editor.value);
      status.textContent = "Code copied to clipboard.";
    } catch (_) {
      editor.focus();
      editor.select();
      status.textContent = "Clipboard access was denied. Code is selected for copying.";
    }
  });
  download.addEventListener("click", () => {
    saveCurrentBlock();
    const blob = new Blob([editor.value], {type: "text/plain;charset=utf-8"});
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = safeFilename(stateForEditor.index);
    document.body.append(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    status.textContent = `Downloaded ${safeFilename(stateForEditor.index)}.`;
  });
  workspace.append(toolbar, editor, status);
  root.replaceChildren(workspace);
  loadBlock(0);
  return true;
}

function showInWorkbench(content, title = "Conversation output") {
  const panel = document.querySelector("#workbench");
  const root = document.querySelector("#workbench-content");
  if (!panel || !root) return;
  const source = String(content || "");
  const blocks = [];
  const pattern = /```([^\n`]*)\n?([\s\S]*?)```/g;
  let match;
  while ((match = pattern.exec(source))) blocks.push({language: match[1].trim(), code: match[2].replace(/\n$/, "")});
  if (blocks.length) showCodeWorkbench(blocks, title);
  else {
    root.replaceChildren();
    const heading = el("div", "workbench-output-heading", title);
    const output = el("div", "workbench-output");
    output.innerHTML = renderMarkdown(source);
    root.append(heading, output);
  }
  setWorkbenchOpen(true);
}
let currentFocus = null;
function showFocus(focus) {
  currentFocus = focus;
  document.querySelector("#selection-focus")?.remove();
  if (!focus) {
    const status = document.querySelector("#ask-status");
    if (status?.textContent.startsWith("Focus selected.")) status.textContent = "Focus cleared.";
    return;
  }
  const panel = el("div", "selection-focus");
  panel.id = "selection-focus";
  panel.append(el("span", "", `Focus: ${focus.text.slice(0, 160)}`));
  const clear = el("button", "read-button", "Clear Focus");
  clear.type = "button";
  clear.addEventListener("click", () => showFocus(null));
  panel.append(clear);
  document.querySelector("#ask-form")?.prepend(panel);
  // The normal composer supplies the short follow-up instruction.
  const input = document.querySelector("#ask-input");
  input.focus();
  document.querySelector("#ask-status").textContent = "Focus selected. Enter a follow-up instruction.";
}
function wireSelectionFocus(body, metadata) {
  if (!CHAT_PAGE || !metadata?.turn_id) return;
  const button = el("button", "read-button selection-focus-action", "Focus");
  button.type = "button";
  button.hidden = true;
  let selectedText = "";
  const update = () => {
    const selection = window.getSelection();
    const range = selection?.rangeCount ? selection.getRangeAt(0) : null;
    selectedText = range && body.contains(range.startContainer) && body.contains(range.endContainer) ? selection.toString().trim() : "";
    button.hidden = !selectedText || selectedText.length > 8000;
  };
  body.addEventListener("mouseup", update);
  body.addEventListener("keyup", update);
  button.addEventListener("mousedown", event => event.preventDefault());
  button.addEventListener("click", () => {
    showFocus({text: selectedText, source_turn_id: metadata.turn_id});
    button.hidden = true;
  });
  body.after(button);
}
function addMessage(role, content, metadata) {
  const log = document.querySelector("#chat-log");
  if (!log) return;
  document.querySelector(".empty-chat")?.remove();
  const message = el("article", "message " + role);
  message.append(el("span", "message-label", role === "user" ? "YOU" : "ARIADNE"));
  const isActivityPlaceholder = role === "assistant" && metadata && metadata.state === "pending";
  if (isActivityPlaceholder) message.classList.add("activity-placeholder");
  const displayContent = content || (metadata && metadata.state === "interrupted" ? "Response interrupted; no complete response was recorded." : "");
  const messageBody = el("div", "message-body");
  if (isActivityPlaceholder) messageBody.setAttribute("aria-live", "polite");
  messageBody.innerHTML = renderMarkdown(displayContent, metadata?.sources);
  message.append(messageBody);
  if (role === "assistant" && metadata && !["pending", "interrupted"].includes(metadata.state)) {
    wireSelectionFocus(messageBody, metadata);
    const meta = el("div", "message-meta");
    if (metadata.model) meta.append(el("span", "", metadata.model));
    const evidence = metadata.evidence_summary && typeof metadata.evidence_summary === "object" ? metadata.evidence_summary : null;
    if (evidence && Number(evidence.total_sources || 0) > 0) {
      const evidenceParts = [];
      if (Number(evidence.attachment_sources || 0)) evidenceParts.push(`${evidence.attachment_sources} attachment${evidence.attachment_sources === 1 ? "" : "s"}`);
      if (Number(evidence.vault_sources || 0)) evidenceParts.push(`${evidence.vault_sources} Vault note${evidence.vault_sources === 1 ? "" : "s"}`);
      if (Number(evidence.live_sources || 0)) evidenceParts.push(`${evidence.live_sources} live source${evidence.live_sources === 1 ? "" : "s"}`);
      if (evidenceParts.length) meta.append(el("span", "evidence-badge", "Evidence: " + evidenceParts.join(" · ")));
    }
    if (metadata.used_vault) meta.append(el("span", "vault-badge", "Vault evidence used"));
    if (metadata.used_documents) meta.append(el("span", "message-attachment-badge", "Temporary document used"));
    const codingResult = metadata.timing?.coding_agent;
    if (codingResult && /^[a-f0-9]{32}$/.test(String(codingResult.run_id || ""))) {
      const codingButton = el("button", "read-button", "Open coding job");
      codingButton.type = "button";
      codingButton.addEventListener("click", async () => {
        try { await window.ariadneCodingJob?.open(codingResult); }
        catch (error) { document.querySelector("#ask-status").textContent = `Coding evidence unavailable: ${error.message}`; }
      });
      meta.append(codingButton);
    }
    const timing = formatTiming(metadata.timing);
    if (timing) {
      const telemetryTrigger = el("span", "telemetry-trigger");
      telemetryTrigger.tabIndex = 0;
      telemetryTrigger.setAttribute("role", "group");
      telemetryTrigger.setAttribute("aria-haspopup", "dialog");
      telemetryTrigger.setAttribute("aria-label", "Response metrics; focus or hover for details");
      const telemetryPopover = buildTelemetryPopover(metadata);
      telemetryTrigger.append(el("span", "timing-badge", timing), telemetryPopover);
      wireTelemetryPopover(telemetryTrigger, telemetryPopover);
      meta.append(telemetryTrigger);
    }
    const generationTruncated = Boolean(
      metadata.generation_truncated
      || metadata.generation_status === "truncated"
      || metadata.timing?.generation_status === "truncated"
    );
    if (generationTruncated) {
      meta.append(el("span", "generation-warning", "Response stopped at the model output limit."));
      const continueButton = el("button", "continue-button", "Continue");
      continueButton.type = "button";
      continueButton.title = "Ask Ariadne to continue from the end of this partial response";
      continueButton.addEventListener("click", () => {
        const input = document.querySelector("#ask-input");
        input.value = "Continue your previous answer from exactly where it stopped. Do not repeat text already provided.";
        input.focus();
        document.querySelector("#ask-status").textContent = "Continue is ready to send.";
      });
      meta.append(continueButton);
    }
    const readButton = el("button", "read-button", "Read Answer");
    readButton.type = "button";
    readButton.title = "Copy this answer to the Windows reader and send Alt+F1";
    readButton.addEventListener("click", () => readAnswer(messageBody, readButton));
    meta.append(readButton);
    const copyResponseButton = el("button", "read-button", "Copy Response");
    copyResponseButton.type = "button";
    copyResponseButton.title = "Copy the complete response as Markdown";
    copyResponseButton.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(String(content || ""));
        copyResponseButton.textContent = "Copied";
        window.setTimeout(() => { copyResponseButton.textContent = "Copy Response"; }, 1600);
      } catch (_) {
        const field = el("textarea", "copy-response-fallback");
        field.value = String(content || "");
        field.setAttribute("readonly", "");
        field.style.position = "fixed"; field.style.opacity = "0";
        document.body.append(field); field.select();
        const copied = document.execCommand("copy"); field.remove();
        copyResponseButton.textContent = copied ? "Copied" : "Copy failed";
        if (!copied) document.querySelector("#ask-status").textContent = "Clipboard access was denied.";
        window.setTimeout(() => { copyResponseButton.textContent = "Copy Response"; }, 1600);
      }
    });
    meta.append(copyResponseButton);
    if (String(content || "").includes("```") || /!\[[^\]]*\]\([^)]*\)/.test(String(content || ""))) {
      const hasCode = String(content || "").includes("```");
      const workbenchButton = el("button", "read-button", metadata.lab_run_id ? "Open saved code" : hasCode ? "Open code" : "Open in Workbench");
      workbenchButton.type = "button";
      workbenchButton.addEventListener("click", async () => {
        try {
          showInWorkbench(String(content || ""), hasCode ? "Saved code" : "Conversation output");
        } catch (error) { document.querySelector("#ask-status").textContent = error.message; }
      });
      meta.append(workbenchButton);
    }
    message.append(meta);
    if (metadata.sources && metadata.sources.length) {
      const details = el("details", "sources");
      const citationCounts = summarizeCitations(metadata.sources);
      details.append(el("summary", "", `${citationCounts.sourceCount} source${citationCounts.sourceCount === 1 ? "" : "s"} · ${citationCounts.passageCount} cited passage${citationCounts.passageCount === 1 ? "" : "s"}`));
      for (const [index, source] of metadata.sources.entries()) {
        const item = el("div", "source-item");
        const citation = source.citation_text || (source.citation && source.citation.display) || source.chunk_id || "";
        item.append(el("span", "source-number", superscriptNumber(index + 1)), el("strong", "", source.title || "Knowledge Vault passage"), el("span", "", citation));
        details.append(item);
      }
      message.append(details);
    }
    message.append(buildResponseFeedback(metadata));
  }
  log.append(message);
  if (role === "assistant") {
    window.requestAnimationFrame(() => message.scrollIntoView({block: "start", inline: "nearest", behavior: "auto"}));
  }
  updateChatLayout();
  return message;
}
function summarizeCitations(sources) {
  const identities = new Set();
  for (const source of Array.isArray(sources) ? sources : []) {
    const citation = source && typeof source.citation === "object" ? source.citation : {};
    const identity = source?.source_id || source?.path || source?.document_id || citation.source_id || citation.path || citation.document_id || source?.filename || citation.filename || source?.title || citation.title || source?.chunk_id || "unknown";
    identities.add(String(identity));
  }
  return {sourceCount: identities.size, passageCount: Array.isArray(sources) ? sources.length : 0};
}
function scrollChatToLatest() {
  if (!CHAT_PAGE) return;
  window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
    window.scrollTo({top: document.documentElement.scrollHeight, behavior: "auto"});
  }));
}
function restoreMessages(messages) {
  showFocus(null);
  state.messages = [];
  const log = document.querySelector("#chat-log");
  const meaningful = (messages || []).some(item => item && ["user", "assistant"].includes(item.role) && String(item.content || "").trim());
  if (!CHAT_PAGE) return;
  document.body.classList.toggle("chat-expanded", meaningful);
  if (!log) return;
  log.replaceChildren();
  for (const item of messages || []) {
    if (!item || !["user", "assistant"].includes(item.role)) continue;
    const content = String(item.content || "");
    state.messages.push({role: item.role, content});
    addMessage(item.role, content, item);
  }
  updateChatLayout();
  if (meaningful) scrollChatToLatest();
}
function selectReadableAnswer(node) {
  const selection = window.getSelection();
  if (!selection || !node) return false;
  const range = document.createRange();
  range.selectNodeContents(node);
  selection.removeAllRanges();
  selection.addRange(range);
  return selection.toString().trim().length > 0;
}
async function readAnswer(messageBody, button) {
  const status = document.querySelector("#ask-status");
  if (!state.sessionId) {
    status.textContent = "The local session is not active. Reload Ariadne and try again.";
    return;
  }
  const text = messageBody.textContent;
  const selected = selectReadableAnswer(messageBody);
  button.disabled = true;
  button.textContent = "Reading…";
  try {
    const result = await postJson("/reader/read", {session_id: state.sessionId, answer: text});
    button.textContent = "Read Answer";
    status.textContent = (result.message || "Answer copied and reader shortcut sent.") + (selected ? " Answer text selected." : "");
  } catch (error) {
    button.textContent = "Read Answer";
    status.textContent = "Reader handoff failed: " + error.message + ".";
  } finally {
    button.disabled = false;
  }
}
function finiteMetric(value) {
  const number = Number(value);
  return Number.isFinite(number) && number >= 0 ? number : null;
}
function metricInteger(value) {
  const number = finiteMetric(value);
  return number === null ? "" : Math.round(number).toLocaleString();
}
function metricDurationNs(value) {
  const nanoseconds = finiteMetric(value);
  if (nanoseconds === null) return "";
  const milliseconds = nanoseconds / 1e6;
  return milliseconds >= 1000 ? (milliseconds / 1000).toFixed(2) + " seconds" : milliseconds.toFixed(milliseconds < 10 ? 2 : 1) + " ms";
}
function metricDurationMs(value) {
  const milliseconds = finiteMetric(value);
  if (milliseconds === null) return "";
  return milliseconds >= 1000 ? (milliseconds / 1000).toFixed(2) + " seconds" : milliseconds.toFixed(milliseconds < 10 ? 2 : 1) + " ms";
}
function metricRate(count, durationNs) {
  const tokens = finiteMetric(count);
  const nanoseconds = finiteMetric(durationNs);
  if (tokens === null || nanoseconds === null || nanoseconds <= 0) return "";
  return (tokens / (nanoseconds / 1e9)).toLocaleString([], {maximumFractionDigits: 1}) + " tokens/sec";
}
function metricPercent(used, limit) {
  const tokens = finiteMetric(used);
  const maximum = finiteMetric(limit);
  if (tokens === null || maximum === null || maximum <= 0) return "";
  return ((tokens / maximum) * 100).toFixed(1) + "%";
}
function telemetryRow(root, label, value) {
  if (value === "" || value === null || value === undefined) return;
  const row = el("div", "telemetry-row");
  row.classList.toggle("telemetry-row-wide", label === "Model" || label === "Context usage");
  row.append(el("dt", "", label), el("dd", "", String(value)));
  root.append(row);
}
function telemetryValue(value, formatter) {
  if (value === null || value === undefined || value === "") return "Unavailable";
  return formatter ? formatter(value) || "Unavailable" : String(value);
}
function positionTelemetryPopover(trigger, popover) {
  const margin = 12;
  const width = Math.min(420, Math.max(0, window.innerWidth - (margin * 2)));
  const rect = trigger.getBoundingClientRect();
  const maxLeft = Math.max(margin, window.innerWidth - width - margin);
  const left = Math.min(Math.max(margin, rect.left), maxLeft);
  popover.style.width = String(width) + "px";
  popover.style.left = String(left) + "px";
  popover.style.right = "auto";
  popover.style.bottom = "auto";

  const height = popover.getBoundingClientRect().height;
  const above = rect.top - height - 8;
  const below = rect.bottom + 8;
  const maxTop = Math.max(margin, window.innerHeight - height - margin);
  popover.style.top = String(above >= margin ? above : Math.min(below, maxTop)) + "px";
}
function wireTelemetryPopover(trigger, popover) {
  let closeTimer = 0;
  let floating = false;
  const reposition = () => {
    if (floating) positionTelemetryPopover(trigger, popover);
  };
  const cancelClose = () => {
    if (!closeTimer) return;
    window.clearTimeout(closeTimer);
    closeTimer = 0;
  };
  const setOpen = (open) => {
    cancelClose();
    trigger.classList.toggle("telemetry-open", open);
    if (open) {
      if (popover.parentElement !== document.body) document.body.append(popover);
      popover.classList.add("telemetry-floating", "telemetry-visible");
      floating = true;
      positionTelemetryPopover(trigger, popover);
      window.addEventListener("resize", reposition);
      window.addEventListener("scroll", reposition, true);
    } else {
      floating = false;
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      popover.classList.remove("telemetry-visible", "telemetry-floating");
      if (popover.parentElement !== trigger) trigger.append(popover);
    }
    popover.setAttribute("aria-hidden", open ? "false" : "true");
    trigger.setAttribute("aria-expanded", open ? "true" : "false");
  };
  const keepOpen = () => setOpen(true);
  const scheduleClose = () => {
    cancelClose();
    closeTimer = window.setTimeout(() => {
      closeTimer = 0;
      const active = document.activeElement;
      if (trigger.matches(":hover") || popover.matches(":hover") || trigger.contains(active) || popover.contains(active)) return;
      setOpen(false);
    }, 140);
  };
  trigger.addEventListener("pointerenter", keepOpen);
  trigger.addEventListener("pointerleave", scheduleClose);
  popover.addEventListener("pointerenter", keepOpen);
  popover.addEventListener("pointerleave", scheduleClose);
  trigger.addEventListener("focusin", keepOpen);
  trigger.addEventListener("focusout", scheduleClose);
  trigger.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    setOpen(false);
  });
  popover.setAttribute("aria-hidden", "true");
  trigger.setAttribute("aria-expanded", "false");
}
function buildTelemetryPopover(metadata) {
  const timing = metadata && metadata.timing && typeof metadata.timing === "object" ? metadata.timing : {};
  const native = timing.ollama && typeof timing.ollama === "object" ? timing.ollama : {};
  const callCount = finiteMetric(native.call_count);
  const callScope = callCount === null
    ? "Native Ollama · measured values"
    : `Native Ollama · measured; ${metricInteger(callCount)} model call${callCount === 1 ? "" : "s"}${callCount > 1 ? " summed" : ""}`;
  const details = el("div", "telemetry-popover");
  details.setAttribute("role", "dialog");
  details.setAttribute("aria-label", "Response telemetry details");
  details.append(el("strong", "telemetry-heading", "Response telemetry"));
  details.append(el("strong", "telemetry-heading telemetry-subheading", callScope));
  const modelRows = el("dl", "telemetry-list");
  telemetryRow(modelRows, "Model", telemetryValue(metadata.model));
  const inputTokens = finiteMetric(native.prompt_eval_count);
  const outputTokens = finiteMetric(native.eval_count);
  const reportedCalls = field => finiteMetric(native.reported_call_counts?.[field]);
  const aggregateValue = (field, value, formatter) => {
    const shown = telemetryValue(value, formatter);
    const reported = reportedCalls(field);
    if (shown === "Unavailable" || callCount === null) return shown;
    if (reported === null) return `${shown} · call coverage unavailable`;
    return reported >= callCount ? shown : `${shown} · partial ${metricInteger(reported)}/${metricInteger(callCount)} calls`;
  };
  const rate = (tokenField, durationField) => {
    const tokenCalls = reportedCalls(tokenField);
    const durationCalls = reportedCalls(durationField);
    if (callCount !== null && (tokenCalls === null || durationCalls === null || tokenCalls !== durationCalls || tokenCalls < callCount)) return "Unavailable";
    return telemetryValue(metricRate(tokenField === "prompt_eval_count" ? inputTokens : outputTokens,
      native[`${durationField}_ns`])) + (callCount > 1 ? " · aggregate" : "");
  };
  const inputCalls = reportedCalls("prompt_eval_count");
  const outputCalls = reportedCalls("eval_count");
  const totalTokens = inputTokens !== null && outputTokens !== null
    && (callCount === null || inputCalls !== null && inputCalls >= callCount)
    && (callCount === null || outputCalls !== null && outputCalls >= callCount)
    ? inputTokens + outputTokens : null;
  telemetryRow(modelRows, `Input tokens${callCount > 1 ? " · summed" : ""}`, aggregateValue("prompt_eval_count", inputTokens, metricInteger));
  telemetryRow(modelRows, `Output tokens${callCount > 1 ? " · summed" : ""}`, aggregateValue("eval_count", outputTokens, metricInteger));
  telemetryRow(modelRows, "Total tokens", telemetryValue(totalTokens, metricInteger));
  telemetryRow(modelRows, "Finish reason", telemetryValue(native.finish_reason || timing.generation_finish_reason));
  telemetryRow(modelRows, `Model load time${callCount > 1 ? " · summed" : ""}`, aggregateValue("load_duration", native.load_duration_ns, metricDurationNs));
  telemetryRow(modelRows, `Prompt processing${callCount > 1 ? " · summed" : ""}`, aggregateValue("prompt_eval_duration", native.prompt_eval_duration_ns, metricDurationNs));
  telemetryRow(modelRows, "Prompt processing speed", rate("prompt_eval_count", "prompt_eval_duration"));
  telemetryRow(modelRows, `Generation time${callCount > 1 ? " · summed" : ""}`, aggregateValue("eval_duration", native.eval_duration_ns, metricDurationNs));
  telemetryRow(modelRows, "Generation speed", rate("eval_count", "eval_duration"));
  telemetryRow(modelRows, `Model-call elapsed${callCount > 1 ? " · summed" : ""}`, aggregateValue("total_duration", native.total_duration_ns, metricDurationNs));
  const browserElapsed = finiteMetric(timing.browser_total_elapsed_ms);
  const serverElapsed = finiteMetric(timing.total_duration_ms);
  telemetryRow(modelRows, "Total elapsed · submit to response", browserElapsed === null
    ? "Unavailable" : `${metricDurationMs(browserElapsed)} · browser measured`);
  telemetryRow(modelRows, "Server processing elapsed", serverElapsed === null
    ? "Unavailable" : `${metricDurationMs(serverElapsed)} · server measured`);
  const firstVisibleToken = finiteMetric(timing.time_to_first_visible_token_ms);
  telemetryRow(modelRows, "Time to first visible token", firstVisibleToken === null
    ? "Unavailable" : `${metricDurationMs(firstVisibleToken)} · browser measured`);
  const contextUsed = finiteMetric(timing.context_prompt_tokens);
  const contextLimit = finiteMetric(timing.context_limit_tokens);
  telemetryRow(modelRows, "Final-call context usage", contextUsed !== null && contextLimit !== null && contextLimit > 0
    ? `${metricInteger(contextUsed)} / ${metricInteger(contextLimit)} tokens · ${metricPercent(contextUsed, contextLimit)} · measured`
    : "Unavailable");
  details.append(modelRows);
  const retrieval = metadata && metadata.retrieval && typeof metadata.retrieval === "object" ? metadata.retrieval : null;
  if (typeof metadata?.used_vault === "boolean" || retrieval) {
    details.append(el("strong", "telemetry-heading telemetry-heading-spaced", "Ariadne retrieval"));
    const retrievalRows = el("dl", "telemetry-list");
    telemetryRow(retrievalRows, "Vault evidence", typeof metadata?.used_vault === "boolean" ? (metadata.used_vault ? "Yes" : "No") : "");
    const documentAnalysis = retrieval && retrieval.document_analysis && typeof retrieval.document_analysis === "object" ? retrieval.document_analysis : metadata?.document_analysis;
    telemetryRow(retrievalRows, "Temporary chunks", documentAnalysis ? metricInteger(documentAnalysis.retrieved_chunks) : "");
    telemetryRow(retrievalRows, "Retrieved passages", retrieval ? metricInteger(retrieval.match_count) : "");
    const searches = retrieval && Array.isArray(retrieval.searches) ? retrieval.searches.length : (metadata?.used_vault === false ? 0 : null);
    telemetryRow(retrievalRows, "Planner searches", searches === null ? "" : metricInteger(searches));
    details.append(retrievalRows);
  }
  return details;
}
function formatClock(milliseconds) {
  const seconds = Math.max(0, milliseconds) / 1000;
  return seconds < 60 ? seconds.toFixed(1) + "s" : Math.floor(seconds / 60) + "m " + Math.round(seconds % 60) + "s";
}
function formatTiming(timing) {
  if (!timing) return "";
  const total = Number(timing.browser_total_elapsed_ms ?? timing.total_duration_ms ?? timing.request_ms ?? 0);
  const load = Number(timing.load_duration_ms || 0);
  const parts = [];
  if (timing.generation_status === "truncated") parts.push("output limit reached");
  if (load > 0) parts.push("load " + formatClock(load));
  if (total > 0) parts.push("total " + formatClock(total));
  return parts.join(" · ");
}
function beginRequestStatus() {
  state.requestStarted = performance.now();
  if (state.activityTimer) window.clearInterval(state.activityTimer);
  refreshChatActivity();
  state.requestTimer = window.setInterval(refreshChatActivity, 200);
}
function endRequestStatus() {
  if (state.requestTimer) window.clearInterval(state.requestTimer);
  state.requestTimer = null;
  refreshChatActivity();
}
let startupSessionRendered = false;
let startupSnapshotAttempted = false;
let startupRenderReported = false;
function reportStartupRender() {
  if (startupRenderReported || !startupSessionRendered || (!CHAT_PAGE && !startupSnapshotAttempted)) return;
  startupRenderReported = true;
  window.AriadneStartup?.report(CHAT_PAGE ? "chat" : "home");
}
async function loadNewsSnapshot() {
  const started = performance.now();
  try {
    const result = await getJson("/api/news/briefing-snapshot");
    const cards = result && result.available && result.today;
    if (!Array.isArray(cards)) return false;
    renderToday(cards);
    const elapsedMs = Math.round((performance.now() - started) * 1000) / 1000;
    console.info("[HOME NEWS SNAPSHOT]", JSON.stringify({cards: cards.length, briefing_hash: result.briefing_hash, elapsed_ms: elapsedMs}));
    return true;
  } catch (_) {
    // Keep already-rendered cards intact if the local snapshot endpoint is unavailable.
    return false;
  } finally {
    startupSnapshotAttempted = true;
    reportStartupRender();
  }
}
let homeRefreshPending = null;
function loadHome(options = {}) {
  if (homeRefreshPending) return homeRefreshPending;
  homeRefreshPending = refreshHome(options).finally(() => { homeRefreshPending = null; });
  return homeRefreshPending;
}
async function refreshHome({refreshNews = false} = {}) {
  if (CHAT_PAGE) {
    await loadChatHealth();
    return;
  }
  if (state.contextMutationInFlight) return;
  // Paint the last-known-good local card set immediately. The activity
  // request below supplies health and the same locally ranked projection while
  // Hera refresh continues in the cache's background poller.
  void loadNewsSnapshot();
  const updated = document.querySelector("#health-updated");
  if (updated) updated.textContent = lastHealthSnapshot ? "Refreshing status…" : "Loading status…";
  try {
    const data = await getJson("/api/home/activity");
    // Home receives the local NewsBriefingCache projection.  Hera refreshes
    // that cache in the background; opening a card remains article_id-only.
    if (Array.isArray(data.today)) renderToday(data.today);
    renderHealth(data.health);
    renderActivity(data.activity);
    try { renderAdaptive(await getJson("/api/home/adaptive")); } catch (_) { renderAdaptive({}); }
  } catch (error) {
    if (!lastHealthSnapshot) document.querySelector("#header-health")?.replaceChildren(el("span", "header-health-loading", "Status unavailable"));
    if (updated) updated.textContent = lastHealthSnapshot ? "Status stale · reconnecting" : "Status unavailable";
  }
}
function sessionLost(error) {
  const message = String(error && error.message || "").toLowerCase();
  return message.includes("session") && (message.includes("not active") || message.includes("already closed") || message.includes("start an ariadne session") || message.includes("http 404") || message.includes("http 409"));
}
async function postWithSessionRecovery(url, payload) {
  try {
    return await postJson(url, payload);
  } catch (error) {
    const missingDurableChat = url === "/api/home/chat/new"
      && String(error && error.message || "") === "Durable Home chat not found.";
    if (!sessionLost(error) && !missingDurableChat) throw error;
    state.sessionId = null;
    if (!(await startSession())) throw error;
    return postJson(url, {...payload, session_id: state.sessionId});
  }
}
async function startSession() {
  try {
    if (state.heartbeat) window.clearInterval(state.heartbeat);
    state.heartbeat = null;
    let requestedChatId = null;
    if (CHAT_PAGE) {
      requestedChatId = new URLSearchParams(window.location.search).get("chat_id");
    }
    const result = await postJson("/api/session/start", {
      surface: CHAT_PAGE ? "chat" : "home",
      chat_id: requestedChatId,
      fresh: !CHAT_PAGE,
    });
    state.sessionId = result.session_id;
    state.chatId = result.chat_id;
    try { localStorage.setItem("ariadne.home.chat_id", state.chatId); } catch (_) {}
    restoreMessages(result.messages || []);
    renderAttachments(result.documents || []);
    startupSessionRendered = true;
    reportStartupRender();
    // Sidebar history is noncritical and can load while article context opens.
    // Keep its disk scan off the click-to-document-ready path.
    const openingArticle = CHAT_PAGE && new URLSearchParams(window.location.search).has("article_id");
    if (!openingArticle) loadRecentChats();
    if (result.resumed && result.messages && result.messages.length) {
      const status = document.querySelector("#ask-status");
      if (status) status.textContent = "Recovered the durable local chat.";
    }
    await refreshChatActivity();
    state.heartbeat = window.setInterval(async () => {
      if (!state.sessionId) return;
       try { await postJson("/api/session/heartbeat", {session_id: state.sessionId}); } catch (error) {
         if (sessionLost(error)) {
           state.sessionId = null;
           await startSession();
         }
       }
    }, Math.max(3000, (result.heartbeat_seconds || 5) * 1000));
    return true;
  } catch (error) {
    const status = document.querySelector("#ask-status");
    if (status) status.textContent = "Session unavailable: " + error.message;
    return false;
  }
}
async function ask(event) {
  event.preventDefault();
  const input = document.querySelector("#ask-input");
  const submit = document.querySelector("#ask-submit");
  const cancel = document.querySelector("#ask-cancel");
  const status = document.querySelector("#ask-status");
  const message = input.value.trim();
  if (!message) {
    if (!CHAT_PAGE) {
      submit.disabled = true;
      status.textContent = "Opening a new chat…";
      try {
        await openFreshChat();
      } catch (error) {
        status.textContent = "Could not open chat: " + error.message;
        submit.disabled = false;
      }
    } else {
      status.textContent = state.sessionId ? "Type a question first." : "Starting the local session…";
    }
    return;
  }
  if (!state.sessionId) {
    status.textContent = "Starting the local session…";
    return;
  }
  if (state.contextMutationInFlight || state.signalArticleBusy.size || loadingSourceArticles().length) {
    status.textContent = "Wait for the selected source article to finish loading before asking Ariadne.";
    return;
  }
  if (!CHAT_PAGE) {
    submit.disabled = true;
    status.textContent = "Opening a full chat…";
    try {
      await openFreshChat({prompt: message});
    } catch (error) {
      status.textContent = "Could not open chat: " + error.message;
      submit.disabled = false;
    }
    return;
  }
  const history = state.messages.slice(-8);
  document.body.classList.add("chat-expanded");
  state.messages.push({role: "user", content: message});
  addMessage("user", message);
  const streamingMessage = addMessage("assistant", "", {state: "pending"});
  scrollChatToLatest();
  const streamingBody = streamingMessage?.querySelector(".message-body");
  input.value = "";
  submit.disabled = true;
  if (cancel) { cancel.hidden = false; cancel.disabled = false; }
  setContextMutationState(true);
  showChatActivity();
  beginRequestStatus();
  const controller = new AbortController();
  state.requestAbortController = controller;
  try {
    let streamedAnswer = "";
    let firstVisibleTokenMs = null;
    const articleTldr = state.articleTldrPending;
    state.articleTldrPending = false;
    const requestSubmittedAt = performance.now();
    const result = await streamHomeChat({
      session_id: state.sessionId,
      chat_id: state.chatId,
      message: message,
      history: history,
      vault_mode: document.querySelector("#knowledge-mode").value || "all",
      tool_ids: Array.from(state.selectedToolIds),
      focus: currentFocus,
      article_tldr: articleTldr
    }, event => {
      if (event.type === "activity") {
        pushChatActivity(event.activity);
      } else if (event.type === "coding_started") {
        window.ariadneCodingJob?.begin(event);
      } else if (event.type === "coding_output") {
        window.ariadneCodingJob?.output(event);
      } else if (event.type === "coding_result") {
        window.ariadneCodingJob?.complete(event.result);
      } else if (event.type === "delta") {
        const delta = String(event.text || "");
        if (!delta) return;
        streamedAnswer += delta;
        if (streamingBody) streamingBody.dataset.responseStreaming = "true";
        if (streamingBody) streamingBody.innerHTML = renderMarkdown(streamedAnswer);
        if (streamingBody && firstVisibleTokenMs === null) firstVisibleTokenMs = Math.max(0, performance.now() - requestSubmittedAt);
        if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 220) {
          window.scrollTo({top: document.documentElement.scrollHeight, behavior: "auto"});
        }
      }
    }, {signal: controller.signal});
    const browserTotalElapsedMs = Math.round(Math.max(0, performance.now() - requestSubmittedAt) * 10) / 10;
    showFocus(null);
    result.timing = result.timing || {};
    result.timing.browser_total_elapsed_ms = browserTotalElapsedMs;
    if (firstVisibleTokenMs !== null) result.timing.time_to_first_visible_token_ms = Math.round(firstVisibleTokenMs * 10) / 10;
    status.textContent = "Answering…";
    const answer = String(result.answer || streamedAnswer || "").trim();
    streamingMessage?.remove();
    state.messages.push({role: "assistant", content: answer});
    addMessage("assistant", answer, result);
    const responseMessageId = result.message_id || result.turn_id;
    if (responseMessageId) {
      void postWithSessionRecovery("/api/home/response-telemetry", {
        session_id: state.sessionId, chat_id: state.chatId, message_id: responseMessageId,
        time_to_first_visible_token_ms: result.timing.time_to_first_visible_token_ms,
        browser_total_elapsed_ms: browserTotalElapsedMs,
      }).catch(() => {});
    }
    const timing = formatTiming(result.timing);
    status.textContent = result.generation_truncated
      ? "Response stopped at the output limit. Continue is available."
      : "Complete.";
    if (timing) status.textContent += " · " + timing;
    finishChatActivity();
    loadHome();
    loadRecentChats();
  } catch (error) {
    streamingMessage?.remove();
    const cancelled = error && error.name === "AbortError";
    const message = cancelled
      ? "Cancellation requested. Ariadne is stopping the active agent and releasing its model lease."
      : "I could not complete that locally: " + error.message;
    addMessage("assistant", message);
    finishChatActivity();
  } finally {
    state.requestAbortController = null;
    endRequestStatus();
    submit.disabled = false;
    if (cancel) { cancel.hidden = true; cancel.disabled = false; }
    setContextMutationState(false);
    input.focus();
  }
}
async function loadChatHealth() {
  const updated = document.querySelector("#health-updated");
  if (updated) updated.textContent = lastHealthSnapshot ? "Refreshing status…" : "Loading status…";
  try {
    const data = await getJson("/api/home/activity");
    renderHealth(data.health);
  } catch (_) {
    const root = document.querySelector("#header-health");
    if (root && !lastHealthSnapshot) root.replaceChildren(el("span", "header-health-loading", "Status unavailable"));
    if (updated) updated.textContent = lastHealthSnapshot ? "Status stale · reconnecting" : "Status unavailable";
  }
}
function closeSession() {
  if (!state.sessionId) return;
  const payload = JSON.stringify({session_id: state.sessionId, chat_id: state.chatId});
  navigator.sendBeacon("/api/session/close", new Blob([payload], {type: "application/json"}));
  state.sessionId = null;
}
async function initializeChatPage() {
  if (!(await startSession())) return;
  const params = new URLSearchParams(window.location.search);
  const requestedTools = String(params.get("tools") || "").split(",").map(value => value.trim()).filter(Boolean);
  requestedTools.forEach(toolId => state.selectedToolIds.add(toolId));
  const mode = params.get("vault_mode");
  if (mode && document.querySelector("#knowledge-mode")) document.querySelector("#knowledge-mode").value = mode === "auto" ? "all" : mode;
  const signalId = params.get("signal_id");
  const articleId = params.get("article_id");
  const articleAction = params.get("article_action") || "discussion_opened";
  state.articleTldrPending = articleAction === "tldr_opened";
  const articleStartedAt = Number(params.get("article_started_at")) || 0;
  const prompt = params.get("prompt");
  if (articleId) {
    const ready = await attachNewsArticleContext(articleId, articleAction, articleStartedAt);
    window.history.replaceState({}, "", chatUrl({chatId: state.chatId, vaultMode: mode || "", toolIds: requestedTools}));
    if (ready && prompt) {
      const input = document.querySelector("#ask-input");
      const form = document.querySelector("#ask-form");
      if (input && form) {
        input.value = prompt;
        window.setTimeout(() => form.requestSubmit(), 0);
      }
    }
    return;
  }
  if (signalId) {
    const button = document.createElement("button");
    const status = document.querySelector("#ask-status");
    button.disabled = false;
    const promoted = await promoteSignalToVault(signalId, button, status, {monitor: false});
    if (prompt && promoted && await waitForSignalArticleReady(signalId)) {
      const input = document.querySelector("#ask-input");
      const form = document.querySelector("#ask-form");
      if (input && form) {
        input.value = prompt;
        window.history.replaceState({}, "", chatUrl({chatId: state.chatId, vaultMode: mode || "", toolIds: requestedTools}));
        window.setTimeout(() => form.requestSubmit(), 0);
      }
    }
    return;
  }
  if (prompt && !state.messages.some(item => item.role === "user" && item.content === prompt)) {
    const input = document.querySelector("#ask-input");
    const form = document.querySelector("#ask-form");
    if (input && form) {
      input.value = prompt;
      window.history.replaceState({}, "", chatUrl({chatId: state.chatId, vaultMode: mode || "", toolIds: requestedTools}));
      window.setTimeout(() => form.requestSubmit(), 0);
    }
  }
}
const workbenchToggle = document.querySelector("#workbench-toggle");
const workbenchClose = document.querySelector("#workbench-close");
const workbenchMaximize = document.querySelector("#workbench-maximize");
const workbenchReopen = document.querySelector("#workbench-reopen");
const diagnosticsToggle = document.querySelector("#diagnostics-toggle");
const diagnosticsClose = document.querySelector("#diagnostics-close");
const sidebarToggle = document.querySelector("#sidebar-toggle");
const sidebarResize = document.querySelector("#sidebar-resize");

function setSidebarWidth(width, persist = true) {
  const layout = document.querySelector(".chat-layout");
  if (!layout) return;
  const safeWidth = Math.max(220, Math.min(420, Math.round(width)));
  layout.style.setProperty("--chat-sidebar-width", `${safeWidth}px`);
  if (sidebarResize) sidebarResize.setAttribute("aria-valuenow", String(safeWidth));
  if (persist) {
    try { localStorage.setItem("ariadne.chat.sidebar_width", String(safeWidth)); } catch (_) {}
  }
}

function setSidebarCollapsed(collapsed, persist = true) {
  document.body.classList.toggle("chat-sidebar-collapsed", collapsed);
  if (sidebarToggle) {
    sidebarToggle.setAttribute("aria-expanded", String(!collapsed));
    sidebarToggle.textContent = collapsed ? "Show history" : "Hide history";
  }
  if (persist) {
    try { localStorage.setItem("ariadne.chat.sidebar_collapsed", String(collapsed)); } catch (_) {}
  }
}

function initializeChatSidebar() {
  if (!CHAT_PAGE) return;
  try {
    const width = Number(localStorage.getItem("ariadne.chat.sidebar_width"));
    if (Number.isFinite(width) && width > 0) setSidebarWidth(width, false);
    setSidebarCollapsed(localStorage.getItem("ariadne.chat.sidebar_collapsed") === "true", false);
  } catch (_) {}
  sidebarToggle?.addEventListener("click", () => {
    setSidebarCollapsed(!document.body.classList.contains("chat-sidebar-collapsed"));
  });
  if (!sidebarResize) return;
  let dragging = false;
  sidebarResize.addEventListener("pointerdown", event => {
    if (window.innerWidth <= 620) return;
    dragging = true;
    sidebarResize.setPointerCapture?.(event.pointerId);
    event.preventDefault();
  });
  sidebarResize.addEventListener("pointermove", event => {
    if (!dragging) return;
    const layout = document.querySelector(".chat-layout");
    if (layout) setSidebarWidth(event.clientX - layout.getBoundingClientRect().left);
  });
  const endDrag = () => { dragging = false; };
  sidebarResize.addEventListener("pointerup", endDrag);
  sidebarResize.addEventListener("pointercancel", endDrag);
  sidebarResize.addEventListener("keydown", event => {
    const current = Number(sidebarResize.getAttribute("aria-valuenow")) || 290;
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      setSidebarWidth(current + (event.key === "ArrowRight" ? 16 : -16));
    } else if (event.key === "Home") {
      event.preventDefault();
      setSidebarWidth(220);
    } else if (event.key === "End") {
      event.preventDefault();
      setSidebarWidth(420);
    }
  });
}

function setOptionalDrawer(drawerId, open) {
  const workbench = drawerId === "workbench";
  const target = document.querySelector(workbench ? "#workbench" : "#diagnostics-drawer");
  const other = document.querySelector(workbench ? "#diagnostics-drawer" : "#workbench");
  const targetToggle = workbench ? workbenchToggle : diagnosticsToggle;
  const otherToggle = workbench ? diagnosticsToggle : workbenchToggle;
  if (!target) return;
  if (other) {
    other.hidden = true;
    other.setAttribute("aria-hidden", "true");
  }
  otherToggle?.setAttribute("aria-expanded", "false");
  target.hidden = !open;
  target.setAttribute("aria-hidden", String(!open));
  targetToggle?.setAttribute("aria-expanded", String(open));
  document.body.classList.toggle("workbench-open", workbench && open);
  workbenchReopen?.setAttribute("aria-expanded", String(workbench && open));
  if (workbenchReopen) {
    workbenchReopen.hidden = workbench && open
      || !document.body.classList.contains("coding-workbench-available")
      || Boolean(diagnosticsToggle?.getAttribute("aria-expanded") === "true" && !workbench);
  }
}

function setWorkbenchOpen(open) {
  setOptionalDrawer("workbench", open);
}
window.setCodingWorkbenchAvailable = available => {
  document.body.classList.toggle("coding-workbench-available", Boolean(available));
  if (workbenchReopen) workbenchReopen.hidden = !available || workbenchToggle?.getAttribute("aria-expanded") === "true" || diagnosticsToggle?.getAttribute("aria-expanded") === "true";
};
if (workbenchToggle) workbenchToggle.addEventListener("click", () => setWorkbenchOpen(workbenchToggle.getAttribute("aria-expanded") !== "true"));
if (workbenchClose) workbenchClose.addEventListener("click", () => setWorkbenchOpen(false));
if (workbenchMaximize) workbenchMaximize.addEventListener("click", () => {
  const maximized = !document.querySelector("#workbench")?.classList.contains("workbench-maximized");
  document.querySelector("#workbench")?.classList.toggle("workbench-maximized", maximized);
  workbenchMaximize.setAttribute("aria-pressed", String(maximized));
  workbenchMaximize.setAttribute("aria-label", maximized ? "Restore Workbench" : "Maximise Workbench");
  workbenchMaximize.title = maximized ? "Restore Workbench" : "Maximise Workbench";
  workbenchMaximize.textContent = maximized ? "❐" : "□";
});
if (workbenchReopen) {
  workbenchReopen.addEventListener("click", () => { setWorkbenchOpen(true); workbenchClose?.focus(); });
  workbenchReopen.addEventListener("mouseenter", () => setWorkbenchOpen(true));
  workbenchReopen.addEventListener("focus", () => { setWorkbenchOpen(true); workbenchClose?.focus(); });
}
if (diagnosticsToggle) diagnosticsToggle.addEventListener("click", () => setOptionalDrawer("diagnostics", diagnosticsToggle.getAttribute("aria-expanded") !== "true"));
if (diagnosticsClose) diagnosticsClose.addEventListener("click", () => setOptionalDrawer("diagnostics", false));
window.addEventListener("keydown", event => {
  if (event.key !== "Escape") return;
  if (workbenchToggle?.getAttribute("aria-expanded") === "true") { setWorkbenchOpen(false); workbenchToggle.focus(); }
  else if (diagnosticsToggle?.getAttribute("aria-expanded") === "true") { setOptionalDrawer("diagnostics", false); diagnosticsToggle.focus(); }
});

const webSearchToggle = document.querySelector("#web-search-toggle");
if (webSearchToggle) webSearchToggle.addEventListener("click", () => {
  if (state.processing) return;
  const sourceMode = document.querySelector("#knowledge-mode");
  if (!sourceMode) return;
  sourceMode.value = sourceMode.value === "local" ? "all" : "local";
  if (sourceMode.value === "local") state.selectedToolIds.delete("external-research");
  updateWebSearchControl();
  syncChatLaunchStateToUrl();
});
document.querySelector("#knowledge-mode")?.addEventListener("change", () => {
  if (document.querySelector("#knowledge-mode").value === "local") state.selectedToolIds.delete("external-research");
  updateWebSearchControl();
  syncChatLaunchStateToUrl();
});
initializeChatSidebar();
initializeQuickCapture();
const askForm = document.querySelector("#ask-form");
if (askForm) askForm.addEventListener("submit", ask);
const askCancel = document.querySelector("#ask-cancel");
if (askCancel) askCancel.addEventListener("click", () => {
  if (!state.requestAbortController) return;
  askCancel.disabled = true;
  document.querySelector("#ask-status").textContent = "Cancellation requested…";
  state.requestAbortController.abort();
});
const documentInput = document.querySelector("#document-input");
if (documentInput) documentInput.addEventListener("change", async event => {
  for (const file of Array.from(event.target.files || [])) await attachFile(file);
  event.target.value = "";
});
const toolsButton = document.querySelector("#tools-button");
if (toolsButton) toolsButton.addEventListener("click", () => {
  const palette = document.querySelector("#tools-palette");
  const open = palette.hidden;
  palette.hidden = !open;
  toolsButton.setAttribute("aria-expanded", open ? "true" : "false");
});
const newChatButton = document.querySelector("#new-chat");
if (newChatButton) newChatButton.addEventListener("click", startNewChat);
const saveButton = document.querySelector("#save-chat");
if (saveButton) saveButton.addEventListener("click", saveCurrentChat);
const exportButton = document.querySelector("#export-chat");
if (exportButton) exportButton.addEventListener("click", exportCurrentChat);
const purgeButton = document.querySelector("#purge-chat");
if (purgeButton) purgeButton.addEventListener("click", purgeCurrentChat);
const informationRefresh = document.querySelector("#information-refresh");
document.querySelector("#signal-view-discover")?.addEventListener("click", () => { void switchSignalView("discover"); });
document.querySelector("#signal-view-following")?.addEventListener("click", () => { void switchSignalView("following"); });
document.querySelector("#following-destination")?.addEventListener("change", () => {
  if (state.signalView === "following") void renderFollowingPublications();
});
const newsSeenButton = document.querySelector("#news-seen");
if (newsSeenButton) newsSeenButton.addEventListener("click", async () => {
  newsSeenButton.disabled = true;
  try {
    const history = !state.newsHistoryView;
    const response = await fetch(history ? "/api/home/news/seen" : "/api/news/briefing-snapshot");
    if (!response.ok) throw new Error("News view unavailable");
    const data = await response.json();
    state.newsHistoryView = history;
    document.querySelector("#today-list").replaceChildren();
    state.renderingHistory = true;
    renderToday(data.today || []);
    newsSeenButton.textContent = history ? "Back to Discover" : "Seen";
    newsSeenButton.setAttribute("aria-pressed", String(history));
    document.querySelector("#today-heading").textContent = history ? "Seen stories" : "Discover";
  } catch (error) { newsSeenButton.title = error.message; }
  finally { state.renderingHistory = false; newsSeenButton.disabled = false; }
});
document.querySelector("#news-refresh")?.addEventListener("click", () => {
  if (state.signalView === "following") void renderFollowingPublications();
  else window.location.reload();
});
if (informationRefresh) informationRefresh.addEventListener("click", () => loadInformation(true));
window.addEventListener("beforeunload", closeSession);
loadTools();
if (CHAT_PAGE) {
  loadChatHealth();
  initializeChatPage();
} else {
  startSession();
  loadHome({refreshNews: true});
  requestLocalWeather();
  window.setInterval(loadHome, 15000);
  window.setInterval(() => loadInformation(), 15 * 60 * 1000);
}
