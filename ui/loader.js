// Eintrag in der Seitenleiste von Open WebUI für das Self-Service-Portal (OpenWebUI-Self-Service, ab 2.0),
// ab 2.0.0-phase1.2 auch Ziel für Links aus Karten im Chat (Valve chat_links).
// Die Function hängt diesen Block an /static/loader.js an und entfernt ihn beim Deaktivieren.
// Sichtbar nur, wenn /api/sidebar des Portals antwortet und der Eintrag eingeschaltet ist.
(() => {
  if (window.__wssSidebar) return;
  window.__wssSidebar = true;
  const CFG = __WSS_CONFIG__;
  const ATTR = "data-wss-entry";
  const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9M8 5.25l8 4.5"/></svg>';
  const state = { allowed: false, embed: true, busy: false, next: 0, miss: 0 };
  const OK_AFTER = 300000, RETRY_AFTER = 10000;  // ms: erneut fragen nach Erfolg bzw. nach einem vorübergehenden Fehler
  const AUTH_RETRY = 2000, AUTH_TRIES = 5;      // 401 beim Laden: Open WebUI erneuert die Sitzung evtl. gerade

  // An- und Abmeldung (ab 2.1.1): Seit Open WebUI 0.14.2 liegt kein Token mehr im localStorage, angemeldet wird per
  // HttpOnly-Cookie. Den Stand verwirft deshalb die Anmeldeseite (/auth) und der Kanal "webui-session", über den
  // Open WebUI An- und Abmeldungen an alle Fenster meldet. Danach wird sofort neu gefragt.
  const onAuthPage = () => location.pathname === "/auth" || location.pathname.startsWith("/auth/");
  function reset() { state.allowed = false; state.next = 0; state.miss = 0; }
  try {
    new BroadcastChannel("webui-session").onmessage = e => {
      if (e.data === "login" || e.data === "logout") { reset(); schedule(); }
    };
  } catch (e) { /* ohne BroadcastChannel: Anmeldeseite und Fünf-Minuten-Takt reichen */ }

  // Darf die Person den Eintrag sehen? Nach jeder Anmeldung, danach alle fünf Minuten (Valves können sich ändern).
  // Vorübergehende Fehler (Netz, 5xx, Neustart) lassen den bisherigen Stand stehen und fragen nach 10 s erneut.
  async function check() {
    if (onAuthPage()) { reset(); return; }
    if (state.busy || Date.now() < state.next) return;
    state.busy = true;
    let wait = OK_AFTER;
    try {
      const r = await fetch(CFG.prefix + "/api/sidebar", { credentials: "same-origin", cache: "no-store" });
      if (r.ok) {
        state.miss = 0;
        state.allowed = (await r.json()).enabled === true;
        // Verbietet Open WebUI das Einbetten (XFRAME_OPTIONS, eigene CSP), öffnet der Eintrag eine eigene Seite.
        const xfo = (r.headers.get("x-frame-options") || "").toUpperCase();
        const csp = r.headers.get("content-security-policy") || "";
        state.embed = xfo !== "DENY" && !/frame-ancestors\s+'none'/i.test(csp);
      } else if (r.status === 401) {
        state.allowed = false;  // abgemeldet oder Zugangstoken gerade abgelaufen: erst kurz, dann im normalen Takt
        if (state.miss++ < AUTH_TRIES) wait = AUTH_RETRY;
      } else if (r.status === 403 || r.status === 404) {
        state.allowed = false;  // Portal aus oder Function inaktiv: eindeutige Antwort
      } else {
        wait = RETRY_AFTER;
      }
    } catch (e) {
      wait = RETRY_AFTER;
    } finally {
      state.next = Date.now() + wait;
      state.busy = false;
      setTimeout(schedule, wait + 50);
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
  function open(hash) {
    hash = hash || "#plugins";
    if (!state.embed) { location.href = CFG.prefix + hash; return; }
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.setAttribute("data-wss-overlay", "1");
    overlay.style.cssText = "position:fixed;inset:0;z-index:99999;background:rgba(0,0,0,.45);display:flex;" +
      "align-items:center;justify-content:center;padding:2vh 2vw";
    const box = document.createElement("div");
    box.style.cssText = "position:relative;width:min(1200px,100%);height:100%;border-radius:14px;overflow:hidden;" +
      "box-shadow:0 20px 60px rgba(0,0,0,.35);background:Canvas";
    const frame = document.createElement("iframe");
    frame.src = CFG.prefix + "?embed=1" + hash;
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
  // Karten im Chat (Filter „Konnektor-Hinweis“, ab 2.0.0-phase1.2) laufen in einem abgeschotteten iframe
  // (srcdoc, Herkunft "null"). Ein Link daraus öffnete das Portal in einem ebenso abgeschotteten Tab ohne
  // Anmeldung. Deshalb bittet die Karte per Nachricht um das Overlay. Angenommen nur von iframes in einer
  // Chat-Antwort und nur für feste Ziele im Portal; die Antwort auf "wss-ping" verrät nur Farbschema und Schrift.
  const CARD_TARGET = /^#(connectors|mine|plugins)(\/[A-Za-z0-9:._~%-]{1,200})?$/;
  // Karten hängen an der Antwort (Filter) oder an einem Tool-Aufruf (Plugin Discovery, ab 2.1.0)
  const CARD_FRAMES = '[id$="-embeds-container"] iframe, [id*="-tool-call-embed-"] iframe';
  window.addEventListener("message", e => {
    const d = e.data;
    if (!d || typeof d !== "object" || (d.type !== "wss-ping" && d.type !== "wss-open")) return;
    const frame = [...document.querySelectorAll(CARD_FRAMES)].find(f => f.contentWindow === e.source);
    if (!frame) return;
    if (d.type === "wss-ping") {
      e.source.postMessage({ type: "wss-pong", dark: document.documentElement.classList.contains("dark"),
                             font: getComputedStyle(document.body).fontFamily }, "*");
    } else if (typeof d.hash === "string" && CARD_TARGET.test(d.hash)) {
      open(d.hash);
    }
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
