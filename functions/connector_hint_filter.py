"""
title: Konnektor-Hinweis (Self-Service)
author: dnhrtmn
version: 1.0.0
required_open_webui_version: 0.13.0
description: Erkennt im Chat Konnektoren, die es gibt, die für die Person aber nicht freigeschaltet sind, und sagt dem Modell, wie es damit umgehen soll. Braucht die Event-Function „Workspace Self-Service“ ab 2.0.0-phase1.2.
"""

# ---------------------------------------------------------------------------
# Teil des Repositorys OpenWebUI-Self-Service (docs/chat-hinweis.md). Diese Datei wird nicht gebaut.
#
# Ablauf im Inlet:
#   1. Schnittstelle der Event-Function holen: __request__.app.state.wss_chat (api >= 1).
#   2. Letzte Nachricht der Person und das Modell übergeben. Die Event-Function erkennt
#      Konnektoren (Name, ID, Suchbegriffe, Katalog, Beschreibung; am Modell hinterlegte) und
#      liefert nur die, auf die die Person keinen Zugriff hat, ohne verborgene und deaktivierte.
#   3. Treffer als Hinweis an die Systemnachricht anhängen, optional ein Toast.
#
# Fehler, eine fehlende oder alte Schnittstelle und Zeitüberschreitung lassen die Anfrage
# unverändert durch. Der Filter blockiert nie einen Chat.
# ---------------------------------------------------------------------------

import asyncio
import logging
from typing import Optional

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


class Filter:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Reihenfolge unter den Filtern.")
        check_model: bool = Field(default=True, description="Konnektoren nennen, die im gewählten Modell hinterlegt sind, auf die die Person aber keinen Zugriff hat.")
        use_description: bool = Field(default=True, description="Auch über Wörter aus der Beschreibung erkennen (sonst nur Name, ID, Suchbegriffe, Katalog).")
        min_description_hits: int = Field(default=2, ge=1, le=5, description="Verschiedene Wörter aus der Beschreibung, die in der Nachricht vorkommen müssen.")
        max_hints: int = Field(default=3, ge=1, le=10, description="Höchstens so viele Konnektoren je Nachricht.")
        include_blocked: bool = Field(default=True, description="Auch Konnektoren nennen, für die keine Anträge möglich sind.")
        notify: bool = Field(default=True, description="Toast bei einem Treffer in der Nachricht (am Modell nur bei der ersten Nachricht eines Chats).")
        action_label: str = Field(default="Konnektor freischalten", description="Name des Buttons (Action), auf den der Hinweis verweist. Leer = nur das Portal nennen.")
        portal_base_url: str = Field(default="", description="Adresse von Open WebUI für den Link ins Portal, z. B. https://ki.example.org. Leer = relativer Link.")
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
        _append_system(messages, self._prompt(hints, portal, model))
        body["messages"] = messages
        if v.notify and emit is not None:
            first_turn = len(users) == 1
            shown = [h for h in hints if h["reason"] != "model" or first_turn]
            if shown:
                await emit({"type": "notification", "data": {"type": "info", "content": self._toast(shown)}})

    def _prompt(self, hints: list, portal: str, model: Optional[dict]) -> str:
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
        where = (f"über den Button „{_one_line(self.valves.action_label, 40)}“ unter deiner Antwort oder "
                 if self.valves.action_label else "")
        lines += [
            "So gehst du damit vor:",
            "- Braucht die Anfrage einen dieser Konnektoren, sag das zu Beginn in einem Satz. Erfinde keine Daten "
            "daraus und tu nicht so, als hättest du ihn genutzt.",
            f"- Noch nicht beantragt: Die Person kann den Zugriff {where}im Self-Service beantragen: [Self-Service]({portal}).",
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
        elif self.valves.action_label:
            text = f"„{name}“ ist für Sie nicht freigeschaltet. Beantragen über „{_one_line(self.valves.action_label, 40)}“ unter der Antwort."
        else:
            text = f"„{name}“ ist für Sie nicht freigeschaltet. Beantragen im Self-Service unter Konnektoren."
        more = len(hints) - 1
        return text + (f" (+{more} weitere)" if more > 0 else "")
