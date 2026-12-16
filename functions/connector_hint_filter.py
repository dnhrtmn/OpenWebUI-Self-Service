"""
title: Konnektor-Hinweis (Self-Service)
author: dnhrtmn
version: 1.1.0
required_open_webui_version: 0.13.0
description: Erkennt im Chat Konnektoren, die es gibt, die für die Person aber nicht freigeschaltet sind. Sagt dem Modell, wie es damit umgehen soll, und hängt an genau diese Antwort eine Karte mit Link zum Antrag. Braucht die Event-Function „Workspace Self-Service“ ab 2.0.0-phase1.2.
"""

# ---------------------------------------------------------------------------
# Teil des Repositorys OpenWebUI-Self-Service (docs/chat-hinweis.md). Diese Datei wird nicht gebaut.
#
# Ablauf im Inlet:
#   1. Schnittstelle der Event-Function holen: __request__.app.state.wss_chat (api >= 1).
#   2. Letzte Nachricht der Person und das Modell übergeben. Die Event-Function erkennt
#      Konnektoren (Name, ID, Suchbegriffe, Katalog, Beschreibung; am Modell hinterlegte) und
#      liefert nur die, auf die die Person keinen Zugriff hat, ohne verborgene und deaktivierte.
#   3. Treffer als Hinweis an die Systemnachricht anhängen.
#   4. Karte an die Antwort hängen (Ereignis "embeds", Open WebUI speichert sie mit der Nachricht),
#      optional ein Toast.
#
# Die Karte läuft in einem abgeschotteten iframe ohne Anmeldung. Ein normaler Link daraus öffnete das
# Portal in einem ebenso abgeschotteten Tab, in dem es nicht angemeldet ist. Deshalb bittet die Karte
# per postMessage das Skript der Event-Function in der Seite (static/loader.js, Valve chat_links oder
# sidebar_enabled) um das Portal-Overlay. Fehlt das Skript, sagt die Karte beim Klick, wie man den
# Link in einem neuen Tab öffnet (Strg- bzw. Cmd-Klick).
#
# Fehler, eine fehlende oder alte Schnittstelle und Zeitüberschreitung lassen die Anfrage
# unverändert durch. Der Filter blockiert nie einen Chat.
# ---------------------------------------------------------------------------

import asyncio
import html
import logging
from typing import Optional
from urllib.parse import quote

from pydantic import BaseModel, Field

log = logging.getLogger("connector_hint_filter")

BRIDGE_ATTR = "wss_chat"
MIN_API = 1
STATE_TEXT = {
    "requestable": "für die Person nicht freigeschaltet, noch nicht beantragt",
    "pending": "für die Person nicht freigeschaltet, ihr Antrag wird gerade geprüft",
    "blocked": "für die Person nicht freigeschaltet, Anträge sind nicht möglich",
}


def _bridge(request):
    bridge = getattr(getattr(getattr(request, "app", None), "state", None), BRIDGE_ATTR, None)
    return bridge if getattr(bridge, "api", 0) >= MIN_API else None


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # Bilder und Dateien: nur die Textteile
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _one_line(value: str, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _append_system(messages: list, text: str) -> None:
    """An die erste Systemnachricht anhängen, sonst eine voranstellen. Open WebUI setzt den
    Systemprompt des Modells später davor (add_or_update_system_message), beides bleibt erhalten."""
    if messages and messages[0].get("role") == "system":
        content = messages[0].get("content")
        if isinstance(content, list):
            content.append({"type": "text", "text": text})
        else:
            messages[0]["content"] = f"{content}\n\n{text}" if content else text
    else:
        messages.insert(0, {"role": "system", "content": text})


def _hash(hint: dict) -> str:
    """Ziel im Portal: Antrag zu diesem Konnektor bzw. „Meine Anträge“. Zeichen wie im loader.js geprüft."""
    if hint["state"] == "pending":
        return "#mine"
    return "#connectors/" + quote(hint["key"], safe=":._-~")


_CARD_CSS = """
:root{--fg:#18181b;--mut:#71717a;--bd:rgba(127,127,127,.28);--bg:rgba(127,127,127,.06);--btn:#18181b;--btnfg:#fff}
:root.dark{--fg:#e5e5e5;--mut:#a1a1aa;--btn:#f4f4f5;--btnfg:#18181b}
@media (prefers-color-scheme:dark){:root:not(.themed){--fg:#e5e5e5;--mut:#a1a1aa;--btn:#f4f4f5;--btnfg:#18181b}}
html,body{margin:0;background:transparent}
body{font:14px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:var(--fg)}
.card{border:1px solid var(--bd);background:var(--bg);border-radius:14px;padding:10px 14px}
.head{display:flex;align-items:center;gap:6px;font-size:12px;color:var(--mut);margin-bottom:4px}
.head svg{width:14px;height:14px}
.row{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:8px 0}
.row+.row{border-top:1px solid var(--bd)}
.name{font-weight:600}.desc{color:var(--mut);font-size:13px}
a.btn,.tag{white-space:nowrap;border-radius:999px;font-size:13px;padding:6px 12px;text-decoration:none}
a.btn{background:var(--btn);color:var(--btnfg)}
a.btn.sec{background:transparent;color:var(--fg);border:1px solid var(--bd)}
.tag{color:var(--mut);border:1px solid var(--bd);padding:4px 10px;font-size:12px}
.side{display:flex;gap:6px;align-items:center}
#note{margin:6px 0 2px;font-size:12px;color:var(--mut)}
"""

_CARD_JS = """
(()=>{const root=document.documentElement;let linked=false;
const fit=()=>parent.postMessage({type:"iframe:height",height:Math.ceil(root.getBoundingClientRect().height)},"*");
addEventListener("message",e=>{const d=e.data;if(e.source!==parent||!d||d.type!=="wss-pong")return;
linked=true;root.classList.add("themed");root.classList.toggle("dark",!!d.dark);});
parent.postMessage({type:"wss-ping"},"*");
document.addEventListener("click",e=>{const a=e.target.closest&&e.target.closest("a[data-hash]");
if(!a||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey)return;e.preventDefault();
if(linked)parent.postMessage({type:"wss-open",hash:a.dataset.hash},"*");
else{document.getElementById("note").hidden=false;fit();}});
addEventListener("load",fit);fit();if(window.ResizeObserver)new ResizeObserver(fit).observe(document.body);})();
"""

_PLUG = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
         'stroke-linejoin="round" aria-hidden="true"><path d="M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0V7zM12 17v5"/></svg>')


def _card(hints: list, base: str) -> str:
    """Eigenständige HTML-Seite für die Karte. Alle Texte escaped, Ziele nur als data-hash."""
    rows = []
    for h in hints:
        target = html.escape(_hash(h), quote=True)
        href = html.escape(base + _hash(h), quote=True)
        desc = h.get("blocked_reason") if h["state"] == "blocked" else h.get("description")
        if h["state"] == "requestable":
            side = f'<a class="btn" href="{href}" data-hash="{target}" target="_blank" rel="noopener">Zugriff beantragen</a>'
        elif h["state"] == "pending":
            side = (f'<span class="tag">Antrag läuft</span>'
                    f'<a class="btn sec" href="{href}" data-hash="{target}" target="_blank" rel="noopener">Meine Anträge</a>')
        else:
            side = '<span class="tag">Nicht beantragbar</span>'
        rows.append(f'<div class="row"><div><div class="name">{html.escape(_one_line(h["name"], 80))}</div>'
                    f'<div class="desc">{html.escape(_one_line(desc, 160))}</div></div><div class="side">{side}</div></div>')
    title = "Nicht freigeschaltet" if len(hints) == 1 else f"{len(hints)} Konnektoren nicht freigeschaltet"
    return ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<style>{_CARD_CSS}</style></head><body><div class="card">'
            f'<div class="head">{_PLUG}<span>{html.escape(title)}</span></div>{"".join(rows)}'
            '<p id="note" hidden>Der Link öffnet sich von hier nur mit Strg- bzw. ⌘-Klick in einem neuen Tab. '
            'Oder im Self-Service unter „Konnektoren“.</p>'
            f'</div><script>{_CARD_JS}</script></body></html>')


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Reihenfolge unter den Filtern.")
        check_model: bool = Field(default=True, description="Konnektoren nennen, die im gewählten Modell hinterlegt sind, auf die die Person aber keinen Zugriff hat.")
        use_description: bool = Field(default=True, description="Auch über Wörter aus der Beschreibung erkennen (sonst nur Name, ID, Suchbegriffe, Katalog).")
        min_description_hits: int = Field(default=2, ge=1, le=5, description="Verschiedene Wörter aus der Beschreibung, die in der Nachricht vorkommen müssen.")
        max_hints: int = Field(default=3, ge=1, le=10, description="Höchstens so viele Konnektoren je Nachricht.")
        include_blocked: bool = Field(default=True, description="Auch Konnektoren nennen, für die keine Anträge möglich sind.")
        card: bool = Field(default=True, description="Karte mit Link zum Antrag an die Antwort hängen (bei Treffern in der Nachricht; am Modell nur bei der ersten Nachricht eines Chats). Für den Link im Self-Service das Valve chat_links (oder sidebar_enabled) einschalten.")
        notify: bool = Field(default=False, description="Zusätzlich ein Toast, nach denselben Regeln wie die Karte.")
        action_label: str = Field(default="", description="Nur mit der Action „Konnektor freischalten“: Name des Buttons, auf den der Hinweis verweist. Leer = kein Verweis auf einen Button.")
        portal_base_url: str = Field(default="", description="Adresse von Open WebUI für Links ins Portal, z. B. https://ki.example.org. Leer = relativer Link.")
        timeout_seconds: float = Field(default=2.0, ge=0.2, le=10, description="Höchstens so lange auf die Erkennung warten, danach ohne Hinweis weiter.")

    def __init__(self):
        self.valves = self.Valves()

    async def inlet(self, body: dict, __user__: Optional[dict] = None, __request__=None, __model__: Optional[dict] = None,
                    __metadata__: Optional[dict] = None, __event_emitter__=None) -> dict:
        try:
            await self._inlet(body, __user__ or {}, __request__, __model__, __metadata__ or {}, __event_emitter__)
        except Exception as e:  # nie den Chat blockieren
            log.warning("Konnektor-Hinweis übersprungen: %s", e)
        return body

    async def _inlet(self, body, user, request, model, metadata, emit) -> None:
        if metadata.get("task") or not user.get("id"):
            return  # Titel, Tags, Folgefragen usw. brauchen keinen Hinweis
        bridge = _bridge(request)
        if bridge is None:
            return
        messages = body.get("messages") or []
        users = [m for m in messages if m.get("role") == "user"]
        if not users:
            return
        v = self.valves
        found = await asyncio.wait_for(
            bridge.connector_hints(user["id"], _text_of(users[-1]), model if v.check_model else None,
                                   use_description=v.use_description, min_description_hits=v.min_description_hits,
                                   check_model=v.check_model, limit=v.max_hints),
            timeout=v.timeout_seconds)
        hints = [h for h in found.get("hints") or [] if v.include_blocked or h["state"] != "blocked"]
        if not found.get("enabled") or not hints:
            return
        portal = (v.portal_base_url or "").rstrip("/") + found.get("portal", "/self-service#connectors")
        # Karte und Toast: Treffer in dieser Nachricht immer, am Modell hinterlegte nur zu Beginn des Chats
        shown = [h for h in hints if h["reason"] != "model" or len(users) == 1]
        card = bool(v.card and emit is not None and shown)
        _append_system(messages, self._prompt(hints, portal, model, card))
        body["messages"] = messages
        if card:
            await emit({"type": "embeds", "data": {"embeds": [_card(shown, portal.split("#", 1)[0])]}})
        if v.notify and emit is not None and shown:
            await emit({"type": "notification", "data": {"type": "info", "content": self._toast(shown)}})

    def _prompt(self, hints: list, portal: str, model: Optional[dict], card: bool) -> str:
        lines = ["<self_service_hint>",
                 "Hinweis der Plattform, nicht von der Person geschrieben. Diese Konnektoren gibt es hier, "
                 "die Person hat aber keinen Zugriff. Du kannst sie in diesem Chat nicht aufrufen:"]
        for h in hints:
            item = f"- {_one_line(h['name'], 80)}"
            if h.get("description"):
                item += f": {_one_line(h['description'], 200)}"
            item += f" ({STATE_TEXT.get(h['state'], h['state'])}"
            if h["state"] == "blocked" and h.get("blocked_reason"):
                item += f": {_one_line(h['blocked_reason'], 160)}"
            item += ")"
            if h["reason"] == "model":
                item += (f". Das gewählte Modell „{_one_line(h.get('matched') or (model or {}).get('name', ''), 80)}“ "
                         "ist dafür eingerichtet, ohne Zugriff fehlt der Konnektor im Chat")
            if h.get("notes"):
                item += f". Hinweis des Admin-Teams: {_one_line(h['notes'], 200)}"
            if h.get("personal_login"):
                item += ". Nach der Freigabe meldet sich die Person beim ersten Aufruf selbst beim Dienst an"
            lines.append(item + ".")
        ways = []
        if card:
            ways.append("über die Karte, die zu deiner Antwort angezeigt wird")
        if self.valves.action_label:
            ways.append(f"über den Button „{_one_line(self.valves.action_label, 40)}“ unter deiner Antwort")
        ways.append(f"im Self-Service: [Self-Service]({portal})")
        lines += [
            "So gehst du damit vor:",
            "- Braucht die Anfrage einen dieser Konnektoren, sag das zu Beginn in einem Satz. Erfinde keine Daten "
            "daraus und tu nicht so, als hättest du ihn genutzt.",
            "- Noch nicht beantragt: Die Person kann den Zugriff " + " oder ".join(ways) + " beantragen.",
            "- Antrag wird geprüft: Sag, dass die Freigabe noch aussteht.",
            "- Anträge nicht möglich: Nenne den Grund und verweise an das Admin-Team.",
            "- Hilf danach mit dem, was ohne den Konnektor geht.",
            "- Braucht die Anfrage keinen dieser Konnektoren, erwähne sie nicht.",
            "</self_service_hint>",
        ]
        return "\n".join(lines)

    def _toast(self, hints: list) -> str:
        h = hints[0]
        name = _one_line(h["name"], 60)
        if h["state"] == "pending":
            text = f"Ihr Antrag auf „{name}“ wird noch geprüft."
        elif h["state"] == "blocked":
            text = f"„{name}“ ist für Sie nicht freigeschaltet. Anträge sind dafür nicht möglich."
        else:
            text = f"„{name}“ ist für Sie nicht freigeschaltet. Beantragen im Self-Service unter Konnektoren."
        more = len(hints) - 1
        return text + (f" (+{more} weitere)" if more > 0 else "")
