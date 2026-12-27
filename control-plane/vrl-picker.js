/* Shared reference picker and explicit output registration for Ariadne. */
window.ariadneVRL = (() => {
  const base = "/vrl/api/v1/";
  async function api(path, method = "GET", body) {
    const r = await fetch(base + path, {method, headers:body ? {"Content-Type":"application/json"} : {},
      body:body ? JSON.stringify(body) : undefined});
    const data = await r.json();
    if (!r.ok) throw new Error(data.error || "VRL is unavailable. Start the library service.");
    return data;
  }
  function element(tag, text) {
    const el = document.createElement(tag); if (text) el.textContent = text; return el;
  }
  function dialog(title) {
    const d = element("dialog"); d.style.cssText = "width:min(760px,94vw);max-height:85vh;overflow:auto;background:#172430;color:#e4edf4;border:1px solid #435869;border-radius:12px;padding:20px";
    d.append(element("h2", title)); document.body.append(d);
    d.addEventListener("close", () => d.remove(), {once:true}); return d;
  }
  function button(text, action) {
    const b = element("button", text); b.type = "button"; b.className = "ws-button"; b.onclick = action; return b;
  }
  async function pick() {
    return new Promise(resolve => {
      const d = dialog("Select an approved reference");
      const search = element("input"); search.placeholder = "Search approved assets"; search.className = "ws-input";
      const status = element("p"); status.setAttribute("role","status");
      const grid = element("div"); grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fill,minmax(130px,1fr));gap:10px";
      let selected = false, revision = 0, offset = 0;
      const more = button("Load more", () => load(false));
      async function load(reset = true) {
        const rev = ++revision;
        if (reset) { offset = 0; grid.replaceChildren(); }
        status.textContent = "Loading references…";
        try {
          const result = await api("assets?approved=true&limit=60&offset=" + offset + "&q=" + encodeURIComponent(search.value));
          if (rev !== revision) return;
          result.items.forEach(item => {
            const b = button("", () => { selected = true; resolve(item); d.close(); });
            const img = element("img"); img.src = base + "assets/" + item.id + "/thumbnail";
            img.alt = ""; img.loading = "lazy"; img.style.cssText = "width:100%;height:100px;object-fit:contain";
            b.append(img, element("span", item.title)); grid.append(b);
          });
          offset += result.items.length; more.hidden = offset >= result.total;
          status.textContent = offset + " of " + result.total;
        } catch (e) { status.textContent = e.message; more.hidden = true; }
      }
      search.oninput = () => load();
      d.append(search, status, grid, more, button("Cancel", () => d.close()));
      d.addEventListener("close", () => { if (!selected) resolve(null); });
      d.showModal(); void load();
    });
  }
  function mount(anchor, onSelect) {
    if (!anchor) return;
    const row = element("div"); row.className = "card-actions";
    const label = element("span", "No library reference selected.");
    let selected = null;
    const choose = button("Choose library reference", async () => {
      const item = await pick(); if (!item) return;
      try { await onSelect(item); selected = item; label.textContent = item.title; }
      catch (e) { label.textContent = e.message; }
    });
    const clear = button("Clear reference", () => {
      selected = null; label.textContent = "No library reference selected."; void onSelect(null);
    });
    row.append(choose, clear, label); anchor.after(row);
    return () => selected;
  }
  async function register(url, provenance) {
    const d = dialog("Approve and register image");
    const name = element("input"); name.placeholder = "Reference name"; name.className = "ws-input";
    const category = element("select"); category.className = "ws-select";
    const status = element("p"); status.setAttribute("role","status");
    let info;
    try { info = await api("info"); info.categories.forEach(c => category.add(new Option(c,c))); }
    catch (e) { d.append(element("p", e.message), button("Close", () => d.close())); d.showModal(); return; }
    const save = button("Approve and register", async () => {
      if (!name.value.trim()) { status.textContent = "Enter a reference name."; return; }
      save.disabled = true;
      try {
        const response = await fetch(url); if (!response.ok) throw new Error("Output unavailable.");
        const blob = await response.blob();
        const data = await new Promise((resolve,reject) => {
          const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(",")[1]);
          reader.onerror = reject; reader.readAsDataURL(blob);
        });
        const asset = await api("assets", "POST", {title:name.value, kind:"generated", data, provenance});
        await api("assets/" + asset.id, "PATCH", {approved:true});
        await api("references", "POST", {name:name.value, category:category.value, asset_ids:[asset.id], master_id:asset.id});
        d.close();
      } catch (e) { status.textContent = e.message; save.disabled = false; }
    });
    d.append(name, category, status, save, button("Cancel", () => d.close())); d.showModal();
  }
  return {mount, register, pick};
})();
