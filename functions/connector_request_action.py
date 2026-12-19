"""
title: Konnektor freischalten
author: dnhrtmn
version: 1.0.0
required_open_webui_version: 0.13.0
icon_url: data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCIgZmlsbD0ibm9uZSIgc3Ryb2tlPSIjNzE3MTdhIiBzdHJva2Utd2lkdGg9IjEuOCIgc3Ryb2tlLWxpbmVjYXA9InJvdW5kIiBzdHJva2UtbGluZWpvaW49InJvdW5kIj48cGF0aCBkPSJNOSAydjVNMTUgMnY1TTYgN2gxMnY0YTYgNiAwIDAgMS0xMiAwVjd6TTEyIDE3djUiLz48L3N2Zz4=
description: Button unter der Antwort: beantragt über den Self-Service Zugriff auf einen Konnektor, für sich oder eine eigene Gruppe, mit Begründung. Schlägt die Konnektoren vor, nach denen gefragt wurde. Braucht die Event-Function „Workspace Self-Service“ ab 2.0.0-phase1.2.
"""

# ---------------------------------------------------------------------------
# Teil des Repositorys OpenWebUI-Self-Service (docs/chat-hinweis.md). Diese Datei wird nicht gebaut.
#
# Open WebUI zeigt Actions unter jeder Antwort des Modells, nicht nur unter passenden. Deshalb
# sucht der Button beim Klick selbst: Er gibt die letzte Nachricht der Person, die Antwort und das
# Modell an die Event-Function (app.state.wss_chat), die dieselbe Erkennung nutzt wie der Filter.
# Ohne Treffer bietet er alle Konnektoren an, die die Person beantragen kann.
#
# Der Antrag läuft wie im Reiter „Konnektoren“ (Art connector, Quelle chat): gleiche Limits,
# Prüfenden, Inbox-Nachrichten und Audit-Zeilen. Freigeben kann die Action nichts.
#
# Formular: form = ein Dialog mit Auswahl und Begründung (Ereignis request:elicitation, in Open
# WebUI 0.13 und 0.14 für MCP-Server eingebaut). simple = zwei einfache Dialoge (input), nur
# für sich selbst; als Rückfall, falls sich das Formular in einer neuen Version ändert.
# ---------------------------------------------------------------------------

import logging
from typing import Literal, Optional

from pydantic import BaseModel, Field

log = logging.getLogger("connector_request_action")

BRIDGE_ATTR = "wss_chat"
MIN_API = 1


def _bridge(request):
    bridge = getattr(getattr(getattr(request, "app", None), "state", None), BRIDGE_ATTR, None)
    return bridge if getattr(bridge, "api", 0) >= MIN_API else None


def _text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def _context(messages: list, response_id: Optional[str]) -> str:
    """Text, in dem der Button nach Konnektoren sucht: die letzte Nachricht der Person vor der
    Antwort, an der geklickt wurde, und die Antwort selbst. Mit dem Filter nennt das Modell den
    fehlenden Konnektor in seiner Antwort; das trägt auch dann, wenn die Person zuletzt nur
    „Wie beantrage ich das?“ geschrieben hat."""
    idx = next((i for i, m in enumerate(messages) if m.get("id") == response_id), None) if response_id else None
    upto = messages[:idx] if idx is not None else messages
    answer = _text_of(messages[idx]) if idx is not None else ""
    question = next((_text_of(m) for m in reversed(upto) if m.get("role") == "user"), "")
    return f"{question}\n{answer}".strip()


class Action:
    class Valves(BaseModel):
        priority: int = Field(default=0, description="Reihenfolge der Buttons.")
        form: Literal["form", "simple"] = Field(default="form", description="form = ein Formular mit Auswahl und Begründung; simple = einfache Dialoge, nur für sich selbst.")
        allow_groups: bool = Field(default=True, description="Im Formular auch eigene Gruppen als Ziel anbieten.")
        check_model: bool = Field(default=True, description="Konnektoren des gewählten Modells vorschlagen, auf die die Person keinen Zugriff hat.")
        use_description: bool = Field(default=True, description="Erkennung auch über die Beschreibung (wie im Filter).")
        min_description_hits: int = Field(default=2, ge=1, le=5, description="Wie im Filter.")
        dialog_title: str = Field(default="Konnektor freischalten", description="Überschrift des Dialogs.")
        timeout_seconds: int = Field(default=240, ge=60, le=240, description="So lange bleibt das Formular offen.")

    def __init__(self):
        self.valves = self.Valves()

    async def action(self, body: dict, __user__: Optional[dict] = None, __request__=None, __model__: Optional[dict] = None,
                     __event_emitter__=None, __event_call__=None):
        user = __user__ or {}

        async def toast(kind: str, text: str) -> None:
            if __event_emitter__ is not None:
                await __event_emitter__({"type": "notification", "data": {"type": kind, "content": text}})

        bridge = _bridge(__request__)
        if bridge is None:
            await toast("error", "Der Self-Service ist nicht erreichbar. Bitte das Admin-Team informieren.")
            return None
        if __event_call__ is None or not user.get("id"):
            return None
        v = self.valves
        try:
            text = _context(body.get("messages") or [], body.get("id"))
            form = await bridge.connector_form(user["id"], text, __model__ if v.check_model else None,
                                               use_description=v.use_description,
                                               min_description_hits=v.min_description_hits, check_model=v.check_model)
        except Exception as e:
            log.warning("Konnektor-Auswahl nicht möglich: %s", e)
            await toast("error", "Die Konnektoren konnten nicht geladen werden.")
            return None
        if not form.get("enabled"):
            await toast("warning", form.get("reason") or "Konnektor-Anträge sind gerade nicht möglich.")
            return None
        if not form["options"]:
            if form["pending"]:
                await toast("info", f"Ihr Antrag auf „{form['pending'][0]}“ wird noch geprüft.")
            elif form["blocked"]:
                await toast("info", f"„{form['blocked'][0]['name']}“: {form['blocked'][0]['reason']}")
            else:
                await toast("info", "Es gibt keinen Konnektor, den Sie zusätzlich beantragen können.")
            return None

        answer = await (self._form(form, __event_call__) if v.form == "form" else self._simple(form, __event_call__))
        if answer is None:
            return None  # abgebrochen
        key, scope, justification = answer
        try:
            res = await bridge.request_connector(user["id"], key, scope=scope, justification=justification,
                                                 request=__request__)
        except Exception as e:
            log.warning("Konnektor-Antrag fehlgeschlagen: %s", e)
            res = {"ok": False, "error": "Der Antrag konnte nicht gespeichert werden."}
        if res.get("ok"):
            who = "für Sie" if res.get("personal") else "für die gewählte Gruppe"
            await toast("success", f"Antrag auf „{res['name']}“ {who} eingereicht. Die Entscheidung kommt in die Inbox.")
            if __event_emitter__ is not None:
                await __event_emitter__({"type": "status", "data": {
                    "description": f"Zugriff auf „{res['name']}“ beantragt", "done": True}})
        else:
            await toast("error", res.get("error") or "Der Antrag konnte nicht gestellt werden.")
        return None

    async def _form(self, form: dict, call) -> Optional[tuple]:
        options = form["options"]
        scopes = [{"const": "me", "title": "Für mich"}]
        if self.valves.allow_groups:
            scopes += [{"const": f"group:{g['id']}", "title": f"Für die Gruppe {g['name']}"} for g in form["groups"]]
        intro = ("Für diese Anfrage fehlt Ihnen der Zugriff auf einen Konnektor." if form["detected"]
                 else "Wählen Sie den Konnektor, den Sie nutzen möchten.")
        notes = []
        if form["pending"]:
            notes.append("Bereits beantragt: " + ", ".join(form["pending"]) + ".")
        if form["blocked"]:
            notes.append("Nicht beantragbar: " + ", ".join(b["name"] for b in form["blocked"]) + ".")
        message = " ".join([intro] + notes + ["Nach der Freigabe steht er Ihnen im Chat zur Verfügung."])
        schema = {
            "type": "object",
            "properties": {
                "connector": {"type": "string", "title": "Konnektor", "default": options[0]["key"],
                              "oneOf": [{"const": o["key"], "title": o["name"]} for o in options]},
                "scope": {"type": "string", "title": "Für wen", "default": "me", "oneOf": scopes},
                "justification": {"type": "string", "title": "Begründung",
                                  "description": "Wofür brauchen Sie den Konnektor? Die Prüfenden sehen diesen Text.",
                                  "minLength": 5, "maxLength": 2000},
            },
            "required": ["connector", "scope", "justification"],
        }
        res = await call({"type": "request:elicitation", "data": {
            "mode": "form", "message": message, "requestedSchema": schema,
            "server_name": self.valves.dialog_title, "timeout_ms": self.valves.timeout_seconds * 1000}})
        if not isinstance(res, dict) or res.get("action") != "accept":
            return None
        content = res.get("content") or {}
        key, scope = content.get("connector"), content.get("scope") or "me"
        justification = str(content.get("justification") or "").strip()
        if key not in {o["key"] for o in options} or scope not in {s["const"] for s in scopes} or not justification:
            return None
        return key, scope, justification

    async def _simple(self, form: dict, call) -> Optional[tuple]:
        options = form["options"]
        key = options[0]["key"]
        if len(options) > 1:
            res = await call({"type": "input", "data": {
                "title": self.valves.dialog_title, "message": "Welchen Konnektor möchten Sie nutzen?",
                "value": key, "input": {"type": "select",
                                        "options": [{"label": o["name"], "value": o["key"]} for o in options]}}})
            if not isinstance(res, str) or res not in {o["key"] for o in options}:
                return None
            key = res
        name = next(o["name"] for o in options if o["key"] == key)
        res = await call({"type": "input", "data": {
            "title": f"{self.valves.dialog_title}: {name}",
            "message": "Wofür brauchen Sie den Konnektor? Die Prüfenden sehen diesen Text.",
            "placeholder": "Begründung"}})
        if not isinstance(res, str) or not res.strip():
            return None
        return key, "me", res.strip()
