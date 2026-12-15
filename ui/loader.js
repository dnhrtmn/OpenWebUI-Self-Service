// Eintrag in der Seitenleiste von Open WebUI für das Self-Service-Portal (OpenWebUI-Self-Service, ab 2.0).
// Die Function hängt diesen Block an /static/loader.js an und entfernt ihn beim Deaktivieren.
// Sichtbar nur, wenn /api/me des Portals antwortet und der Eintrag eingeschaltet ist.
(() => {
  if (window.__wssSidebar) return;
  window.__wssSidebar = true;
  const CFG = __WSS_CONFIG__;
  const ATTR = "data-wss-entry";
  const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9M8 5.25l8 4.5"/></svg>';
  const state = { token: undefined, allowed: false, embed: true, busy: false };

  // Darf die Person den Eintrag sehen? Einmal je Anmeldung nachfragen.
  async function check() {
    const token = localStorage.getItem("token");
    if (token === state.token || state.busy) return;
    state.busy = true;
    try {
      if (!token) {
        state.allowed = false;
      } else {
        const r = await fetch(CFG.prefix + "/api/me", { headers: { Authorization: "Bearer " + token } });
        state.allowed = r.ok && (await r.json()).plugins === true;
        // Verbietet Open WebUI das Einbetten (XFRAME_OPTIONS, eigene CSP), öffnet der Eintrag eine eigene Seite.
        const xfo = (r.headers.get("x-frame-options") || "").toUpperCase();
        const csp = r.headers.get("content-security-policy") || "";
        state.embed = xfo !== "DENY" && !/frame-ancestors\s+'none'/i.test(csp);
      }
    } catch (e) {
      state.allowed = false;
    } finally {
      state.token = token;
      state.busy = false;
      schedule();
    }
  }

  // Die vorhandene Zeile „Workspace“ (sonst Notizen, Suche, Neuer Chat) als Vorlage nehmen: gleiche Optik in hell und dunkel.
  function anchor() {
    const nav = document.getElementById("sidebar");
    if (!nav) return null;
    const a = nav.querySelector('a[href="/workspace"], a[href^="/workspace/"]') || nav.querySelector('a[href="/notes"]') ||
      nav.querySelector("#sidebar-search-button") || nav.querySelector("#sidebar-new-chat-button");
    return a ? { nav, a } : null;
  }

  function rowOf(el, nav) {
    let row = el;
    while (row.parentElement && row.parentElement !== nav &&
           row.parentElement.querySelectorAll("a[href], button").length <= 1) row = row.parentElement;
    return row;
  }

  function textNode(root, text) {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) if (text && n.nodeValue.trim() === text) return n;
    return null;
  }

  function entry(row, a) {
    const label = (a.textContent || "").trim();
    const node = row.cloneNode(true);
    node.setAttribute(ATTR, "1");
    [node, ...node.querySelectorAll("[id], [aria-current], [data-sveltekit-preload-data]")].forEach(e => {
      e.removeAttribute("id"); e.removeAttribute("aria-current"); e.removeAttribute("data-sveltekit-preload-data");
    });
    const link = node.matches("a, button") ? node : node.querySelector("a[href], button");
    node.querySelectorAll("button").forEach(b => { if (b !== link && !b.contains(link)) b.remove(); });
    if (link) {
      if (link.tagName === "A") link.setAttribute("href", CFG.prefix + "#plugins");
      link.setAttribute("aria-label", CFG.label);
      link.setAttribute("title", CFG.label);
    }
    const svg = node.querySelector("svg");
    if (svg) {
      const box = document.createElement("div");
      box.innerHTML = ICON;
      const icon = box.firstElementChild;
      if (svg.getAttribute("class")) icon.setAttribute("class", svg.getAttribute("class"));
      svg.replaceWith(icon);
    }
    const t = textNode(node, label);
    if (t) t.nodeValue = t.nodeValue.replace(label, CFG.label);
    return node;
  }

  function inject() {
    check();
    const present = document.querySelectorAll("[" + ATTR + "]");
    if (!state.allowed) { present.forEach(n => n.remove()); return; }
    const hit = anchor();
    if (!hit || hit.nav.querySelector("[" + ATTR + "]")) return;
    try {
      const row = rowOf(hit.a, hit.nav);
      row.after(entry(row, hit.a));
    } catch (e) {
      console.warn("[Self-Service] Eintrag in der Seitenleiste nicht möglich", e);
    }
  }

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; inject(); });
  }

  // Overlay mit dem Portal (eigene Route, eigene CSP), schließt mit Esc, Klick daneben oder ×.
  let overlay = null;
  function onKey(e) { if (e.key === "Escape") { e.preventDefault(); close(); } }
  function close() {
    if (!overlay) return;
    overlay.remove();
    overlay = null;
    document.removeEventListener("keydown", onKey, true);
  }
  function open() {
    if (!state.embed) { location.href = CFG.prefix + "#plugins"; return; }
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.setAttribute("data-wss-overlay", "1");
    overlay.style.cssText = "position:fixed;inset:0;z-index:99999;background:rgba(0,0,0,.45);display:flex;" +
      "align-items:center;justify-content:center;padding:2vh 2vw";
    const box = document.createElement("div");
    box.style.cssText = "position:relative;width:min(1200px,100%);height:100%;border-radius:14px;overflow:hidden;" +
      "box-shadow:0 20px 60px rgba(0,0,0,.35);background:Canvas";
    const frame = document.createElement("iframe");
    frame.src = CFG.prefix + "?embed=1#plugins";
    frame.title = CFG.label;
    frame.style.cssText = "width:100%;height:100%;border:0;display:block";
    const x = document.createElement("button");
    x.type = "button";
    x.textContent = "×";
    x.setAttribute("aria-label", "Schließen");
    x.setAttribute("data-wss-close", "1");
    x.style.cssText = "position:absolute;top:8px;right:12px;width:32px;height:32px;border:0;border-radius:8px;" +
      "font-size:22px;line-height:32px;cursor:pointer;background:rgba(127,127,127,.18);color:CanvasText";
    x.addEventListener("click", close);
    box.append(frame, x);
    overlay.append(box);
    overlay.addEventListener("mousedown", e => { if (e.target === overlay) close(); });
    document.body.append(overlay);
    document.addEventListener("keydown", onKey, true);
    frame.focus();
  }

  // Esc im Portal (iframe) schließt das Overlay
  window.addEventListener("message", e => {
    if (e.origin === location.origin && e.data && e.data.type === "wss-close") close();
  });
  // Ein Klick öffnet das Overlay, mit Strg oder Mittelklick bleibt der Link ein normaler Link.
  const hitOf = e => e.target && e.target.closest && e.target.closest("[" + ATTR + "]");
  window.addEventListener("click", e => {
    if (!hitOf(e) || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    open();
  }, true);
  window.addEventListener("keydown", e => {
    if ((e.key === "Enter" || e.key === " ") && hitOf(e)) { e.preventDefault(); e.stopImmediatePropagation(); open(); }
  }, true);

  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  schedule();
})();
