"""Self-Service im Chat (ab 2.0.0-phase1.2, erweitert in 2.1.0): Schnittstelle für den Filter
„Konnektor-Hinweis“, das Tool „Plugin Discovery“ und die optionale Action „Konnektor freischalten“.

Alle drei liegen als eigene Dateien außerhalb des Bundles (functions/, workspace_tools/) und laufen
im selben Prozess wie diese Event-Function. _init legt auf jeder Replica ein Objekt unter
app.state.wss_chat ab, die Plugins erreichen es über __request__.app.state. Kein HTTP, kein Token,
keine zweite Datenhaltung: Erkennung, Rechte, Anträge und die Karten (rich_ui.py) bleiben hier.

Erkannt wird
- ein Konnektor ohne Zugriff an der Nachricht: Name, ID, Suchbegriffe der Admins, Titel und
  Schlagworte eines sichtbaren Katalogeintrags als ganze Wörter, optional Wörter aus der
  Beschreibung. Begriffe, die viele Konnektoren teilen, zählen nicht (ab 2.1.1);
- ein Konnektor ohne Zugriff am Modell (meta.toolIds; Open WebUI überspringt ihn sonst ohne
  Hinweis). Ohne Bezug zur Nachricht steht er nur im Hinweis an das Modell, nie auf der Karte;
- ab 2.1.0 ein Katalogeintrag (Skill, Modell, Wissensdatenbank, Tool, Prompt-Vorlage), den die
  Person sehen, aber noch nicht nutzen kann: Titel als ganze Wörter. Themen (Schlagworte,
  Kategorien) sucht das Tool „Plugin Discovery“ auf Nachfrage des Modells.

Die Identität kommt immer aus __user__ von Open WebUI, nie vom Modell. Nie genannt werden
deaktivierte und verborgene Konnektoren, Einträge außerhalb der Sichtbarkeit oder zur Prüfung
markierte. Heraus gehen nur Name, Beschreibung, Hinweise für Nutzende und der eigene Stand, keine
Zugangsdaten, URLs oder Gruppen. Texte aus Katalogeinträgen pflegen Anbietergruppen; sie gehen in
Karten und Tool-Ergebnisse, aber nicht als Anweisung in den Systemprompt (Name und Beschreibung im
Hinweis stammen von den Admins)."""

import re
import time
import unicodedata
from collections import Counter
from typing import Optional

from fastapi import HTTPException

from open_webui.models.users import Users

from .core import AUTH_LABEL, ITEM_LABEL, PERSONAL_AUTH, VERIFIED_ROLES, VERSION, _STATE, log
from .db import T, _list
from .settings import _kind_enabled, _settings
from .access import _member_ids, _user_audiences
from .security import _rate_limit
from .connectors import (
    _conn_access, _conn_config, _conn_key, _conn_metas, _conn_name, _connections, _pending_connectors,
    _persistent_connections,
)
from .catalog import _cat_list, _states, _visible
from .submit import _submit_connector
from .rich_ui import (
    _ui_connectors_card, _ui_discovery_card, _ui_hint_card, _ui_target_connector, _ui_target_entry, _ui_requests_card,
)


# 1: Hinweis, Formular, Antrag; 2 (ab 2.1.0): Discovery, Konnektoren, Anträge, Karten; 3 (ab 2.1.1): Grund "model" heißt
# nur noch „am Modell hinterlegt, ohne Bezug zur Nachricht“. Filter, Tool und Action verlangen dieselbe Nummer (MIN_API).
CHAT_API = 3
CHAT_STATE_ATTR = "wss_chat"  # app.state.wss_chat
CHAT_INDEX_TTL = 60  # Sekunden; Verbindungen, Katalogangaben und Katalog je Replica
CHAT_MIN_PHRASE = 3  # kürzere Namen und IDs erkennt der Hinweis nicht als Wort
CHAT_MIN_WORD = 5  # Wörter aus Beschreibungen
CHAT_STEM = 6  # Wörter ab dieser Länge vergleicht der Hinweis über ihren Anfang (Kundendaten ~ Kundendatenbank)
CHAT_COMMON = 2  # Suchbegriffe und Beschreibungswörter an mehr Konnektoren unterscheiden nichts und zählen nicht
CHAT_MIN_SCORE = 25  # Discovery: Mindestpunkte für einen Treffer
CHAT_SCORE_SHARE = 0.5  # Discovery: Treffer unter diesem Anteil des besten fallen weg
# Discovery: Punkte je Fundstelle (ganze Wörter bzw. Wortanfänge)
CHAT_WEIGHT = {"alias": 100, "title": 80, "tag": 60, "category": 40, "title_word": 30, "tag_word": 20, "summary_word": 15}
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
server tool tools dienst system anwendung anwendungen plugin plugins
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


def _chat_has(text: str, phrases) -> Optional[str]:
    """Längste Phrase, die als ganze Wörter im (normalisierten) Text steht."""
    for p in sorted(phrases, key=len, reverse=True):
        if f" {p} " in text:
            return p
    return None


# ---- Index je Replica ----

async def _chat_load() -> dict:
    """Verbindungen und Katalog mit allem, was die Erkennung braucht. Keine Geheimnisse: von der
    Verbindung bleibt nur config.access_grants für has_connection_access."""
    c = _STATE["chat_index"]
    if c and time.monotonic() - c["at"] < CHAT_INDEX_TTL:
        return c
    metas = await _conn_metas()
    try:  # Katalog (ab 2.0)
        catalog = await _cat_list()
    except Exception as e:
        log.warning("self-service: Katalog für den Chat nicht lesbar: %s", e)
        catalog = []
    by_conn = {e["object_id"]: e for e in catalog if e["item_type"] == "connector"}
    items = []
    for idx, raw in enumerate(await _connections()):
        key, tool_id = _conn_key(raw, idx)
        config = _conn_config(raw)
        info = raw.get("info") or {}
        meta = metas.get(key, {})
        entry = by_conn.get(key)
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
            "own": _chat_phrases([name, info.get("id") or ""]),
            "keywords": _chat_phrases(_chat_split(meta.get("keywords"))),
            "stems": _chat_stems(info.get("description") or ""),
            "entry": entry,
            "cat_title": _chat_phrases([entry["title"]]) if entry else set(),
            "cat_tags": _chat_phrases(entry["tags"]) if entry else set(),
            "cat_stems": _chat_stems(entry.get("summary") or "") if entry else set(),
        })
    _chat_distinct(items)
    aliases = {i["key"]: i["phrases"] for i in items}
    entries = []
    for e in catalog:
        if e["status"] != "published" or e.get("review_reason"):
            continue
        entries.append({
            "e": e,
            "title": _chat_phrases([e["title"]]),
            "tags": _chat_phrases(e["tags"]),
            "category": _chat_phrases([e["category"]]) if e.get("category") else set(),
            "aliases": aliases.get(e["object_id"], set()) if e["item_type"] == "connector" else set(),
            "title_stems": _chat_stems(e["title"]),
            "tag_stems": _chat_stems(" ".join(e["tags"])),
            "summary_stems": _chat_stems(e.get("summary") or ""),
        })
    c = {"at": time.monotonic(), "items": items, "entries": entries}
    _STATE["chat_index"] = c
    return c


def _chat_distinct(items: list[dict]) -> None:
    """Nur unterscheidende Begriffe behalten. „Projekte“ oder „Dokumente“ in fast jeder Beschreibung und
    ein Schlagwort wie „Intranet“ an allen Konnektoren träfen sonst jede Nachricht. Eigener Name, ID und
    Katalogtitel gelten immer, Schlagworte nur an einem einzigen Konnektor (Themen sucht die Discovery)."""
    def rare(fields: tuple, most: int) -> set:
        n = Counter(w for i in items if i["enabled"] for w in set().union(*(i[f] for f in fields)))
        return {w for w, k in n.items() if k <= most}
    keywords, tags = rare(("keywords",), CHAT_COMMON), rare(("cat_tags",), 1)
    stems = rare(("stems", "cat_stems"), CHAT_COMMON)
    for i in items:
        i["phrases"] = i["own"] | (i["keywords"] & keywords)
        i["cat_phrases"] = i["cat_title"] | (i["cat_tags"] & tags)
        i["stems"], i["cat_stems"] = i["stems"] & stems, i["cat_stems"] & stems


async def _chat_index() -> list[dict]:
    return (await _chat_load())["items"]


def _chat_reset() -> None:
    """Index verwerfen, z. B. nach geänderten Katalogangaben oder Verbindungen."""
    _STATE["chat_index"] = None


# ---- Erkennung ----

def _chat_match(item: dict, text: str, stems: set, catalog_ok: bool, use_description: bool,
                min_hits: int) -> Optional[tuple[str, str]]:
    """(Grund, Fundstelle) oder None. Längere Begriffe zuerst, damit „Git-Server“ vor „git“ greift."""
    found = _chat_has(text, item["phrases"] | (item["cat_phrases"] if catalog_ok else set()))
    if found:
        return ("name" if found in item["phrases"] else "catalog"), found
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


async def _chat_settings(kind: str = "connector") -> tuple[Optional[dict], Optional[str]]:
    v, active = await _settings()
    if not active or not v.get("portal_enabled", True):
        return None, "Der Self-Service ist nicht aktiv."
    if kind and not _kind_enabled(kind, v):
        return None, "Konnektor-Anträge sind deaktiviert." if kind == "connector" else "Der Katalog ist deaktiviert."
    return v, None


def _chat_portal() -> str:
    return _STATE["prefix"] or "/self-service"


def _chat_blocked(item: dict) -> Optional[str]:
    if not item["requestable"]:
        return "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
    if not _persistent_connections():
        return "Konnektoren werden nicht in der Datenbank gespeichert."
    return None


async def _chat_suggestions(user, member: set, norm: str, limit: int) -> list[dict]:
    """Katalogeinträge (ohne Konnektoren) zur Nachricht: Titel als ganze Wörter, sichtbar, noch nicht
    nutzbar. Schlagworte und Kategorien („Einkauf“) sind Themen, nicht Namen; sie bleiben dem Tool
    „Plugin Discovery“ überlassen, sonst zeigten Filter und Tool dieselben Einträge zweimal."""
    load = await _chat_load()
    found = []
    for x in load["entries"]:
        e = x["e"]
        if e["item_type"] == "connector" or not _visible(e, member):
            continue
        if _chat_has(norm, x["title"]):
            found.append(e)
    if not found:
        return []
    entries = sorted(found, key=lambda e: e["title"].lower())[: limit * 2]
    states = await _states(user, entries, member)
    out = []
    for e in entries:
        if states[e["id"]] == "added":
            continue
        out.append(_chat_entry_public(e, states[e["id"]]))
    return out[:limit]


def _chat_entry_public(e: dict, state: str) -> dict:
    return {"catalog_id": e["id"], "item_type": e["item_type"], "type_label": ITEM_LABEL.get(e["item_type"], e["item_type"]),
            "title": e["title"], "summary": e.get("summary") or "", "category": e.get("category") or "",
            "state": state, "target": _ui_target_entry(e["id"])}


async def _chat_hints(user_id: str, text: str = "", model: Optional[dict] = None, *, use_description: bool = True,
                      min_description_hits: int = 2, check_model: bool = True, limit: int = 3,
                      include_catalog: bool = False, max_suggestions: int = 3, render: bool = False) -> dict:
    """Konnektoren zur Nachricht bzw. zum Modell, auf die die Person keinen Zugriff hat; ab 2.1.0
    optional passende Katalogeinträge (include_catalog) und die fertige Karte (render)."""
    v, off = await _chat_settings("")
    catalog_on = bool(v) and include_catalog and _kind_enabled("access", v)
    if v is not None and not catalog_on:  # Vorschläge brauchen nur den Katalog, alles andere die Konnektor-Anträge
        v, off = await _chat_settings()
    if v is None:
        return {"enabled": False, "reason": off, "hints": [], "suggestions": []}
    portal = f"{_chat_portal()}#connectors"
    norm, stems = _chat_norm(text), _chat_stems(text)
    model_tools, model_name = _chat_model_tool_ids(model) if check_model else (set(), "")
    index = [i for i in await _chat_index() if i["enabled"] and i["chat"]] if _kind_enabled("connector", v) else []
    # Erster Durchlauf ohne Person: Die meisten Nachrichten treffen nichts und kosten keine Abfrage.
    rough = [i for i in index if i["tool_id"] in model_tools
             or _chat_match(i, norm, stems, True, use_description, min_description_hits)]
    rough_cat = catalog_on and any(_chat_has(norm, x["title"]) for x in (await _chat_load())["entries"]
                                   if x["e"]["item_type"] != "connector")
    if not rough and not rough_cat:
        return {"enabled": True, "portal": portal, "hints": [], "suggestions": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "hints": [], "suggestions": []}
    member = await _member_ids(user)
    pending = await _pending_connectors(user) if rough else set()
    hints = []
    for i in rough:
        if await _conn_access(user, i["conn"], member) or i["hidden"]:
            continue  # nutzbar, oder verborgen: Verborgene sieht nur, wer Zugriff hat
        catalog_ok = bool(i["entry"]) and _visible(i["entry"], member)
        # Bezug zur Nachricht geht vor: "model" heißt nur am Modell hinterlegt, ohne Bezug
        on_model = i["tool_id"] in model_tools
        found = _chat_match(i, norm, stems, catalog_ok, use_description, min_description_hits)
        if found is None and not on_model:  # traf nur über einen Katalogeintrag, den die Person nicht sieht
            continue
        reason, matched = found or ("model", model_name)
        blocked = _chat_blocked(i)
        hints.append({
            "key": i["key"],
            "name": i["name"],  # von den Admins (Verbindung), geht in den Systemprompt
            "description": i["description"],
            "display_name": i["entry"]["title"] if catalog_ok else i["name"],  # für die Karte
            "display_description": (i["entry"].get("summary") or i["description"]) if catalog_ok else i["description"],
            "notes": i["notes"],
            "reason": reason,
            "matched": matched,
            "model": model_name if on_model else "",
            "state": "pending" if i["key"] in pending else ("blocked" if blocked else "requestable"),
            "blocked_reason": blocked,
            "auth_label": AUTH_LABEL.get(i["auth_type"], i["auth_type"]),
            "personal_login": i["auth_type"] in PERSONAL_AUTH,
            "target": _ui_target_connector(i["key"]),
        })
    if any(h["reason"] in ("name", "catalog") for h in hints):  # beim Namen genannt: Wortähnlichkeit zählt nicht
        hints = [h for h in hints if h["reason"] != "description" or h["model"]]
        for h in hints:
            if h["reason"] == "description":
                h["reason"], h["matched"] = "model", h["model"]
    order = {"name": 0, "catalog": 1, "description": 2, "model": 3}
    hints.sort(key=lambda h: order[h["reason"]])
    hints = hints[:max(1, limit)]
    suggestions = await _chat_suggestions(user, member, norm, max(1, max_suggestions)) if rough_cat else []
    out = {"enabled": True, "portal": portal, "hints": hints, "suggestions": suggestions}
    if render and (suggestions or any(h["reason"] != "model" for h in hints)):
        out["html"] = _chat_hint_html(hints, suggestions)
    return out


def _chat_hint_html(hints: list[dict], suggestions: list[dict], only: Optional[list] = None) -> str:
    """Karte zum Hinweis, nur Konnektoren mit Bezug zur Nachricht; only = Teilmenge davon."""
    shown = [h for h in (hints if only is None else only) if h["reason"] != "model"]
    rows = [{**h, "name": h["display_name"], "description": h["display_description"]} for h in shown]
    return _ui_hint_card(rows, suggestions, _chat_portal())


async def _chat_form(user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
    """Auswahl für den Button: erkannte Konnektoren, sonst alle beantragbaren ohne Zugriff."""
    found = await _chat_hints(user_id, text, model, **{**opts, "limit": 10})
    if not found["enabled"]:
        return {**found, "options": [], "groups": [], "pending": [], "blocked": [], "detected": False}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "hints": [], "options": [],
                "groups": [], "pending": [], "blocked": [], "detected": False}
    hints = [h for h in found["hints"] if h["reason"] != "model"] or found["hints"]
    options = [{"key": h["key"], "name": h["name"], "description": h["description"]}
               for h in hints if h["state"] == "requestable"]
    detected = bool(options)
    if not options and _persistent_connections():
        member = await _member_ids(user)
        pending = await _pending_connectors(user)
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
            "portal": f"{_chat_portal()}#mine"}


# ---- Discovery (ab 2.1.0): nur lesend, Aktionen laufen im Portal ----

def _chat_score(x: dict, norm: str, stems: set) -> tuple[int, str]:
    """Punkte für einen Katalogeintrag (bzw. Konnektor) zur Suche des Modells, mit Fundstelle."""
    score, why = 0, []
    for key, phrases in (("alias", x["aliases"]), ("title", x["title"]), ("tag", x["tags"]), ("category", x["category"])):
        for p in phrases:
            if f" {p} " in norm:
                score += CHAT_WEIGHT[key]
                why.append(p)
    for key, have in (("title_word", x["title_stems"]), ("tag_word", x["tag_stems"]), ("summary_word", x["summary_stems"])):
        hits = len(have & stems)
        score += CHAT_WEIGHT[key] * min(hits, 2)
    return score, ", ".join(why)


async def _chat_discover(user_id: str, query: str = "", item_type: str = "", limit: int = 5,
                         render: bool = True) -> dict:
    """Katalog (und Konnektoren ohne Eintrag) für eine Suche des Modells, nur sichtbare Einträge,
    mit eigenem Stand. Leere Suche: die ersten Einträge nach Titel."""
    v, off = await _chat_settings("access")
    if v is None:
        return {"enabled": False, "reason": off, "results": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "results": []}
    query = " ".join(str(query or "").split())[:200]
    item_type = item_type if item_type in ITEM_LABEL else ""
    limit = min(max(1, int(limit or 5)), 10)
    member = await _member_ids(user)
    load = await _chat_load()
    norm, stems = _chat_norm(query), _chat_stems(query)
    scored = []
    for x in load["entries"]:
        e = x["e"]
        if (item_type and e["item_type"] != item_type) or not _visible(e, member):
            continue
        score, why = _chat_score(x, norm, stems) if query else (1, "")
        if score >= (CHAT_MIN_SCORE if query else 1):
            scored.append((score, e, why))
    # Konnektoren ohne Katalogeintrag (Reiter „Konnektoren“), gleiche Sichtbarkeitsregeln wie dort
    # (ein Konnektor, dessen Katalogeintrag die Person nicht sieht, erscheint wie im Reiter „Konnektoren“)
    listed = {x["e"]["object_id"] for x in load["entries"] if x["e"]["item_type"] == "connector" and _visible(x["e"], member)}
    conns = []
    if item_type in ("", "connector") and _kind_enabled("connector", v):
        for i in load["items"]:
            if i["key"] in listed or not i["enabled"]:
                continue
            x = {"aliases": i["phrases"], "title": set(), "tags": set(), "category": set(),
                 "title_stems": set(), "tag_stems": set(), "summary_stems": i["stems"]}
            score, why = _chat_score(x, norm, stems) if query else (1, "")
            if score >= (CHAT_MIN_SCORE if query else 1):
                access = await _conn_access(user, i["conn"], member)
                if access or not i["hidden"]:  # verborgene zählen auch nicht als bester Treffer
                    conns.append((score, i, why, access))
    if query:  # nur, was dem besten Treffer nahekommt: „Jira Tickets“ soll nicht jeden Konnektor mit „Tickets“ zeigen
        floor = CHAT_SCORE_SHARE * max([s[0] for s in scored + conns], default=0)
        scored, conns = [s for s in scored if s[0] >= floor], [s for s in conns if s[0] >= floor]
    scored.sort(key=lambda s: (-s[0], s[1]["title"].lower()))
    conns.sort(key=lambda s: (-s[0], s[1]["name"].lower()))
    entries = [s[1] for s in scored[:limit]]
    states = await _states(user, entries, member) if entries else {}
    by_key, results = {i["key"]: i for i in load["items"]}, []
    for s, e, why in scored[:limit]:
        r = {**_chat_entry_public(e, states[e["id"]]), "score": s, "matched": why}
        i = by_key.get(e["object_id"]) if e["item_type"] == "connector" else None
        if i is not None and r["state"] == "available" and _chat_blocked(i):  # Stand wie im Reiter Konnektoren
            r["state"] = "blocked"
        results.append(r)
    if conns and len(results) < limit:
        pending = await _pending_connectors(user)
        for s, i, why, access in conns[:limit - len(results)]:
            state = ("ready" if access else "pending" if i["key"] in pending
                     else "blocked" if _chat_blocked(i) else "requestable")
            results.append({"catalog_id": None, "item_type": "connector", "type_label": ITEM_LABEL["connector"],
                            "title": i["name"], "summary": i["description"], "category": "", "state": state,
                            "target": _ui_target_connector(i["key"]), "score": s, "matched": why})
        results.sort(key=lambda r: -r["score"])
    out = {"enabled": True, "query": query, "results": results, "portal": f"{_chat_portal()}#plugins"}
    if render:
        out["html"] = _ui_discovery_card(query, results, _chat_portal())
    return out


async def _chat_connectors(user_id: str, render: bool = True) -> dict:
    """Eigene Konnektorübersicht: nutzbar, Antrag läuft, beantragbar, nicht beantragbar."""
    v, off = await _chat_settings()
    if v is None:
        return {"enabled": False, "reason": off, "items": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "items": []}
    member = await _member_ids(user)
    pending = await _pending_connectors(user)
    items = []
    for i in await _chat_index():
        if not i["enabled"]:
            continue
        access = await _conn_access(user, i["conn"], member)
        if i["hidden"] and not access:
            continue
        state = ("ready" if access else "pending" if i["key"] in pending
                 else "blocked" if _chat_blocked(i) else "requestable")
        personal = i["auth_type"] in PERSONAL_AUTH
        items.append({"key": i["key"], "name": i["name"], "description": i["description"], "state": state,
                      "blocked_reason": _chat_blocked(i) if state == "blocked" else None,
                      "meta": "Persönliche Anmeldung beim ersten Aufruf" if personal else "",
                      "personal_login": personal, "target": _ui_target_connector(i["key"])})
    rank = {"ready": 0, "pending": 1, "requestable": 2, "blocked": 3}
    items.sort(key=lambda i: (rank[i["state"]], i["name"].lower()))
    out = {"enabled": True, "items": items, "portal": f"{_chat_portal()}#connectors"}
    if render:
        out["html"] = _ui_connectors_card(items, _chat_portal())
    return out


async def _chat_requests(user_id: str, limit: int = 8, render: bool = True) -> dict:
    """Eigene Anträge, neueste zuerst, ohne Inhalte (Code, Dateien) und ohne fremde Namen."""
    v, off = await _chat_settings("")
    if v is None:
        return {"enabled": False, "reason": off, "items": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "items": []}
    limit = min(max(1, int(limit or 8)), 20)
    items = []
    for r in await _list(T.c.user_id == user.id, limit=limit):
        when = r.get("decided_at") or r.get("created_at")
        items.append({"id": r["id"], "kind": r.get("kind") or "knowledge", "target_type": r.get("target_type") or "",
                      "name": r["name"], "status": r["status"],
                      "date": time.strftime("%d.%m.%Y", time.localtime(when)) if when else "",
                      "note": (r.get("decision_comment") or "")[:200]})
    out = {"enabled": True, "items": items, "portal": f"{_chat_portal()}#mine"}
    if render:
        out["html"] = _ui_requests_card(items, _chat_portal())
    return out


class _ChatBridge:
    """Liegt unter app.state.wss_chat. Plugins prüfen api, alles Weitere hier."""
    api = CHAT_API
    version = VERSION

    async def connector_hints(self, user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
        return await _chat_hints(user_id, text, model, **opts)

    async def connector_form(self, user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
        return await _chat_form(user_id, text, model, **opts)

    async def request_connector(self, user_id: str, key: str, *, scope: str = "me", justification: str = "",
                                request=None) -> dict:
        return await _chat_request(user_id, key, scope=scope, justification=justification, request=request)

    def hint_card(self, hints: list[dict], suggestions: list[dict], only: Optional[list] = None) -> str:
        return _chat_hint_html(hints, suggestions, only)

    async def discover(self, user_id: str, query: str = "", item_type: str = "", limit: int = 5,
                       render: bool = True) -> dict:
        return await _chat_discover(user_id, query, item_type, limit, render)

    async def my_connectors(self, user_id: str, render: bool = True) -> dict:
        return await _chat_connectors(user_id, render)

    async def my_requests(self, user_id: str, limit: int = 8, render: bool = True) -> dict:
        return await _chat_requests(user_id, limit, render)


def _chat_register(app) -> None:
    """Auf jeder Replica beim Start und nach Code-Updates; ersetzt ein älteres Objekt."""
    try:
        setattr(app.state, CHAT_STATE_ATTR, _ChatBridge())
        _STATE["chat"] = True
    except Exception as e:
        _STATE["chat"] = False
        log.warning("self-service: Chat-Schnittstelle nicht registriert: %s", e)
