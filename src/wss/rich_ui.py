"""Karten im Chat (ab 2.1.0): eine Gestaltung für Hinweis, Discovery, Konnektoren und Anträge.

Der Self-Service rendert die Karten selbst, Filter und Tool reichen sie nur weiter. So sieht jede
Karte gleich aus, egal welches Modell antwortet, und das LLM erzeugt weder HTML noch Ziele.

Open WebUI zeigt die Karte in einem abgeschotteten iframe (srcdoc, ohne allow-same-origin). Daraus
folgt:
- Alle Texte sind escaped, Ziele sind feste Portal-Anker (_UI_TARGET), nie URLs aus Daten.
- Ein Klick bittet per postMessage das Skript in der Seite (static/loader.js) um das Portal-Overlay;
  ein normaler Link landete in einem Tab ohne Anmeldung. Ohne Skript erklärt die Karte Strg-Klick.
- Auf "wss-ping" antwortet das Skript mit Farbschema und Schrift von Open WebUI, damit die Karte
  dazu passt. Ohne Antwort gelten Betriebssystem-Schema und Systemschrift.
- Der Stand ist eine Momentaufnahme; die Karte zeigt die Zeit, das Portal prüft beim Klick neu."""

import html
import re
import time
from typing import Optional
from urllib.parse import quote

from .core import ITEM_LABEL, KIND_LABEL


_UI_TARGET = re.compile(r"^#(connectors|mine|plugins)(/[A-Za-z0-9:._~%-]{1,200})?$")

# Kleine Symbole (24er Raster, Strich), eigene Zeichnungen
_UI_ICON = {
    "connector": "M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0V7zM12 17v5",
    "skill": "M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9zM18.5 15.5l.8 1.7 1.7.8-1.7.8-.8 1.7-.8-1.7-1.7-.8 1.7-.8z",
    "knowledge": "M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5zM5 19.5A1.5 1.5 0 0 0 6.5 21H19M9 7h6",
    "model": "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
    "tool": "M14.5 5.5a4 4 0 0 0-5 5L4 16l4 4 5.5-5.5a4 4 0 0 0 5-5l-2.5 2.5-3-1-1-3z",
    "prompt": "M5 7l5 5-5 5M12 18h7",
    "requests": "M9 3.5h6v3H9zM8 5H5.5v16h13V5H16M9 11h6M9 15h4",
    "search": "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM20 20l-4.6-4.6",
    "lock": "M7 11V8a5 5 0 0 1 10 0v3M5.5 11h13v10h-13zM12 15v2",
}

# Stand -> (Text, Farbe)
_UI_STATE = {
    "ready": ("Nutzbar", "ok"),
    "added": ("Hinzugefügt", "ok"),
    "pending": ("Antrag läuft", "warn"),
    "requested": ("Antrag läuft", "warn"),
    "available": ("Verfügbar", "neutral"),
    "requestable": ("Nicht freigeschaltet", "neutral"),
    "blocked": ("Nicht beantragbar", "muted"),
}
_UI_REQ_STATE = {
    "pending": ("Offen", "warn"), "approving": ("In Bearbeitung", "warn"), "approved": ("Freigegeben", "ok"),
    "rejected": ("Abgelehnt", "bad"), "failed": ("Fehler", "bad"), "withdrawn": ("Zurückgezogen", "muted"),
    "revoked": ("Entzogen", "muted"), "revoking": ("Wird entzogen", "warn"),
    "accepted": ("Angenommen", "ok"),  # Tools: approved heißt angenommen, nicht installiert (ab 1.0)
}

_UI_CSS = """
:root{--fg:#1f2328;--mut:#6b7280;--bd:rgba(0,0,0,.08);--bg:#fff;--hov:rgba(0,0,0,.025);--chip:#f4f4f5;
--btn:#18181b;--btnfg:#fff;--ok:#15803d;--okbg:rgba(22,163,74,.10);--warn:#b45309;--warnbg:rgba(245,158,11,.13);
--bad:#b91c1c;--badbg:rgba(239,68,68,.10);--neu:#3f3f46;--neubg:rgba(113,113,122,.10)}
:root.dark{--fg:#ececec;--mut:#9b9ba4;--bd:rgba(255,255,255,.09);--bg:#1d1d1f;--hov:rgba(255,255,255,.03);--chip:#2a2a2d;
--btn:#f4f4f5;--btnfg:#18181b;--ok:#4ade80;--okbg:rgba(74,222,128,.12);--warn:#fbbf24;--warnbg:rgba(251,191,36,.12);
--bad:#f87171;--badbg:rgba(248,113,113,.12);--neu:#d4d4d8;--neubg:rgba(212,212,216,.09)}
@media (prefers-color-scheme:dark){:root:not(.themed){--fg:#ececec;--mut:#9b9ba4;--bd:rgba(255,255,255,.09);--bg:#1d1d1f;
--hov:rgba(255,255,255,.03);--chip:#2a2a2d;--btn:#f4f4f5;--btnfg:#18181b;--ok:#4ade80;--okbg:rgba(74,222,128,.12);
--warn:#fbbf24;--warnbg:rgba(251,191,36,.12);--bad:#f87171;--badbg:rgba(248,113,113,.12);--neu:#d4d4d8;--neubg:rgba(212,212,216,.09)}}
*{box-sizing:border-box}
html,body{margin:0;background:transparent}
body{font:14px/1.45 var(--font,-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif);
color:var(--fg);-webkit-font-smoothing:antialiased;padding:1px}
.card{border:1px solid var(--bd);background:var(--bg);border-radius:16px;overflow:hidden;max-width:720px}
.hd{display:flex;align-items:center;gap:10px;padding:12px 14px 10px}
.hd .ic{background:var(--chip)}
.hd .t{font-weight:600;font-size:14px}
.hd .s{font-size:12px;color:var(--mut)}
.ic{flex:none;width:30px;height:30px;border-radius:9px;display:grid;place-items:center;background:var(--chip);color:var(--fg)}
.ic svg{width:16px;height:16px}
.grp{padding:8px 14px 2px;font-size:11px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--mut)}
.row{display:flex;align-items:center;gap:10px;padding:9px 14px;border-top:1px solid var(--bd)}
.grp+.row{border-top:0}
.row:hover{background:var(--hov)}
.main{min-width:0;flex:1}
.name{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.meta{font-size:12px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.desc{font-size:12.5px;color:var(--mut);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.side{display:flex;align-items:center;gap:8px;flex:none}
.pill{font-size:11.5px;font-weight:500;padding:2px 8px;border-radius:999px;white-space:nowrap}
.pill.ok{color:var(--ok);background:var(--okbg)}.pill.warn{color:var(--warn);background:var(--warnbg)}
.pill.bad{color:var(--bad);background:var(--badbg)}.pill.neutral{color:var(--neu);background:var(--neubg)}
.pill.muted{color:var(--mut);background:transparent;border:1px solid var(--bd)}
a.btn{font-size:12.5px;font-weight:500;text-decoration:none;white-space:nowrap;padding:5px 12px;border-radius:999px;
background:var(--btn);color:var(--btnfg);transition:opacity .15s}
a.btn:hover{opacity:.85}
a.btn.sec{background:transparent;color:var(--fg);border:1px solid var(--bd)}
a.btn.sec:hover{background:var(--hov);opacity:1}
.ft{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 14px;border-top:1px solid var(--bd);
font-size:11.5px;color:var(--mut)}
.ft a{color:var(--fg);text-decoration:none;font-weight:500}
.ft a:hover{text-decoration:underline}
.empty{padding:6px 14px 14px;font-size:13px;color:var(--mut)}
#note{margin:0;padding:8px 14px;font-size:12px;color:var(--mut);border-top:1px solid var(--bd)}
@media (max-width:460px){.row.act{flex-wrap:wrap}.row.act .side{width:100%;padding-left:40px}.desc{-webkit-line-clamp:3}}
"""

_UI_JS = """
(()=>{const root=document.documentElement;let linked=false;
const fit=()=>parent.postMessage({type:"iframe:height",height:Math.ceil(root.getBoundingClientRect().height)},"*");
const ts=document.querySelector("[data-ts]");
if(ts){try{ts.textContent=new Date(+ts.dataset.ts).toLocaleString("de-DE",{dateStyle:"short",timeStyle:"short"})}catch(e){}}
addEventListener("message",e=>{const d=e.data;if(e.source!==parent||!d||d.type!=="wss-pong")return;
linked=true;root.classList.add("themed");root.classList.toggle("dark",!!d.dark);
if(typeof d.font==="string"&&d.font.length<300)root.style.setProperty("--font",d.font);fit();});
parent.postMessage({type:"wss-ping"},"*");
document.addEventListener("click",e=>{const a=e.target.closest&&e.target.closest("a[data-hash]");
if(!a||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey)return;e.preventDefault();
if(linked)parent.postMessage({type:"wss-open",hash:a.dataset.hash},"*");
else{const n=document.getElementById("note");if(n){n.hidden=false;fit();}}});
addEventListener("load",fit);fit();if(window.ResizeObserver)new ResizeObserver(fit).observe(document.body);})();
"""


def _ui_e(value, limit: int = 200) -> str:
    """Einzeilig, gekürzt, escaped."""
    return html.escape(" ".join(str(value or "").split())[:limit], quote=True)


def _ui_icon(kind: str) -> str:
    d = _UI_ICON.get(kind, _UI_ICON["search"])
    return (f'<span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{d}"/></svg></span>')


def _ui_pill(state: str, table: Optional[dict] = None) -> str:
    text, tone = (table or _UI_STATE).get(state, (state, "neutral"))
    return f'<span class="pill {tone}">{html.escape(text)}</span>'


def _ui_button(label: str, target: str, base: str, secondary: bool = False) -> str:
    if not _UI_TARGET.match(target or ""):
        return ""
    cls = "btn sec" if secondary else "btn"
    return (f'<a class="{cls}" href="{html.escape(base + target, quote=True)}" data-hash="{html.escape(target, quote=True)}" '
            f'target="_blank" rel="noopener">{html.escape(label)}</a>')


def _ui_row(item: dict, base: str) -> str:
    """item: kind, name, meta, desc, state, action (Text), target, secondary, pill.
    Der Stand steht als Pille rechts, außer ein Hauptbutton sagt schon, was zu tun ist (pill=None),
    oder die Gruppe nennt ihn (pill=False)."""
    button = _ui_button(item["action"], item["target"], base, item.get("secondary", False)) \
        if item.get("action") and item.get("target") else ""
    pill = item.get("pill")
    if pill is None:
        pill = not button or item.get("secondary", False)
    side = (_ui_pill(item["state"], item.get("state_table")) if pill else "") + button
    meta = f'<div class="meta">{_ui_e(item["meta"], 120)}</div>' if item.get("meta") else ""
    desc = f'<div class="desc">{_ui_e(item["desc"], 240)}</div>' if item.get("desc") else ""
    row = "row act" if button else "row"
    return (f'<div class="{row}">{_ui_icon(item.get("kind", ""))}<div class="main"><div class="name">{_ui_e(item["name"], 90)}</div>'
            f'{meta}{desc}</div><div class="side">{side}</div></div>')


def _ui_page(icon: str, title: str, subtitle: str, body: str, base: str, footer_label: str = "",
             footer_target: str = "") -> str:
    """Ganze Seite für das iframe: Kopf, Inhalt, Fuß mit Zeitpunkt und Link ins Portal."""
    link = ""
    if footer_label and _UI_TARGET.match(footer_target or ""):
        link = (f'<a href="{html.escape(base + footer_target, quote=True)}" data-hash="{html.escape(footer_target, quote=True)}" '
                f'target="_blank" rel="noopener">{html.escape(footer_label)} →</a>')
    now = int(time.time() * 1000)
    return ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<style>{_UI_CSS}</style></head><body><div class="card">'
            f'<div class="hd">{_ui_icon(icon)}<div><div class="t">{html.escape(title)}</div>'
            f'<div class="s">{html.escape(subtitle)}</div></div></div>{body}'
            f'<div class="ft"><span>Self-Service · Stand <span data-ts="{now}"></span></span>{link}</div>'
            '<p id="note" hidden>Von hier öffnet sich der Link nur mit Strg- bzw. ⌘-Klick in einem neuen Tab. '
            'Oder im Self-Service im Menü links.</p>'
            f'</div><script>{_UI_JS}</script></body></html>')


def _ui_target_entry(entry_id: str) -> str:
    return "#plugins/" + re.sub(r"[^A-Za-z0-9._~-]", "", str(entry_id))[:100]


def _ui_target_connector(key: str) -> str:
    return "#connectors/" + quote(str(key), safe=":._-~")[:180]


# ---- Karten ----

def _ui_hint_card(connectors: list[dict], suggestions: list[dict], base: str) -> str:
    """Hinweis zur Nachricht: Konnektoren ohne Zugriff und passende Katalogeinträge."""
    rows = []
    for h in connectors:
        item = {"kind": "connector", "name": h["name"], "desc": h.get("description") or "", "meta": "Konnektor"}
        if h["state"] == "requestable":
            item.update(state="requestable", action="Zugriff beantragen", target=h["target"])
        elif h["state"] == "pending":
            item.update(state="pending", action="Meine Anträge", target="#mine", secondary=True)
        else:
            item.update(state="blocked", desc=h.get("blocked_reason") or item["desc"])
        rows.append(_ui_row(item, base))
    for s in suggestions:
        rows.append(_ui_row(_ui_entry_item(s), base))
    n_conn, n_sugg = len(connectors), len(suggestions)
    if n_conn and not n_sugg:
        title = "Konnektor nicht freigeschaltet" if n_conn == 1 else f"{n_conn} Konnektoren nicht freigeschaltet"
        sub = "Für diese Anfrage fehlt Ihnen der Zugriff."
        icon = "lock"
    elif n_sugg and not n_conn:
        title = "Passt zu Ihrer Anfrage"
        sub = "Aus dem Katalog"
        icon = "search"
    else:
        title = "Für diese Anfrage"
        sub = "Nicht freigeschaltet oder aus dem Katalog"
        icon = "search"
    return _ui_page(icon, title, sub, "".join(rows), base)


def _ui_entry_item(r: dict) -> dict:
    """Katalogeintrag bzw. Konnektor aus der Discovery als Zeile."""
    kind = r["item_type"]
    meta = " · ".join(x for x in (r.get("type_label") or ITEM_LABEL.get(kind, kind), r.get("category") or "") if x)
    item = {"kind": kind, "name": r["title"], "meta": meta, "desc": r.get("summary") or ""}
    state = r["state"]
    if state in ("added", "ready"):
        item.update(state=state, action="Details", target=r["target"], secondary=True)
    elif state in ("requested", "pending"):
        item.update(state=state, action="Meine Anträge", target="#mine", secondary=True)
    elif state == "blocked":
        item.update(state="blocked")
    else:
        label = "Zugriff beantragen" if kind == "connector" else "Hinzufügen"
        item.update(state="available" if kind != "connector" else "requestable", action=label, target=r["target"])
    return item


def _ui_discovery_card(query: str, results: list[dict], base: str) -> str:
    rows = "".join(_ui_row(_ui_entry_item(r), base) for r in results)
    if not rows:
        rows = '<div class="empty">Nichts Passendes im Katalog gefunden. Im Self-Service können Sie selbst suchen.</div>'
    title = f"Im Katalog: „{' '.join(query.split())[:60]}“" if query.strip() else "Im Katalog"
    sub = f"{len(results)} Treffer" if results else "Keine Treffer"
    return _ui_page("search", title, sub, rows, base, "Alle Plugins", "#plugins")


def _ui_connectors_card(items: list[dict], base: str, limit_per_group: int = 6) -> str:
    groups = [("ready", "Nutzbar"), ("pending", "Antrag läuft"), ("requestable", "Beantragbar"), ("blocked", "Nicht beantragbar")]
    body = []
    for state, label in groups:
        part = [i for i in items if i["state"] == state]
        if not part:
            continue
        body.append(f'<div class="grp">{html.escape(label)} · {len(part)}</div>')
        for i in part[:limit_per_group]:
            item = {"kind": "connector", "name": i["name"], "desc": i.get("description") or "", "state": state,
                    "meta": i.get("meta") or "", "pill": state in ("ready", "blocked")}  # sonst nennt die Gruppe den Stand
            if state == "requestable":
                item.update(action="Beantragen", target=i["target"])
            elif state == "pending":
                item.update(action="Meine Anträge", target="#mine", secondary=True)
            elif state == "blocked":
                item["desc"] = i.get("blocked_reason") or item["desc"]
            body.append(_ui_row(item, base))
        if len(part) > limit_per_group:
            body.append(f'<div class="empty">+ {len(part) - limit_per_group} weitere im Self-Service</div>')
    if not body:
        body.append('<div class="empty">Für Sie sind keine Konnektoren eingerichtet.</div>')
    ready = sum(1 for i in items if i["state"] == "ready")
    return _ui_page("connector", "Ihre Konnektoren", f"{ready} von {len(items)} nutzbar", "".join(body), base,
                    "Alle Konnektoren", "#connectors")


def _ui_requests_card(items: list[dict], base: str) -> str:
    rows = []
    for r in items:
        meta = " · ".join(x for x in (KIND_LABEL.get(r["kind"], r["kind"]), r.get("date") or "") if x)
        icon = {"connector": "connector", "knowledge": "knowledge", "tool": "tool", "skill": "skill"}.get(
            r["kind"], r.get("target_type") if r.get("target_type") in _UI_ICON else "requests")
        rows.append(_ui_row({"kind": icon, "name": r["name"], "meta": meta, "desc": r.get("note") or "",
                             "state": "accepted" if r["kind"] == "tool" and r["status"] == "approved" else r["status"],
                             "state_table": _UI_REQ_STATE}, base))
    if not rows:
        rows.append('<div class="empty">Sie haben noch keine Anträge gestellt.</div>')
    open_ = sum(1 for r in items if r["status"] in ("pending", "approving", "revoking"))
    sub = (f"Die letzten {len(items)}, davon {open_} offen" if open_ else f"Die letzten {len(items)}") if items else "Keine Anträge"
    return _ui_page("requests", "Ihre Anträge", sub, "".join(rows), base, "Alle Anträge", "#mine")
