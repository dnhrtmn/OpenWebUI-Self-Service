"""Konnektor-Hinweis im Chat (ab 2.0.0-phase1.2): Schnittstelle für den Filter „Konnektor-Hinweis“
und die Action „Konnektor freischalten“.

Beide liegen als eigene Functions unter functions/ und laufen im selben Prozess wie diese
Event-Function. _init legt auf jeder Replica ein Objekt unter app.state.wss_chat ab, Filter und
Action erreichen es über __request__.app.state. Kein HTTP, kein Token, keine zweite Datenhaltung:
Erkennung, Rechte und Anträge bleiben hier, die beiden Functions sind dünn.

Erkannt wird ein Konnektor, auf den die Person keinen Zugriff hat,
- am Modell: Es hat den Konnektor in meta.toolIds hinterlegt. Open WebUI überspringt ihn im Chat
  dann ohne Hinweis.
- an der Nachricht: Name, ID, Suchbegriffe der Admins (Katalogangabe keywords), Titel und
  Schlagworte eines für die Person sichtbaren Katalogeintrags als ganze Wörter, optional
  Wörter aus der Beschreibung (mindestens min_description_hits verschiedene).

Nie genannt werden deaktivierte Konnektoren, verborgene (die sieht nur, wer Zugriff hat) und solche
mit chat_hint = false. Die Schnittstelle gibt keine Zugangsdaten, URLs oder Gruppen der Verbindung
heraus, nur Name, Beschreibung, Hinweise für Nutzende und den eigenen Stand."""

import re
import time
import unicodedata
from typing import Optional

from fastapi import HTTPException

from open_webui.models.users import Users

from .core import AUTH_LABEL, LIMIT_STATES, VERIFIED_ROLES, VERSION, _STATE, log
from .db import T, _list
from .settings import _kind_enabled, _settings
from .access import _member_ids, _user_audiences
from .security import _rate_limit
from .connectors import (
    _conn_access, _conn_config, _conn_key, _conn_metas, _conn_name, _connections, _persistent_connections,
)
from .catalog import _cat_list, _visible
from .submit import _submit_connector


CHAT_API = 1  # Version der Schnittstelle; Filter und Action prüfen api >= ihrer Mindestversion
CHAT_STATE_ATTR = "wss_chat"  # app.state.wss_chat
CHAT_INDEX_TTL = 60  # Sekunden; Verbindungen, Katalogangaben und Katalog je Replica
CHAT_MIN_PHRASE = 3  # kürzere Namen und IDs erkennt der Hinweis nicht als Wort
CHAT_MIN_WORD = 5  # Wörter aus Beschreibungen
CHAT_STEM = 6  # Wörter ab dieser Länge vergleicht der Hinweis über ihren Anfang (Kundendaten ~ Kundendatenbank)
_CHAT_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_CHAT_NONWORD = re.compile(r"[^0-9a-z]+")
_CHAT_SPLIT = re.compile(r"[,;\n]+")
# Häufige Wörter, die allein nichts über einen Konnektor sagen (gefaltet: ä -> ae usw.)
_CHAT_STOP = frozenset("""
aber alle allen alles also andere anderen auch auf aus bei beim bitte brauche brauchen dafuer damit dann
darauf darueber dass dein deine deinen dem den der des dich die dies diese diesem diesen dieser dieses dir
doch dort durch einem einen einer eines etwas euch fuer geben gerade gestern gibt habe haben hast hat heute
hier ihnen ihr ihre ihren ihrer immer infos informationen jetzt kann kannst keine keinen koennen koenntest
konnektor konnektoren mach mache machen mehr mein meine meinen meiner meines mich mir mit morgen muss nach
neue neuen nicht noch nutzen oder ohne schon sehr sein seine sich sind soll sollte suche suchen ueber und
uns unser unsere unseren unter viel vom von vor wann warum was weil welche welcher welches wenn wer werden
wie wieder wird wir wo wurde zeig zeige zeigen zum zur zwischen
abrufen daten datei dateien finden erstelle erstellen lesen liest schreibe schreiben verwenden zugriff
server tool tools dienst system
about after also and any are can could does for from have how into just make more need please show that
the their them there these this those use what when where which will with would your
""".split())


# ---- Normalisieren ----

def _chat_norm(text: str) -> str:
    """Kleinbuchstaben, Umlaute gefaltet, Akzente entfernt, nur a-z und 0-9, mit Leerzeichen
    am Rand, damit " wort " ganze Wörter findet."""
    t = (text or "").lower().translate(_CHAT_FOLD)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return " " + _CHAT_NONWORD.sub(" ", t).strip() + " "


def _chat_split(value) -> list[str]:
    """Suchbegriffe der Admins: Liste oder Text mit Komma, Semikolon oder Zeilenumbruch."""
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value]
    return [x for x in _CHAT_SPLIT.split(value or "") if x.strip()]


def _chat_phrases(values) -> set[str]:
    out = set()
    for raw in values:
        p = _chat_norm(raw).strip()
        if len(p) < CHAT_MIN_PHRASE or p.isdigit() or (" " not in p and p in _CHAT_STOP):
            continue
        out.add(p)
    return out


def _chat_stems(text: str) -> set[str]:
    """Wortstämme für den Vergleich mit Beschreibungen: Wörter ab CHAT_MIN_WORD Zeichen, ohne
    Füllwörter, gekürzt auf CHAT_STEM Zeichen."""
    return {w[:CHAT_STEM] for w in _chat_norm(text).split() if len(w) >= CHAT_MIN_WORD and w not in _CHAT_STOP}


# ---- Index je Replica ----

async def _chat_index() -> list[dict]:
    """Verbindungen mit allem, was die Erkennung braucht. Keine Geheimnisse: von der Verbindung
    bleibt nur config.access_grants für has_connection_access."""
    c = _STATE["chat_index"]
    if c and time.monotonic() - c["at"] < CHAT_INDEX_TTL:
        return c["items"]
    metas = await _conn_metas()
    try:  # Katalog (ab 2.0): Titel, Schlagworte und Kurzbeschreibung von Konnektor-Einträgen
        entries = {e["object_id"]: e for e in await _cat_list() if e["item_type"] == "connector"}
    except Exception as e:
        log.warning("self-service: Katalog für den Chat-Hinweis nicht lesbar: %s", e)
        entries = {}
    items = []
    for idx, raw in enumerate(await _connections()):
        key, tool_id = _conn_key(raw, idx)
        config = _conn_config(raw)
        info = raw.get("info") or {}
        meta = metas.get(key, {})
        entry = entries.get(key)
        name = _conn_name(raw, idx)
        items.append({
            "key": key,
            "tool_id": tool_id,
            "name": name,
            "description": (info.get("description") or "")[:300],
            "conn": {"config": {"access_grants": config.get("access_grants") or []}},
            "enabled": bool(config.get("enable")),
            "hidden": bool(meta.get("hidden")),
            "chat": meta.get("chat_hint", True) is not False,
            "requestable": meta.get("requestable", True) is not False,
            "notes": (meta.get("notes") or "")[:300],
            "auth_type": raw.get("auth_type") or "bearer",
            "phrases": _chat_phrases([name, info.get("id") or ""] + _chat_split(meta.get("keywords"))),
            "stems": _chat_stems(info.get("description") or ""),
            "entry": entry,
            "cat_phrases": _chat_phrases([entry["title"]] + list(entry["tags"])) if entry else set(),
            "cat_stems": _chat_stems(entry.get("summary") or "") if entry else set(),
        })
    _STATE["chat_index"] = {"at": time.monotonic(), "items": items}
    return items


def _chat_reset() -> None:
    """Index verwerfen, z. B. nach geänderten Katalogangaben oder Verbindungen."""
    _STATE["chat_index"] = None


# ---- Erkennung ----

def _chat_match(item: dict, text: str, stems: set, catalog_ok: bool, use_description: bool,
                min_hits: int) -> Optional[tuple[str, str]]:
    """(Grund, Fundstelle) oder None. Längere Begriffe zuerst, damit „Git-Server“ vor „git“ greift."""
    phrases = sorted(item["phrases"] | (item["cat_phrases"] if catalog_ok else set()), key=len, reverse=True)
    for p in phrases:
        if f" {p} " in text:
            return ("name" if p in item["phrases"] else "catalog"), p
    if use_description:
        hits = stems & (item["stems"] | (item["cat_stems"] if catalog_ok else set()))
        if len(hits) >= max(1, min_hits):
            return "description", ", ".join(sorted(hits))
    return None


def _chat_model_tool_ids(model) -> tuple[set, str]:
    if not isinstance(model, dict):
        return set(), ""
    meta = (model.get("info") or {}).get("meta") or {}
    tool_ids = meta.get("toolIds") if isinstance(meta, dict) else None
    return set(tool_ids or []), str(model.get("name") or model.get("id") or "")


async def _chat_user(user_id: str):
    user = await Users.get_user_by_id(user_id) if user_id else None
    return user if user is not None and getattr(user, "role", None) in VERIFIED_ROLES else None


async def _chat_settings() -> tuple[Optional[dict], Optional[str]]:
    v, active = await _settings()
    if not active or not v.get("portal_enabled", True):
        return None, "Der Self-Service ist nicht aktiv."
    if not _kind_enabled("connector", v):
        return None, "Konnektor-Anträge sind deaktiviert."
    return v, None


async def _chat_hints(user_id: str, text: str = "", model: Optional[dict] = None, *, use_description: bool = True,
                      min_description_hits: int = 2, check_model: bool = True, limit: int = 3) -> dict:
    """Konnektoren zur Nachricht bzw. zum Modell, auf die die Person keinen Zugriff hat."""
    v, off = await _chat_settings()
    if v is None:
        return {"enabled": False, "reason": off, "hints": []}
    portal = f"{_STATE['prefix'] or '/self-service'}#connectors"
    norm, stems = _chat_norm(text), _chat_stems(text)
    model_tools, model_name = _chat_model_tool_ids(model) if check_model else (set(), "")
    index = [i for i in await _chat_index() if i["enabled"] and i["chat"]]
    # Erster Durchlauf ohne Person: Die meisten Nachrichten treffen nichts und kosten keine Abfrage.
    rough = [i for i in index if i["tool_id"] in model_tools
             or _chat_match(i, norm, stems, True, use_description, min_description_hits)]
    if not rough:
        return {"enabled": True, "portal": portal, "hints": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "hints": []}
    member = await _member_ids(user)
    pending = {r["target_id"] for r in await _list(T.c.user_id == user.id, T.c.kind == "connector",
                                                    T.c.status.in_(LIMIT_STATES), limit=50)}
    persistent = _persistent_connections()
    hints = []
    for i in rough:
        if await _conn_access(user, i["conn"], member) or i["hidden"]:
            continue  # nutzbar, oder verborgen: Verborgene sieht nur, wer Zugriff hat
        catalog_ok = bool(i["entry"]) and _visible(i["entry"], member)
        if i["tool_id"] in model_tools:
            reason, matched = "model", model_name
        else:
            found = _chat_match(i, norm, stems, catalog_ok, use_description, min_description_hits)
            if found is None:  # traf nur über einen Katalogeintrag, den die Person nicht sieht
                continue
            reason, matched = found
        blocked = None
        if not i["requestable"]:
            blocked = "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
        elif not persistent:
            blocked = "Konnektoren werden nicht in der Datenbank gespeichert."
        hints.append({
            "key": i["key"],
            "name": (i["entry"]["title"] if catalog_ok else i["name"]),
            "description": ((i["entry"].get("summary") or i["description"]) if catalog_ok else i["description"]),
            "notes": i["notes"],
            "reason": reason,
            "matched": matched,
            "state": "pending" if i["key"] in pending else ("blocked" if blocked else "requestable"),
            "blocked_reason": blocked,
            "auth_label": AUTH_LABEL.get(i["auth_type"], i["auth_type"]),
            "personal_login": i["auth_type"] in ("oauth_2.1", "oauth_2.1_static", "oauth_2.1_cimd"),
        })
    order = {"model": 0, "name": 1, "catalog": 2, "description": 3}
    hints.sort(key=lambda h: order[h["reason"]])
    return {"enabled": True, "portal": portal, "hints": hints[:max(1, limit)]}


async def _chat_form(user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
    """Auswahl für den Button: erkannte Konnektoren, sonst alle beantragbaren ohne Zugriff."""
    found = await _chat_hints(user_id, text, model, **{**opts, "limit": 10})
    if not found["enabled"]:
        return {**found, "options": [], "groups": [], "pending": [], "blocked": [], "detected": False}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "hints": [], "options": [],
                "groups": [], "pending": [], "blocked": [], "detected": False}
    hints = found["hints"]
    options = [{"key": h["key"], "name": h["name"], "description": h["description"]}
               for h in hints if h["state"] == "requestable"]
    detected = bool(options)
    if not options and _persistent_connections():
        member = await _member_ids(user)
        pending = {r["target_id"] for r in await _list(T.c.user_id == user.id, T.c.kind == "connector",
                                                        T.c.status.in_(LIMIT_STATES), limit=50)}
        for i in await _chat_index():
            if (i["enabled"] and not i["hidden"] and i["requestable"] and i["key"] not in pending
                    and not await _conn_access(user, i["conn"], member)):
                options.append({"key": i["key"], "name": i["name"], "description": i["description"]})
        options.sort(key=lambda o: o["name"].lower())
    groups = [{"id": a["id"], "name": a["name"]} for a in await _user_audiences(user) if a["type"] == "group"]
    return {"enabled": True, "portal": found["portal"], "detected": detected, "options": options, "groups": groups,
            "pending": [h["name"] for h in hints if h["state"] == "pending"],
            "blocked": [{"name": h["name"], "reason": h["blocked_reason"]} for h in hints if h["state"] == "blocked"]}


async def _chat_request(user_id: str, key: str, *, scope: str = "me", justification: str = "", request=None) -> dict:
    """Antrag aus dem Chat, gleiche Regeln wie im Reiter Konnektoren (Art connector, source chat)."""
    v, off = await _chat_settings()
    if v is None:
        return {"ok": False, "error": off}
    user = await _chat_user(user_id)
    if user is None:
        return {"ok": False, "error": "Person unbekannt oder gesperrt."}
    if scope == "me":
        audience = []
    elif (scope or "").startswith("group:") and scope[6:]:
        audience = [{"type": "group", "id": scope[6:]}]
    else:
        return {"ok": False, "error": "Ungültige Auswahl."}
    if not (justification or "").strip():
        return {"ok": False, "error": "Begründung fehlt."}
    try:
        if request is not None:
            await _rate_limit(request, user, "write", v)
        rec = await _submit_connector(user, key, audience, description="", justification=justification,
                                      source="chat", v=v)
    except HTTPException as e:
        return {"ok": False, "status": e.status_code, "error": str(e.detail)}
    return {"ok": True, "id": rec["id"], "name": rec["name"], "personal": not audience,
            "portal": f"{_STATE['prefix'] or '/self-service'}#mine"}


class _ChatBridge:
    """Liegt unter app.state.wss_chat. Filter und Action prüfen api, alles Weitere hier."""
    api = CHAT_API
    version = VERSION

    async def connector_hints(self, user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
        return await _chat_hints(user_id, text, model, **opts)

    async def connector_form(self, user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
        return await _chat_form(user_id, text, model, **opts)

    async def request_connector(self, user_id: str, key: str, *, scope: str = "me", justification: str = "",
                                request=None) -> dict:
        return await _chat_request(user_id, key, scope=scope, justification=justification, request=request)


def _chat_register(app) -> None:
    """Auf jeder Replica beim Start und nach Code-Updates; ersetzt ein älteres Objekt."""
    try:
        setattr(app.state, CHAT_STATE_ATTR, _ChatBridge())
        _STATE["chat"] = True
    except Exception as e:
        _STATE["chat"] = False
        log.warning("self-service: Chat-Schnittstelle nicht registriert: %s", e)
