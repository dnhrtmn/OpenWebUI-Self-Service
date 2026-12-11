"""
title: Workspace Self-Service – Anträge & Freigaben
author: dnhrtmn
version: 0.6.0
required_open_webui_version: 0.13.0
description: Self-Service-Portal mit Freigabeschritt für Wissensdatenbanken, das Teilen eigener Modelle, die Einreichung von Tools und Skills mit Prüfung durch Admins sowie einen Konnektor-Katalog mit Zugriffsanträgen. Event-Function nach dem Prune-Muster (Classic298), nur Open WebUI, keine externen Dienste.
"""

# ---------------------------------------------------------------------------
# Antragsarten
#   knowledge  Neue Wissensdatenbank. Anlage nach Freigabe, Owner = Antragsteller:in.
#              Guard auf POST /api/v1/knowledge/create.
#   share      Eigenes Modell mit Gruppen/Teams teilen (Objekttypen per Valve
#              share_types, Standard nur Modelle).
#              Voraussetzung: sharing.models für Nutzer:innen aus.
#   tool       Tool-Code einreichen. Nur Admins prüfen und geben frei; Owner wird
#              die freigebende Admin-Person, Antragsteller:in erhält Lesezugriff.
#   skill      Skill einreichen (eigener Skill oder SKILL.md). Wie Tools: nur Admins
#              prüfen, Owner wird die freigebende Admin-Person. Skills werden in
#              Chats automatisch angeboten und können Ausführungswerkzeuge anleiten.
#   connector  Zugriff auf einen bestehenden Konnektor (MCP- oder OpenAPI-Tool-Server)
#              beantragen, für sich oder eigene Gruppen. Freigabe ergänzt die
#              access_grants der Verbindung in tool_server.connections.
#
# Dazu ein Konnektor-Katalog: alle Verbindungen mit Status je Person, Modellen, in
# denen sie hinterlegt sind, und Katalogangaben der Admins (eigene Tabelle).
#
# Aufbau
#   1. Persistenz (Tabelle kb_selfservice_request, Name aus Kompatibilität)
#   2. Einstellungen, Rollen, Hilfsfunktionen
#   3. Statische Prüfung von Tools und Skills (ohne Ausführung)
#   4. Benachrichtigung über die Open-WebUI-Inbox
#   5. Fachlogik je Antragsart
#   6. Routen (Seite, JSON-API, Guard)
#   7. Event-Function
#
# Gegen den Quellcode von Open WebUI v0.13.0 und v0.14.0 geprüft, nicht gegen
# eine laufende Instanz. Dokumentation: docs/ im Repository OpenWebUI-Self-Service.
# ---------------------------------------------------------------------------

import ast
import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import JSON, BigInteger, Column, MetaData, Table, Text, func, insert, select, update

from open_webui.env import DATABASE_SCHEMA
from open_webui.events import EVENTS, publish_event
from open_webui.internal.db import get_async_db_context
from open_webui.models.functions import Functions
from open_webui.models.groups import Groups
from open_webui.models.knowledge import KnowledgeForm, Knowledges
from open_webui.models.users import Users
from open_webui.utils.auth import bearer_security, get_current_user, get_verified_user

try:  # Teams gibt es erst ab Open WebUI 0.14 (Access-Grant-Principal "team")
    from open_webui.models.teams import Teams
except ImportError:
    Teams = None

log = logging.getLogger("workspace_self_service")
log.setLevel(logging.INFO)

SOURCE = "workspace_self_service"
ROUTE_MARK = "_kbss_route"  # unverändert seit 0.1, damit Updates alte Routen sicher entfernen
LEGACY_PREFIX = "/kb-antrag"
CACHE_TTL = 15  # Sekunden; Valves/Aktiv-Status werden pro Replica aus der DB gelesen
RESERVED_PREFIXES = {"api", "static", "ws", "oauth", "cache", "assets", "_app", "workspace", "admin", "c", "s"}
OPEN_STATES = ("pending", "failed")
VERIFIED_ROLES = ("user", "admin")  # = VERIFIED_USER_ROLES in 0.13/0.14
KINDS = ("knowledge", "share", "tool", "skill", "connector")
ADMIN_KINDS = ("tool", "skill")  # Inhalt kann Code ausführen bzw. anleiten -> nur Admins
KIND_LABEL = {"knowledge": "Wissensdatenbank", "share": "Freigabe", "tool": "Tool", "skill": "Skill",
              "connector": "Konnektor-Zugriff"}
AUTH_LABEL = {
    "none": "keine",
    "bearer": "API-Key (gemeinsam)",
    "session": "Open-WebUI-Sitzung",
    "system_oauth": "Open-WebUI-Anmeldung (OAuth)",
    "oauth_2.1": "eigene Anmeldung (OAuth 2.1)",
    "oauth_2.1_static": "eigene Anmeldung (OAuth 2.1)",
    "oauth_2.1_cimd": "eigene Anmeldung (OAuth 2.1)",
}
ROUTE_LABEL = {"direct": "direkt", "litellm": "über LiteLLM", "other": "sonstige"}
TARGET_LABEL = {"model": "Modell", "skill": "Skill"}

_STATE: dict = {"function_id": None, "mounted": False, "prefix": None, "cache": {}, "table_ready": False}
_FALLBACK_ID = re.sub(r"^function_(.+?)(_[0-9a-f]{32})?$", r"\1", __name__)

# ===========================================================================
# 1. Persistenz
# ===========================================================================
_META = MetaData(schema=DATABASE_SCHEMA)  # eigenes MetaData: nicht in Open WebUIs Alembic-Base
T = Table(
    "kb_selfservice_request",  # Name seit 0.1 unverändert (bestehende Installationen)
    _META,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, default=""),
    Column("justification", Text, nullable=False, default=""),
    Column("audience", JSON, nullable=False),  # [{"type": "group"|"team", "id": ...}] mit Lesezugriff
    Column("status", Text, nullable=False, index=True),  # pending|approving|approved|rejected|failed|withdrawn
    Column("source", Text, nullable=False),  # portal|native
    Column("decided_by", Text, nullable=True),
    Column("decision_comment", Text, nullable=True),
    Column("knowledge_id", Text, nullable=True),
    Column("created_at", BigInteger, nullable=False),
    Column("decided_at", BigInteger, nullable=True),
    # ab 0.4.0
    Column("kind", Text, nullable=True),  # knowledge|share|tool, NULL = knowledge (Altbestand)
    Column("target_type", Text, nullable=True),  # share: model|skill, tool: tool, skill: skill
    Column("target_id", Text, nullable=True),  # share: Modell-/Skill-ID, tool/skill: neue ID
    Column("payload", JSON, nullable=True),  # tool: {"content", "analysis"}, skill: {"files", "analysis", ...}
)
_ADDED_COLUMNS = {"kind": "TEXT", "target_type": "TEXT", "target_id": "TEXT", "payload": "JSON"}

# Katalogangaben zu Konnektoren (ab 0.6.0). Bewusst nicht in tool_server.connections,
# damit die Function die Verbindungsdaten nur für Freigaben anfasst.
T_CONN = Table(
    "selfservice_connector_meta",
    _META,
    Column("connector_key", Text, primary_key=True),  # "<type>:<info.id>", z. B. "mcp:github"
    Column("data", JSON, nullable=False),  # route, owner, data_class, notes, requestable, hidden
    Column("updated_by", Text, nullable=True),
    Column("updated_at", BigInteger, nullable=True),
)


async def _ensure_table() -> None:
    if _STATE["table_ready"]:
        return
    from open_webui.internal.db import engine  # sync engine, nur für DDL
    from sqlalchemy import inspect, text

    def _create():
        try:
            _META.create_all(engine, checkfirst=True)
        except Exception as e:  # zwei Replicas starten gleichzeitig
            log.info("self-service: create_all übersprungen: %s", e)
        # Migration 0.3 -> 0.4: fehlende Spalten ergänzen (create_all ändert keine bestehende Tabelle)
        try:
            existing = {c["name"] for c in inspect(engine).get_columns(T.name, schema=DATABASE_SCHEMA)}
        except Exception as e:
            log.warning("self-service: Spalten nicht lesbar: %s", e)
            return
        qname = f'"{DATABASE_SCHEMA}"."{T.name}"' if DATABASE_SCHEMA else f'"{T.name}"'
        for col, ddl in _ADDED_COLUMNS.items():
            if col in existing:
                continue
            try:
                with engine.begin() as conn:
                    conn.execute(text(f'ALTER TABLE {qname} ADD COLUMN "{col}" {ddl}'))
                log.info("self-service: Spalte %s ergänzt", col)
            except Exception as e:  # parallel von anderer Replica angelegt
                log.info("self-service: Spalte %s nicht ergänzt: %s", col, e)

    await asyncio.to_thread(_create)
    _STATE["table_ready"] = True


def _row(r) -> Optional[dict]:
    if r is None:
        return None
    d = dict(r._mapping)
    d["kind"] = d.get("kind") or "knowledge"
    return d


async def _get(req_id: str) -> Optional[dict]:
    async with get_async_db_context() as db:
        return _row((await db.execute(select(T).where(T.c.id == req_id))).first())


async def _list(*where, limit: int = 200) -> list[dict]:
    async with get_async_db_context() as db:
        rows = (await db.execute(select(T).where(*where).order_by(T.c.created_at.desc()).limit(limit))).all()
        return [_row(r) for r in rows]


async def _count(*where) -> int:
    async with get_async_db_context() as db:
        return int((await db.execute(select(func.count()).select_from(T).where(*where))).scalar() or 0)


async def _insert(values: dict) -> None:
    async with get_async_db_context() as db:
        await db.execute(insert(T).values(**values))
        await db.commit()


async def _transition(req_id: str, from_states: tuple, values: dict) -> Optional[dict]:
    """Atomarer Statuswechsel (Compare-and-Set). Gewinnt genau ein Aufrufer, auch über Replicas."""
    async with get_async_db_context() as db:
        res = await db.execute(
            update(T).where(T.c.id == req_id, T.c.status.in_(from_states)).values(**values).returning(*T.c)
        )
        row = _row(res.first())
        await db.commit()
        return row


# ===========================================================================
# 2. Einstellungen, Rollen, Hilfsfunktionen
# ===========================================================================
def _csv(value: str) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


def _now() -> int:
    return int(time.time())


def _clean_prefix(p: str) -> str:
    p = "/" + (p or "").strip().strip("/")
    if p == "/" or p.split("/")[1] in RESERVED_PREFIXES:
        return "/self-service"
    return p


async def _settings() -> tuple[dict, bool]:
    """Valves + Aktiv-Status aus der DB (function.valves_updated feuert nur auf einer Replica)."""
    c = _STATE["cache"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["valves"], c["active"]
    fid = _STATE["function_id"] or _FALLBACK_ID
    fn = await Functions.get_function_by_id(fid)
    raw = await Functions.get_function_valves_by_id(fid) if fn else None
    try:
        valves = Event.Valves(**(raw or {})).model_dump()
    except Exception:
        valves = Event.Valves().model_dump()
    active = bool(fn and fn.is_active)
    _STATE["cache"] = {"at": time.monotonic(), "valves": valves, "active": active}
    return valves, active


def _kind_enabled(kind: str, v: dict) -> bool:
    return bool(v.get(f"enable_{kind}", True))


async def _is_approver(user, v: dict) -> bool:
    """Approver für Wissensdatenbanken und Freigaben (Teilen)."""
    if user.role == "admin" and v["admins_can_approve"]:
        return True
    ids = set(_csv(v["approver_group_ids"]))
    if not ids:
        return False
    groups = await Groups.get_groups_by_member_id(user.id, include_inherited=True)
    return any(g.id in ids for g in groups)


def _is_admin_reviewer(user) -> bool:
    # Tools laufen im Open-WebUI-Prozess, Skills leiten Ausführungswerkzeuge an -> ausschließlich Admins.
    return user.role == "admin"


def _admin_kinds(v: dict) -> tuple:
    # Konnektor-Zugriffe entscheiden standardmäßig Admins (Valve connector_reviewers).
    return ADMIN_KINDS + (("connector",) if v.get("connector_reviewers", "admins") == "admins" else ())


async def _can_decide(user, rec: dict, v: dict) -> bool:
    return _is_admin_reviewer(user) if rec["kind"] in _admin_kinds(v) else await _is_approver(user, v)


def _share_types(v: dict) -> list[str]:
    return [t for t in _csv(v.get("share_types", "model")) if t in ("model", "skill")]


async def _approver_user_ids(v: dict) -> set[str]:
    ids: set[str] = set()
    for gid in _csv(v["approver_group_ids"]):
        try:
            ids.update(await Groups.get_group_user_ids_by_id(gid))
        except Exception:
            log.warning("self-service: Approver-Gruppe %s nicht lesbar", gid)
    return ids


async def _admin_user_ids() -> set[str]:
    try:
        res = await Users.get_users(filter={"roles": ["admin"]}, limit=500)
        users = res.get("users", []) if isinstance(res, dict) else res
        return {u["id"] if isinstance(u, dict) else u.id for u in users}
    except Exception as e:
        log.warning("self-service: Admins nicht lesbar: %s", e)
        return set()


async def _user_audiences(user) -> list[dict]:
    """Zielgruppen, die die Person beantragen darf: eigene Gruppen, ab 0.14 auch eigene Teams."""
    out = [
        {"type": "group", "id": g.id, "name": g.name}
        for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)
    ]
    if Teams is not None:
        try:
            out += [{"type": "team", "id": t.id, "name": t.name} for t in await Teams.get_teams_by_member_id(user.id)]
        except Exception as e:  # Teams deaktiviert / Tabelle fehlt
            log.debug("self-service: Teams nicht lesbar: %s", e)
    return out


async def _audience_names() -> dict[tuple, str]:
    names = {("group", g.id): g.name for g in await Groups.get_all_groups()}
    if Teams is not None:
        try:
            names.update({("team", t.id): t.name for t in await Teams.get_all_teams()})
        except Exception as e:
            log.debug("self-service: Teams nicht lesbar: %s", e)
    return names


def _clean_audience(entries, allowed) -> list[dict]:
    """Dedupliziert und behält nur Einträge, deren (type, id) in allowed liegt."""
    out, seen = [], set()
    for e in entries or []:
        e = e.model_dump() if isinstance(e, BaseModel) else dict(e)
        key = (e.get("type"), e.get("id"))
        if key in allowed and key not in seen:
            seen.add(key)
            out.append({"type": key[0], "id": key[1]})
    return out


def _grants(audience: list[dict]) -> list[dict]:
    # Gruppen/Teams erhalten Lesezugriff.
    return [{"principal_type": a["type"], "principal_id": a["id"], "permission": "read"} for a in audience]


def _grant_tuples(grants) -> list[tuple]:
    out = []
    for g in grants or []:
        g = g.model_dump() if isinstance(g, BaseModel) else (g if isinstance(g, dict) else vars(g))
        out.append((g.get("principal_type"), g.get("principal_id"), g.get("permission")))
    return out


def _require_bearer(request: Request) -> None:
    # CSRF-Härtung wie bei Prune: zustandsändernde Aufrufe nie nur per Cookie.
    if not request.headers.get("authorization", "").lower().startswith("bearer "):
        raise HTTPException(status_code=403, detail="Bearer token required")


def _audit(action: str, rec: dict, actor) -> None:
    # Strukturiertes Audit-Log auf stdout (für SIEM / Revision).
    log.info(
        "AUDIT %s",
        json.dumps(
            {
                "component": SOURCE,
                "action": action,
                "kind": rec.get("kind"),
                "request_id": rec.get("id"),
                "name": rec.get("name"),
                "target_type": rec.get("target_type"),
                "target_id": rec.get("target_id"),
                "requester_id": rec.get("user_id"),
                "actor_id": getattr(actor, "id", None),
                "actor_email": getattr(actor, "email", None),
                "status": rec.get("status"),
                "knowledge_id": rec.get("knowledge_id"),
                "audience": rec.get("audience"),
                "ts": _now(),
            },
            ensure_ascii=False,
        ),
    )


# ---- eigene Modelle und Skills (für Freigabe-Anträge) ----
async def _get_item(target_type: str, target_id: str):
    if target_type == "model":
        from open_webui.models.models import Models

        return await Models.get_model_by_id(target_id)
    if target_type == "skill":
        from open_webui.models.skills import Skills

        return await Skills.get_skill_by_id(target_id)
    return None


async def _owned_items(user) -> list[dict]:
    """Eigene Workspace-Modelle und Skills. Lädt alle und filtert – für einige Hundert Einträge ausreichend."""
    out = []
    try:
        from open_webui.models.models import Models

        for m in await Models.get_models():
            if m.user_id == user.id:
                out.append({"type": "model", "id": m.id, "name": m.name, "grants": _grant_tuples(m.access_grants)})
    except Exception as e:
        log.warning("self-service: Modelle nicht lesbar: %s", e)
    try:
        from open_webui.models.skills import Skills

        for s in await Skills.get_skills():
            if s.user_id == user.id:
                out.append({"type": "skill", "id": s.id, "name": s.name, "grants": _grant_tuples(s.access_grants)})
    except Exception as e:
        log.warning("self-service: Skills nicht lesbar: %s", e)
    return out


# ---- Konnektoren (tool_server.connections) ----
async def _connections() -> list[dict]:
    from open_webui.models.config import Config

    return [dict(c) for c in (await Config.get("tool_server.connections", []) or []) if isinstance(c, dict)]


def _conn_key(conn: dict, idx: int) -> tuple[str, str]:
    """Katalogschlüssel und Tool-ID, wie Open WebUI sie bildet (MCP: server:mcp:<id>, OpenAPI: server:<id|idx>)."""
    ctype = conn.get("type") or "openapi"
    cid = (conn.get("info") or {}).get("id")
    if cid:
        key = f"{ctype}:{cid}"
    else:  # ohne ID: stabil über URL/Pfad statt Listenposition, ohne die URL preiszugeben
        digest = hashlib.sha1(f"{conn.get('url', '')}|{conn.get('path', '')}".encode()).hexdigest()[:12]
        key = f"{ctype}:url-{digest}"
    tool_id = f"server:mcp:{cid}" if ctype == "mcp" else f"server:{cid or idx}"
    return key, tool_id


def _conn_config(conn: dict) -> dict:
    config = dict(conn.get("config") or {})
    try:  # Altformat access_control -> access_grants, wie Open WebUI selbst
        from open_webui.utils.access_control import migrate_access_control

        migrate_access_control(config)
    except Exception:
        pass
    return config


def _conn_name(conn: dict, idx: int) -> str:
    info = conn.get("info") or {}
    if info.get("name"):
        return info["name"]
    if info.get("id"):
        return info["id"]
    url = conn.get("url") or ""
    return re.sub(r"^https?://", "", url).split("/")[0] or f"Verbindung {idx + 1}"


async def _conn_metas() -> dict[str, dict]:
    async with get_async_db_context() as db:
        rows = (await db.execute(select(T_CONN))).all()
        return {r._mapping["connector_key"]: dict(r._mapping["data"] or {}) for r in rows}


async def _save_conn_meta(key: str, data: dict, user_id: str) -> None:
    async with get_async_db_context() as db:
        exists = (await db.execute(select(T_CONN.c.connector_key).where(T_CONN.c.connector_key == key))).first()
        values = {"data": data, "updated_by": user_id, "updated_at": _now()}
        if exists:
            await db.execute(update(T_CONN).where(T_CONN.c.connector_key == key).values(**values))
        else:
            await db.execute(insert(T_CONN).values(connector_key=key, **values))
        await db.commit()


def _model_tool_ids(model) -> list[str]:
    meta = getattr(model, "meta", None)
    if isinstance(meta, BaseModel):
        meta = meta.model_dump()
    return list((meta or {}).get("toolIds") or []) if isinstance(meta, dict) else []


async def _models_by_tool() -> dict[str, list]:
    from open_webui.models.models import Models

    out: dict[str, list] = {}
    try:
        for m in await Models.get_all_models():
            for tid in _model_tool_ids(m):
                out.setdefault(tid, []).append(m)
    except Exception as e:
        log.warning("self-service: Modelle nicht lesbar: %s", e)
    return out


async def _model_visible(user, model, user_group_ids: set[str]) -> bool:
    if user.role == "admin" or getattr(model, "user_id", None) == user.id:
        return True
    from open_webui.utils.access_control import has_access

    grants = [{"principal_type": t, "principal_id": i, "permission": p} for t, i, p in _grant_tuples(model.access_grants)]
    return await has_access(user.id, "read", grants, user_group_ids)


def _persistent_connections() -> bool:
    try:
        from open_webui.models.config import Config

        return bool(Config.persistent_enabled_for("tool_server.connections"))
    except Exception:
        return True


async def _conn_access(user, conn: dict, user_group_ids: set[str]) -> bool:
    from open_webui.utils.access_control import has_connection_access

    return await has_connection_access(user, conn, user_group_ids)


async def _catalog(user, v: dict) -> list[dict]:
    """Konnektoren aus tool_server.connections, ohne Geheimnisse (key, headers, OAuth-Daten)."""
    is_admin = user.role == "admin"
    user_group_ids = {g.id for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)}
    metas = await _conn_metas()
    by_tool = await _models_by_tool()
    names = await _audience_names()
    pending = {r["target_id"] for r in await _list(T.c.user_id == user.id, T.c.kind == "connector", T.c.status == "pending")}
    out = []
    for idx, raw in enumerate(await _connections()):
        key, tool_id = _conn_key(raw, idx)
        config = _conn_config(raw)
        conn = {**raw, "config": config}
        meta = {"route": "", "owner": "", "data_class": "", "notes": "", "requestable": True, "hidden": False,
                **metas.get(key, {})}
        enabled = bool(config.get("enable"))
        my_access = await _conn_access(user, conn, user_group_ids)
        if not is_admin and (not enabled or (meta["hidden"] and not my_access)):
            continue
        grants = _grant_tuples(config.get("access_grants") or [])
        public = any(t == "user" and i == "*" for t, i, _ in grants)
        groups = sorted({names.get(("group", i), i) for t, i, _ in grants if t == "group"})
        persons = len({i for t, i, _ in grants if t == "user" and i != "*"})
        models, hidden_models = [], 0
        for m in by_tool.get(tool_id, []):
            if await _model_visible(user, m, user_group_ids):
                models.append({"id": m.id, "name": m.name, "base": getattr(m, "base_model_id", None) is None})
            else:
                hidden_models += 1
        auth = raw.get("auth_type") or "bearer"
        reason = None
        if not _kind_enabled("connector", v):
            reason = "Zugriffsanträge sind deaktiviert."
        elif not enabled:
            reason = "Konnektor ist deaktiviert."
        elif not meta["requestable"]:
            reason = "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
        elif not _persistent_connections():
            reason = "Konnektoren werden nicht in der Datenbank gespeichert."
        entry = {
            "key": key,
            "tool_id": tool_id,
            "name": _conn_name(raw, idx),
            "description": (raw.get("info") or {}).get("description", ""),
            "type": raw.get("type") or "openapi",
            "auth_type": auth,
            "auth_label": AUTH_LABEL.get(auth, auth),
            "personal_login": auth in ("oauth_2.1", "oauth_2.1_static", "oauth_2.1_cimd"),
            "enabled": enabled,
            "access": {"public": public, "groups": groups, "persons": persons,
                       "admins_only": not grants},
            "my_access": my_access,
            "pending": key in pending,
            "models": models,
            "hidden_models": hidden_models,
            "meta": {**meta, "route_label": ROUTE_LABEL.get(meta.get("route") or "", "")},
            # Gruppenfreigaben auch dann beantragbar, wenn die Person selbst schon Zugriff hat
            "requestable": reason is None,
            "not_requestable_reason": reason,
        }
        if is_admin:
            entry["url"] = raw.get("url", "")
            entry["path"] = raw.get("path", "")
            entry["has_function_filter"] = bool(config.get("function_name_filter_list"))
        out.append(entry)
    return out


# ===========================================================================
# 3. Statische Code-Analyse für Tools (ast.parse, keine Ausführung)
# ===========================================================================
RISKY_MODULES = {
    "subprocess": "startet Prozesse",
    "os": "Betriebssystem-Zugriff",
    "sys": "Interpreter-Zugriff",
    "shutil": "Dateioperationen",
    "socket": "Netzwerk",
    "ctypes": "nativer Code",
    "pickle": "unsichere Deserialisierung",
    "marshal": "unsichere Deserialisierung",
    "importlib": "dynamische Imports",
    "multiprocessing": "startet Prozesse",
    "requests": "Netzwerk",
    "httpx": "Netzwerk",
    "aiohttp": "Netzwerk",
    "urllib": "Netzwerk",
    "http": "Netzwerk",
    "ftplib": "Netzwerk",
    "smtplib": "E-Mail-Versand",
    "paramiko": "SSH",
    "open_webui": "Zugriff auf Open-WebUI-Interna",
}
RISKY_CALLS = {
    "eval": "führt Code aus",
    "exec": "führt Code aus",
    "compile": "erzeugt Code",
    "__import__": "dynamischer Import",
    "open": "Dateizugriff",
    "system": "Shell-Befehl",
    "popen": "Shell-Befehl",
    "rmtree": "löscht Verzeichnisse",
    "loads": "Deserialisierung",
}


def _frontmatter(content: str) -> dict:
    try:
        from open_webui.utils.plugin import extract_frontmatter  # reiner Regex-Parser

        return extract_frontmatter(content) or {}
    except Exception:
        return {}


def _analyze_tool(content: str) -> dict:
    result = {"ok": False, "error": None, "has_tools_class": False, "methods": [], "imports": [],
              "flags": [], "frontmatter": _frontmatter(content), "lines": content.count("\n") + 1}
    try:
        tree = ast.parse(content)
    except SyntaxError as e:
        result["error"] = f"Syntaxfehler in Zeile {e.lineno}: {e.msg}"
        return result
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imports.add(a.name.split(".")[0])
                if a.name.split(".")[0] in RISKY_MODULES:
                    result["flags"].append({"line": node.lineno, "text": f"import {a.name} – {RISKY_MODULES[a.name.split('.')[0]]}"})
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            imports.add(root)
            if root in RISKY_MODULES:
                result["flags"].append({"line": node.lineno, "text": f"from {node.module} import … – {RISKY_MODULES[root]}"})
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name in RISKY_CALLS:
                result["flags"].append({"line": node.lineno, "text": f"{name}(…) – {RISKY_CALLS[name]}"})
        elif isinstance(node, ast.ClassDef) and node.name == "Tools":
            result["has_tools_class"] = True
            result["methods"] = [
                n.name for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")
            ]
    result["imports"] = sorted(imports)
    result["flags"].sort(key=lambda f: f["line"])
    result["ok"] = result["has_tools_class"]
    if not result["has_tools_class"]:
        result["error"] = "Klasse Tools fehlt."
    return result


# ---- Skills: SKILL.md + Dateien, Prüfung per Textmuster (Skills werden nicht ausgeführt,
#      können das Modell aber anleiten, Befehle mit den Werkzeugen der Nutzer:innen auszuführen)
SCRIPT_EXTENSIONS = (".py", ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".js", ".mjs", ".ts",
                     ".rb", ".pl", ".php", ".lua", ".go", ".rs")
SKILL_PATTERNS = [
    (re.compile(r"\b(curl|wget|Invoke-WebRequest|iwr|scp|ssh|rsync|nc|netcat)\b"), "Netzwerkzugriff"),
    (re.compile(r"\brm\s+-[a-zA-Z]*[rf]|\bdel\s+/[sq]|\bformat\s+[a-z]:|\bmkfs\b", re.I), "löscht Daten"),
    (re.compile(r"\b(sudo|chmod|chown|su\s+-|runas)\b"), "Rechteänderung"),
    (re.compile(r"\b(pip3?|npm|yarn|apt(-get)?|dnf|yum|brew|choco|winget)\s+install\b"), "installiert Software"),
    (re.compile(r"\b(subprocess|os\.system|os\.popen|eval\s*\(|exec\s*\(|bash\s+-c|sh\s+-c|powershell)\b"), "führt Befehle/Code aus"),
    (re.compile(r"https?://[^\s)>\]\"']+"), "URL"),
    (re.compile(r"(api[_-]?key|token|passwor[dt]|secret|bearer)\s*[:=]", re.I), "Zugangsdaten im Klartext?"),
    (re.compile(r"ignor(e|iere)\s+(all|previous|alle|vorherige)|system\s*prompt|disregard", re.I), "möglicher Prompt-Injection-Text"),
]
MAX_SKILL_FLAGS = 200


def _skill_frontmatter(content: str) -> dict:
    try:
        from open_webui.utils.skill_files import frontmatter  # yaml.safe_load, keine Ausführung

        return frontmatter(content) or {}
    except Exception:
        m = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---", content or "", re.S)
        out = {}
        for line in (m.group(1).splitlines() if m else []):
            if ":" in line:
                k, _, val = line.partition(":")
                out[k.strip()] = val.strip()
        return out


def _file_size(f: dict) -> int:
    if f.get("encoding") == "base64":
        return len(f.get("content") or "") * 3 // 4
    return len((f.get("content") or "").encode())


def _analyze_skill(files: list[dict]) -> dict:
    result = {"ok": False, "error": None, "frontmatter": {}, "files": [], "flags": [], "scripts": 0}
    paths = [f.get("path") for f in files]
    if "SKILL.md" not in paths or not next((f.get("content") for f in files if f.get("path") == "SKILL.md"), "").strip():
        result["error"] = "SKILL.md fehlt oder ist leer."
    for f in files:
        path, binary = f.get("path") or "?", f.get("encoding") == "base64"
        is_script = path.lower().endswith(SCRIPT_EXTENSIONS)
        result["files"].append({"path": path, "bytes": _file_size(f), "binary": binary, "script": is_script})
        if path == "SKILL.md":
            result["frontmatter"] = {k: str(v) for k, v in _skill_frontmatter(f.get("content") or "").items()}
        if is_script:
            result["scripts"] += 1
            result["flags"].append({"file": path, "line": 0, "text": "Skript – kann über Code Interpreter oder Terminal ausgeführt werden"})
        if binary:
            result["flags"].append({"file": path, "line": 0, "text": "Binärdatei – Inhalt nicht prüfbar"})
            continue
        content = f.get("content") or ""
        if path.lower().endswith(".py"):  # Python-Skripte wie Tools per ast prüfen
            py = _analyze_tool(content)
            if (py.get("error") or "").startswith("Syntaxfehler"):
                result["flags"].append({"file": path, "line": 0, "text": py["error"]})
            result["flags"] += [{"file": path, **fl} for fl in py["flags"]]
        patterns = SKILL_PATTERNS if not path.lower().endswith(".py") else [x for x in SKILL_PATTERNS if x[1] != "führt Befehle/Code aus"]
        for no, line in enumerate(content.splitlines(), 1):
            for pattern, label in patterns:  # .py: Ausführungs-Aufrufe deckt die ast-Prüfung ab
                m = pattern.search(line)
                if m:
                    result["flags"].append({"file": path, "line": no, "text": f"{label}: {m.group(0)[:80]}"})
            if len(result["flags"]) >= MAX_SKILL_FLAGS:
                break
    result["flags"] = result["flags"][:MAX_SKILL_FLAGS]
    result["ok"] = result["error"] is None
    return result


# ===========================================================================
# 4. Benachrichtigung (nur Open-WebUI-Inbox)
# ===========================================================================
async def _inbox(user_ids: set[str], message: str, key: str, v: dict) -> None:
    if not v["notify_inbox"] or not user_ids:
        return
    try:
        from open_webui.models.notifications import emit_changes, insert_notifications

        async with get_async_db_context() as db:
            delivered = await insert_notifications(
                recipients={uid: "system.announcement" for uid in user_ids},
                event_key=key[:512],
                data={"message": message[:2000]},
                db=db,
            )
            await db.commit()
        await emit_changes(delivered)
    except Exception as e:  # Inbox abgeschaltet o. Ä.: Antrag bleibt gültig
        log.warning("self-service: Inbox-Benachrichtigung fehlgeschlagen: %s", e)


def _describe(rec: dict) -> str:
    if rec["kind"] == "share":
        return f"Freigabe für {TARGET_LABEL.get(rec.get('target_type'), 'Objekt')} „{rec['name']}“"
    if rec["kind"] == "tool":
        return f"Tool „{rec['name']}“ ({rec.get('target_id')})"
    if rec["kind"] == "skill":
        return f"Skill „{rec['name']}“ ({rec.get('target_id')})"
    if rec["kind"] == "connector":
        return f"Zugriff auf Konnektor „{rec['name']}“"
    return f"Wissensdatenbank „{rec['name']}“"


# ===========================================================================
# 5. Fachlogik
# ===========================================================================
async def _create_request(
    user,
    *,
    kind: str,
    name: str,
    description: str,
    justification: str,
    audience: list,
    source: str,
    v: dict,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    payload: Optional[dict] = None,
) -> dict:
    name = (name or "").strip()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="Name fehlt.")
    if await _count(T.c.user_id == user.id, T.c.status == "pending") >= int(v["max_open_requests_per_user"]):
        raise HTTPException(status_code=429, detail="Zu viele offene Anträge. Bitte Entscheidung abwarten.")
    allowed = {(a["type"], a["id"]) for a in await _user_audiences(user)}
    audience = _clean_audience(audience, allowed)

    rec = {
        "id": str(uuid.uuid4()),
        "user_id": user.id,
        "kind": kind,
        "name": name,
        "description": (description or "").strip()[:2000],
        "justification": (justification or "").strip()[:2000],
        "audience": audience,
        "status": "pending",
        "source": source,
        "target_type": target_type,
        "target_id": target_id,
        "payload": payload,
        "created_at": _now(),
    }
    await _insert(rec)
    _audit("submitted", rec, user)
    recipients = await _admin_user_ids() if kind in _admin_kinds(v) else await _approver_user_ids(v)
    recipients.discard(user.id)
    await _inbox(
        recipients,
        f"Neuer Antrag: {_describe(rec)} von {user.name}. Prüfung unter {_STATE['prefix']}#review",
        f"wss:{rec['id']}:submitted",
        v,
    )
    return rec


async def _fail(req_id: str, claimed: dict, approver, detail: str, status_code: int = 500):
    failed = await _transition(req_id, ("approving",), {"status": "failed"})
    _audit("failed", failed or claimed, approver)
    raise HTTPException(status_code=status_code, detail=f"{detail} Der Antrag steht auf „Fehler“ und kann erneut freigegeben werden.")


async def _do_knowledge(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.routers.knowledge import embed_knowledge_base_metadata

    kb = await Knowledges.insert_new_knowledge(
        rec["user_id"],  # Antragsteller:in wird Eigentümer:in
        KnowledgeForm(name=rec["name"], description=rec["description"], access_grants=_grants(audience)),
    )
    if kb is None:
        raise RuntimeError("insert_new_knowledge lieferte None")
    try:  # Seiteneffekte wie im nativen Endpunkt, best effort
        await embed_knowledge_base_metadata(request, kb.id, kb.name, kb.description)
    except Exception as e:
        log.warning("self-service: KB-Metadaten-Embedding fehlgeschlagen: %s", e)
    try:
        await publish_event(request, EVENTS.KNOWLEDGE_CREATED, actor=approver, subject_id=kb.id, source=SOURCE,
                            data={"name": kb.name, "owner_id": rec["user_id"], "request_id": rec["id"]})
    except Exception as e:
        log.warning("self-service: knowledge.created nicht publiziert: %s", e)
    if v["maintainer_group_id"]:
        try:  # Pflege in der nativen UI braucht workspace.knowledge
            await Groups.add_users_to_group(v["maintainer_group_id"], [rec["user_id"]])
        except Exception as e:
            log.warning("self-service: Aufnahme in Pflege-Gruppe fehlgeschlagen: %s", e)
    return {
        "values": {"knowledge_id": kb.id},
        "message": f"Ihre Wissensdatenbank „{kb.name}“ wurde freigegeben und angelegt: /workspace/knowledge/{kb.id}",
    }


async def _do_share(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.access_grants import AccessGrants

    item = await _get_item(rec["target_type"], rec["target_id"])
    if item is None:
        raise LookupError(f"{TARGET_LABEL.get(rec['target_type'], 'Objekt')} existiert nicht mehr.")
    if item.user_id != rec["user_id"]:
        raise PermissionError("Antragsteller:in ist nicht mehr Owner.")
    # Bestehende Freigaben behalten, beantragte Lesezugriffe ergänzen.
    current = _grant_tuples(item.access_grants)
    have = {(t, i) for t, i, _ in current}
    merged = [{"principal_type": t, "principal_id": i, "permission": p} for t, i, p in current]
    merged += [g for g in _grants(audience) if (g["principal_type"], g["principal_id"]) not in have]
    await AccessGrants.set_access_grants(rec["target_type"], rec["target_id"], merged)
    if rec["target_type"] == "model":
        try:
            from open_webui.models.models import Models

            await Models.update_model_updated_at_by_id(rec["target_id"])
        except Exception as e:
            log.warning("self-service: updated_at nicht gesetzt: %s", e)
    event = getattr(EVENTS, "MODEL_ACCESS_UPDATED" if rec["target_type"] == "model" else "SKILL_UPDATED", None)
    if event is not None:
        try:
            await publish_event(request, event, actor=approver, subject_id=rec["target_id"], source=SOURCE,
                                data={"name": rec["name"], "request_id": rec["id"]})
        except Exception as e:
            log.warning("self-service: Event nicht publiziert: %s", e)
    return {
        "values": {},
        "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. Die gewählten Gruppen/Teams haben jetzt Lesezugriff.",
    }


async def _do_tool(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.tools import ToolForm
    from open_webui.routers import tools as core_tools

    content = (rec.get("payload") or {}).get("content") or ""
    grants = [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}] + _grants(audience)
    form = ToolForm(id=rec["target_id"], name=rec["name"], content=content,
                    meta={"description": rec["description"]}, access_grants=grants)
    # Wie das Chat-Built-in: Original-Handler mit db=None. Owner = freigebende Admin-Person.
    # Achtung: Der Handler lädt das Modul, d. h. der Code wird hier zum ersten Mal ausgeführt.
    tool = await core_tools.create_new_tools(request, form, approver, None)
    return {
        "values": {"target_id": getattr(tool, "id", rec["target_id"])},
        "message": f"Ihr {_describe(rec)} wurde geprüft und installiert. Es steht im Chat zur Verfügung.",
    }


async def _do_skill(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.skills import SkillForm
    from open_webui.routers import skills as core_skills

    files = (rec.get("payload") or {}).get("files") or []
    content = next((f.get("content") for f in files if f.get("path") == "SKILL.md"), "")
    grants = [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}] + _grants(audience)
    form = SkillForm(id=rec["target_id"], name=rec["name"], description=rec["description"] or None, content=content,
                     files=files, commit_message=f"Freigegeben über Self-Service (Antrag {rec['id']})",
                     access_grants=grants)
    # Wie das Chat-Built-in create_skill: Original-Handler mit db=None. Owner = freigebende Admin-Person.
    skill = await core_skills.create_new_skill(request, form, approver, None)
    return {
        "values": {"target_id": getattr(skill, "id", rec["target_id"])},
        "message": f"Ihr {_describe(rec)} wurde geprüft und freigegeben. Er steht im Chat zur Verfügung.",
    }


async def _do_connector(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.config import Config

    if not Config.persistent_enabled_for("tool_server.connections"):
        raise PermissionError("Konnektoren werden nicht in der Datenbank gespeichert (ENABLE_PERSISTENT_CONFIG=False).")
    # Unmittelbar vor dem Schreiben neu lesen und nur die Freigaben dieser einen Verbindung ändern.
    # Open WebUI speichert die Liste als Ganzes; parallele Admin-Änderungen im selben Moment könnten sonst verloren gehen.
    conns = await _connections()
    idx = next((i for i, c in enumerate(conns) if _conn_key(c, i)[0] == rec["target_id"]), None)
    if idx is None:
        raise LookupError("Konnektor existiert nicht mehr.")
    personal = bool((rec.get("payload") or {}).get("personal"))
    conn = dict(conns[idx])
    config = _conn_config(conn)
    grants = [g for g in (config.get("access_grants") or []) if isinstance(g, dict)]
    have = {(g.get("principal_type"), g.get("principal_id"), g.get("permission")) for g in grants}
    wanted = ([{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}] if personal
              else [g for g in _grants(audience) if g["principal_type"] == "group"])
    if not wanted:
        raise LookupError("Keine gültige Zielgruppe (Konnektoren unterstützen nur Personen und Gruppen).")
    grants += [g for g in wanted if (g["principal_type"], g["principal_id"], "read") not in have]
    config["access_grants"] = grants
    conn["config"] = config
    conns[idx] = conn
    await Config.upsert({"tool_server.connections": conns})
    # Zugriff wird bei jedem Aufruf live aus der Config geprüft -> wirkt sofort auf allen Replicas.
    event = getattr(EVENTS, "CONFIG_TOOL_SERVERS_UPDATED", None)
    if event is not None:
        try:
            await publish_event(request, event, actor=approver, subject_id="tool_server.connections", subject_type="config",
                                source=SOURCE, data={"connector": rec["target_id"], "request_id": rec["id"]})
        except Exception as e:
            log.warning("self-service: Event nicht publiziert: %s", e)
    who = "Sie" if personal else "die gewählten Gruppen"
    return {"values": {}, "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. {who} können ihn jetzt im Chat nutzen."}


HANDLERS = {"knowledge": _do_knowledge, "share": _do_share, "tool": _do_tool, "skill": _do_skill,
            "connector": _do_connector}


async def _approve(request: Request, approver, rec: dict, comment: str, audience: Optional[list], v: dict):
    req_id = rec["id"]
    if rec["user_id"] == approver.id and not v["allow_self_approval"]:
        raise HTTPException(status_code=403, detail="Vier-Augen-Prinzip: eigener Antrag kann nicht freigegeben werden.")
    final_audience = rec["audience"]
    if audience is not None:  # Approver darf Zielgruppen anpassen (alle existierenden Gruppen/Teams)
        final_audience = _clean_audience(audience, set(await _audience_names()))

    claimed = await _transition(
        req_id, OPEN_STATES,
        {"status": "approving", "decided_by": approver.id, "decided_at": _now(),
         "decision_comment": (comment or "")[:2000], "audience": final_audience},
    )
    if claimed is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")

    try:
        result = await HANDLERS[claimed["kind"]](request, approver, claimed, final_audience, v)
    except HTTPException as e:  # z. B. Tool-ID vergeben, Modul lädt nicht
        log.warning("self-service: Freigabe %s fehlgeschlagen: %s", req_id, e.detail)
        await _fail(req_id, claimed, approver, f"Anlage fehlgeschlagen: {e.detail}.", status_code=400)
    except (LookupError, PermissionError) as e:
        await _fail(req_id, claimed, approver, str(e), status_code=409)
    except Exception as e:
        log.exception("self-service: Freigabe %s fehlgeschlagen: %s", req_id, e)
        await _fail(req_id, claimed, approver, "Anlage fehlgeschlagen.")

    done = await _transition(req_id, ("approving",), {"status": "approved", **result["values"]})
    _audit("approved", done, approver)
    await _inbox({claimed["user_id"]}, result["message"], f"wss:{req_id}:approved", v)
    return done


async def _reject(approver, rec: dict, comment: str, v: dict):
    done = await _transition(
        rec["id"], OPEN_STATES,
        {"status": "rejected", "decided_by": approver.id, "decided_at": _now(), "decision_comment": (comment or "")[:2000]},
    )
    if done is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
    _audit("rejected", done, approver)
    await _inbox(
        {done["user_id"]},
        f"Ihr Antrag auf {_describe(done)} wurde abgelehnt. {('Begründung: ' + comment) if comment else ''}",
        f"wss:{rec['id']}:rejected",
        v,
    )
    return done


# ===========================================================================
# 6. Routen
# ===========================================================================
class AudienceRef(BaseModel):
    type: Literal["group", "team"]
    id: str


class RequestBody(BaseModel):
    kind: Literal["knowledge", "share", "tool", "skill", "connector"] = "knowledge"
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)
    justification: str = Field(default="", max_length=2000)
    audience: list[AudienceRef] = Field(default_factory=list)
    target_type: Optional[Literal["model", "skill"]] = None  # share
    target_id: Optional[str] = Field(default=None, max_length=256)  # share
    tool_id: Optional[str] = Field(default=None, max_length=64)  # tool
    skill_id: Optional[str] = Field(default=None, max_length=64)  # skill: ID der freigegebenen Kopie
    source_skill_id: Optional[str] = Field(default=None, max_length=256)  # skill: eigener Skill als Quelle
    content: Optional[str] = None  # tool: Code, skill: SKILL.md (ohne Quelle); Größe über Valves begrenzt
    connector_key: Optional[str] = Field(default=None, max_length=300)  # connector: Katalogschlüssel


class ConnectorMetaBody(BaseModel):
    key: str = Field(max_length=300)
    route: Literal["direct", "litellm", "other", ""] = ""
    owner: str = Field(default="", max_length=200)
    data_class: str = Field(default="", max_length=100)
    notes: str = Field(default="", max_length=2000)
    requestable: bool = True
    hidden: bool = False


class DecisionBody(BaseModel):
    comment: str = Field(default="", max_length=2000)
    audience: Optional[list[AudienceRef]] = None


class AnalyzeBody(BaseModel):
    content: str


class SkillAnalyzeBody(BaseModel):
    content: Optional[str] = None
    source_skill_id: Optional[str] = None


async def _active_user(user=Depends(get_verified_user)):
    # Routen überleben Deaktivieren/Löschen bis zum Neustart -> bei jedem Aufruf prüfen.
    _, active = await _settings()
    if not active:
        raise HTTPException(status_code=404)
    return user


def _public(rec: dict, names: dict[tuple, str], users: dict[str, dict], with_content: bool) -> dict:
    out = {k: rec.get(k) for k in ("id", "kind", "name", "description", "justification", "status", "source",
                                    "decision_comment", "knowledge_id", "target_type", "target_id",
                                    "created_at", "decided_at")}
    out["audience"] = [{**a, "name": names.get((a["type"], a["id"]), a["id"])} for a in rec.get("audience") or []]
    out["requester"] = users.get(rec["user_id"])
    out["decided_by"] = users.get(rec.get("decided_by")) if rec.get("decided_by") else None
    payload = rec.get("payload") or {}
    if rec["kind"] in ADMIN_KINDS:
        out["analysis"] = payload.get("analysis")
    if rec["kind"] == "tool" and with_content:
        out["content"] = payload.get("content")
    if rec["kind"] == "skill":
        out["source_skill_id"] = payload.get("source_skill_id")
        if with_content:
            out["files"] = payload.get("files")
    if rec["kind"] == "connector":
        out["personal"] = bool(payload.get("personal"))
        out["connector_type"] = payload.get("type")
    return out


async def _users_map(ids: set[str]) -> dict[str, dict]:
    out = {}
    for uid in ids:
        u = await Users.get_user_by_id(uid)
        if u:
            out[uid] = {"id": u.id, "name": u.name, "email": u.email}
    return out


def _check_tool_id(tool_id: str) -> str:
    tool_id = (tool_id or "").strip()
    if not tool_id or not tool_id.isidentifier():
        raise HTTPException(status_code=400, detail="Tool-ID: nur Buchstaben, Ziffern und Unterstrich, nicht mit Ziffer beginnen.")
    return tool_id.lower()


def _check_skill_id(skill_id: str) -> str:
    # Gleiche Regel wie create_new_skill: klein, Leerzeichen -> '-', nur [a-z0-9_-].
    skill_id = (skill_id or "").strip().lower().replace(" ", "-")
    if not re.fullmatch(r"[a-z0-9_-]+", skill_id):
        raise HTTPException(status_code=400, detail="Skill-ID: nur Kleinbuchstaben, Ziffern, '-' und '_'.")
    return skill_id


async def _skill_files_for(user, source_skill_id: Optional[str], content: Optional[str], v: dict) -> tuple[list, Optional[dict]]:
    """Dateien aus eigenem Skill (Snapshot) oder aus eingefügter SKILL.md."""
    source = None
    if source_skill_id:
        source = await _get_item("skill", source_skill_id)
        if source is None or source.user_id != user.id:
            raise HTTPException(status_code=404, detail="Nur eigene Skills können als Quelle dienen.")
        files = list((source.data or {}).get("files") or []) or [{"path": "SKILL.md", "content": source.content}]
    else:
        if not (content or "").strip():
            raise HTTPException(status_code=400, detail="SKILL.md fehlt.")
        files = [{"path": "SKILL.md", "content": content}]
    files = [{k: f.get(k) for k in ("path", "content", "encoding") if f.get(k) is not None} for f in files]
    if sum(_file_size(f) for f in files) > int(v["skill_max_kb"]) * 1024:
        raise HTTPException(status_code=413, detail=f"Skill größer als {v['skill_max_kb']} KB.")
    meta = {"source_skill_id": source.id, "source_version_id": getattr(source, "version_id", None)} if source else None
    return files, meta


def _mount(app, prefix: str) -> None:
    # Eigene, veraltete Routen entfernen (In-place-Code-Update), dann neu mounten.
    app.router.routes[:] = [r for r in app.router.routes if not getattr(r, ROUTE_MARK, False)]
    router = APIRouter()

    # ---- Seite: Session-Prüfung, bevor HTML ausgeliefert wird ----
    @router.get(prefix, include_in_schema=False)
    async def page(request: Request, response: Response, background_tasks: BackgroundTasks,
                   auth_token=Depends(bearer_security)):
        try:
            user = await get_current_user(request, response, background_tasks, auth_token)
        except Exception:
            user = None
        _, active = await _settings()
        if user is None or user.role not in VERIFIED_ROLES or not active:
            return RedirectResponse(url="/", status_code=302)
        return HTMLResponse(_PAGE_HTML.replace("__PREFIX__", prefix), headers={"Cache-Control": "no-store"})

    if prefix != LEGACY_PREFIX:  # alte Lesezeichen und Inbox-Links
        @router.get(LEGACY_PREFIX, include_in_schema=False)
        async def legacy():
            return RedirectResponse(url=prefix, status_code=302)

    @router.get(f"{prefix}/api/me", include_in_schema=False)
    async def me(user=Depends(_active_user)):
        v, _ = await _settings()
        return {
            "is_approver": await _is_approver(user, v),
            "is_admin_reviewer": _is_admin_reviewer(user),
            "audiences": await _user_audiences(user),
            "max_open": v["max_open_requests_per_user"],
            "enabled": {k: _kind_enabled(k, v) for k in KINDS},
            "share_types": _share_types(v),
            "tool_max_kb": v["tool_max_kb"],
            "skill_max_kb": v["skill_max_kb"],
            "connector_reviewers": v.get("connector_reviewers", "admins"),
        }

    # ---- Konnektor-Katalog ----
    @router.get(f"{prefix}/api/connectors", include_in_schema=False)
    async def connectors(user=Depends(_active_user)):
        v, _ = await _settings()
        if not _kind_enabled("connector", v):
            raise HTTPException(status_code=403, detail="Der Konnektor-Katalog ist deaktiviert.")
        return {"items": await _catalog(user, v), "persistent": _persistent_connections()}

    @router.put(f"{prefix}/api/connectors/meta", include_in_schema=False)
    async def connector_meta(request: Request, body: ConnectorMetaBody, user=Depends(_active_user)):
        _require_bearer(request)
        if not _is_admin_reviewer(user):
            raise HTTPException(status_code=403, detail="Nur Admins pflegen den Katalog.")
        conns = await _connections()
        if body.key not in {_conn_key(c, i)[0] for i, c in enumerate(conns)}:
            raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
        data = body.model_dump(exclude={"key"})
        await _save_conn_meta(body.key, data, user.id)
        _audit("connector_meta", {"kind": "connector", "target_type": "connector", "target_id": body.key,
                                  "name": json.dumps(data, ensure_ascii=False)[:500]}, user)
        return {"ok": True}

    @router.get(f"{prefix}/api/my-items", include_in_schema=False)
    async def my_items(user=Depends(_active_user)):
        v, _ = await _settings()
        shareable = _share_types(v)
        names = await _audience_names()
        items = []
        for it in await _owned_items(user):
            shared = [{"type": t, "id": i, "name": names.get((t, i), i)} for t, i, _ in it["grants"] if t in ("group", "team")]
            public = any(i == "*" for _, i, _ in it["grants"])
            items.append({"type": it["type"], "id": it["id"], "name": it["name"], "audience": shared, "public": public,
                          "shareable": it["type"] in shareable})
        return {"items": items}

    @router.get(f"{prefix}/api/requests", include_in_schema=False)
    async def list_requests(scope: str = "mine", user=Depends(_active_user)):
        v, _ = await _settings()
        if scope == "pending":
            kinds = []
            if await _is_approver(user, v):
                kinds += ["knowledge", "share"] + (["connector"] if "connector" not in _admin_kinds(v) else [])
            if _is_admin_reviewer(user):
                kinds += list(_admin_kinds(v))
            if not kinds:
                raise HTTPException(status_code=403)
            rows = [r for r in await _list(T.c.status.in_(OPEN_STATES)) if r["kind"] in kinds]
        else:
            rows = await _list(T.c.user_id == user.id)
        names = await _audience_names()
        users = await _users_map({r["user_id"] for r in rows} | {r["decided_by"] for r in rows if r["decided_by"]})
        return {"items": [_public(r, names, users, with_content=scope == "pending") for r in rows]}

    @router.post(f"{prefix}/api/tools/analyze", include_in_schema=False)
    async def analyze(request: Request, body: AnalyzeBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        if len(body.content.encode()) > int(v["tool_max_kb"]) * 1024:
            raise HTTPException(status_code=413, detail=f"Code größer als {v['tool_max_kb']} KB.")
        return _analyze_tool(body.content)

    @router.post(f"{prefix}/api/skills/analyze", include_in_schema=False)
    async def analyze_skill(request: Request, body: SkillAnalyzeBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        files, _meta = await _skill_files_for(user, body.source_skill_id, body.content, v)
        return _analyze_skill(files)

    @router.post(f"{prefix}/api/requests", include_in_schema=False)
    async def create(request: Request, body: RequestBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        if not _kind_enabled(body.kind, v):
            raise HTTPException(status_code=403, detail="Diese Antragsart ist deaktiviert.")
        if not body.justification.strip():
            raise HTTPException(status_code=400, detail="Begründung fehlt.")
        common = dict(description=body.description, justification=body.justification,
                      audience=body.audience, source="portal", v=v)

        if body.kind == "knowledge":
            rec = await _create_request(user, kind="knowledge", name=body.name, **common)

        elif body.kind == "share":
            if not body.target_type or not body.target_id:
                raise HTTPException(status_code=400, detail="Modell oder Skill fehlt.")
            if body.target_type not in _share_types(v):
                raise HTTPException(status_code=403, detail=f"{TARGET_LABEL[body.target_type]}s werden nicht per Freigabe-Antrag geteilt."
                                    + (" Bitte „Skill einreichen“ nutzen." if body.target_type == "skill" else ""))
            item = await _get_item(body.target_type, body.target_id)
            if item is None or item.user_id != user.id:
                raise HTTPException(status_code=404, detail="Nur eigene Modelle und Skills können freigegeben werden.")
            if not body.audience:
                raise HTTPException(status_code=400, detail="Bitte mindestens eine Gruppe oder ein Team wählen.")
            if await _count(T.c.kind == "share", T.c.target_id == item.id, T.c.status == "pending"):
                raise HTTPException(status_code=409, detail="Für dieses Objekt läuft bereits ein Freigabe-Antrag.")
            rec = await _create_request(user, kind="share", name=item.name, target_type=body.target_type,
                                        target_id=item.id, **common)

        elif body.kind == "connector":
            entry = next((c for c in await _catalog(user, v) if c["key"] == body.connector_key), None)
            if entry is None:
                raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
            if entry["my_access"] and not body.audience:
                raise HTTPException(status_code=409, detail="Sie haben bereits Zugriff auf diesen Konnektor.")
            if not entry["requestable"]:
                raise HTTPException(status_code=403, detail=entry.get("not_requestable_reason") or "Für diesen Konnektor sind keine Anträge möglich.")
            if any(a.type != "group" for a in body.audience):
                raise HTTPException(status_code=400, detail="Konnektoren lassen sich nur für Personen und Gruppen freigeben, nicht für Teams.")
            if await _count(T.c.kind == "connector", T.c.target_id == entry["key"], T.c.user_id == user.id,
                            T.c.status == "pending"):
                raise HTTPException(status_code=409, detail="Für diesen Konnektor läuft bereits ein Antrag von Ihnen.")
            personal = not body.audience
            rec = await _create_request(user, kind="connector", name=entry["name"], target_type="connector",
                                        target_id=entry["key"], payload={"personal": personal, "type": entry["type"]},
                                        **common)
            if not personal and not rec["audience"]:
                # Gruppen, in denen die Person nicht Mitglied ist, wurden verworfen -> leeren Antrag nicht stehen lassen.
                await _transition(rec["id"], ("pending",), {"status": "withdrawn", "decided_at": _now()})
                raise HTTPException(status_code=400, detail="Nur eigene Gruppen können gewählt werden.")

        elif body.kind == "skill":
            from open_webui.models.skills import Skills

            skill_id = _check_skill_id(body.skill_id)
            files, meta = await _skill_files_for(user, body.source_skill_id, body.content, v)
            analysis = _analyze_skill(files)
            if not analysis["ok"]:
                raise HTTPException(status_code=400, detail=f"Skill nicht einreichbar: {analysis['error']}")
            fm = analysis["frontmatter"]
            name = (body.name or fm.get("name") or skill_id).strip()
            if await Skills.get_skill_by_id(skill_id) is not None:
                raise HTTPException(status_code=409, detail="Diese Skill-ID ist bereits vergeben.")
            if await Skills.get_skill_by_name(name) is not None:
                raise HTTPException(status_code=409, detail="Ein Skill mit diesem Namen existiert bereits.")
            if await _count(T.c.kind == "skill", T.c.target_id == skill_id, T.c.status.in_(OPEN_STATES)):
                raise HTTPException(status_code=409, detail="Für diese Skill-ID läuft bereits eine Einreichung.")
            common["description"] = body.description or fm.get("description", "")
            rec = await _create_request(user, kind="skill", name=name, target_type="skill", target_id=skill_id,
                                        payload={"files": files, "analysis": analysis, **(meta or {})}, **common)

        else:  # tool
            from open_webui.models.tools import Tools

            tool_id = _check_tool_id(body.tool_id)
            content = body.content or ""
            if len(content.encode()) > int(v["tool_max_kb"]) * 1024:
                raise HTTPException(status_code=413, detail=f"Code größer als {v['tool_max_kb']} KB.")
            analysis = _analyze_tool(content)
            if not analysis["ok"]:
                raise HTTPException(status_code=400, detail=f"Code nicht einreichbar: {analysis['error']}")
            if await Tools.get_tool_by_id(tool_id) is not None:
                raise HTTPException(status_code=409, detail="Diese Tool-ID ist bereits vergeben.")
            if await _count(T.c.kind == "tool", T.c.target_id == tool_id, T.c.status.in_(OPEN_STATES)):
                raise HTTPException(status_code=409, detail="Für diese Tool-ID läuft bereits eine Einreichung.")
            rec = await _create_request(user, kind="tool", name=body.name or tool_id, target_type="tool",
                                        target_id=tool_id, payload={"content": content, "analysis": analysis},
                                        **common)
        return {"ok": True, "id": rec["id"]}

    async def _load_for_decision(req_id: str, user, v: dict) -> dict:
        rec = await _get(req_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Antrag nicht gefunden.")
        if not await _can_decide(user, rec, v):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für diese Antragsart.")
        return rec

    @router.post(f"{prefix}/api/requests/{{req_id}}/approve", include_in_schema=False)
    async def approve(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        rec = await _load_for_decision(req_id, user, v)
        done = await _approve(request, user, rec, body.comment, body.audience, v)
        return {"ok": True, "knowledge_id": done.get("knowledge_id"), "target_id": done.get("target_id")}

    @router.post(f"{prefix}/api/requests/{{req_id}}/reject", include_in_schema=False)
    async def reject(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        rec = await _load_for_decision(req_id, user, v)
        await _reject(user, rec, body.comment, v)
        return {"ok": True}

    @router.post(f"{prefix}/api/requests/{{req_id}}/withdraw", include_in_schema=False)
    async def withdraw(request: Request, req_id: str, user=Depends(_active_user)):
        _require_bearer(request)
        rec = await _get(req_id)
        if rec is None or rec["user_id"] != user.id:
            raise HTTPException(status_code=404)
        done = await _transition(req_id, ("pending",), {"status": "withdrawn", "decided_at": _now()})
        if done is None:
            raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
        _audit("withdrawn", done, user)
        return {"ok": True}

    # ---- Guard: nativer Create-Endpunkt für Wissensdatenbanken ----
    from open_webui.routers import knowledge as core_knowledge

    @router.post("/api/v1/knowledge/create", include_in_schema=False)
    async def guarded_create(request: Request, form_data: KnowledgeForm, user=Depends(get_verified_user)):
        v, active = await _settings()
        # Admins immer durchlassen (unabhängig von admins_can_approve), ebenso Approver.
        if not active or not v["guard_native_create"] or user.role == "admin" or await _is_approver(user, v):
            return await core_knowledge.create_new_knowledge(request=request, form_data=form_data, user=user)
        if v["guard_mode"] == "capture" and _kind_enabled("knowledge", v):
            requested = [{"type": g.get("principal_type"), "id": g.get("principal_id")}
                         for g in (form_data.access_grants or [])
                         if g.get("principal_type") in ("group", "team")]
            rec = await _create_request(
                user, kind="knowledge", name=form_data.name, description=form_data.description,
                justification="(über den nativen Dialog eingereicht)", audience=requested, source="native", v=v,
            )
            # Das native Frontend zeigt 'detail' als Toast an.
            raise HTTPException(
                status_code=403,
                detail=f"Antrag „{rec['name']}“ wurde zur Freigabe eingereicht. Status und Begründung: {prefix}",
            )
        raise HTTPException(status_code=403, detail=f"Neue Wissensdatenbanken bitte unter {prefix} beantragen.")

    before = len(app.router.routes)
    app.include_router(router)
    added = app.router.routes[before:]
    del app.router.routes[before:]
    for r in added:
        setattr(r, ROUTE_MARK, True)
    # Vor alle anderen Routen: Seite vor dem SPA-Catch-all, Guard vor dem Core-Router.
    app.router.routes[0:0] = added

    # Selbsttest nach Upgrades: existiert der Core-Handler noch, den der Guard abschirmt?
    if not any(getattr(r, "endpoint", None) is core_knowledge.create_new_knowledge for r in _iter_routes(app.router.routes)):
        log.warning("self-service: Core-Handler create_new_knowledge nicht gefunden – Upgrade prüfen!")


def _iter_routes(routes):
    # Neuere FastAPI-Versionen kapseln eingebundene Router (original_router).
    for r in routes:
        yield r
        sub = getattr(getattr(r, "original_router", None), "routes", None)
        if sub:
            yield from _iter_routes(sub)


async def _init(app, valves: dict, force: bool = False) -> None:
    if app is None or (_STATE["mounted"] and not force):
        return
    await _ensure_table()
    prefix = _clean_prefix(valves.get("route_prefix"))
    _mount(app, prefix)
    _STATE.update(mounted=True, prefix=prefix, cache={})
    log.info("self-service bereit unter %s (guard=%s/%s, arten=%s)", prefix, valves["guard_native_create"],
             valves["guard_mode"], ",".join(k for k in KINDS if _kind_enabled(k, valves)))


# ===========================================================================
# 7. Event-Function
# ===========================================================================
class Event:
    class Valves(BaseModel):
        route_prefix: str = Field(default="/self-service", description="Pfad des Portals. /kb-antrag leitet dorthin um. Änderung erfordert Neustart.")
        enable_knowledge: bool = Field(default=True, description="Anträge auf neue Wissensdatenbanken.")
        enable_share: bool = Field(default=True, description="Freigabe-Anträge für eigene Objekte (Teilen mit Gruppen/Teams), Typen siehe share_types.")
        share_types: str = Field(default="model", description="Kommagetrennt: model, skill. Skills standardmäßig nicht, sie laufen über die Einreichung.")
        enable_tool: bool = Field(default=True, description="Tool-Einreichung mit Code-Prüfung durch Admins.")
        enable_skill: bool = Field(default=True, description="Skill-Einreichung mit Inhaltsprüfung durch Admins.")
        approver_group_ids: str = Field(default="", description="Kommagetrennte Gruppen-IDs: geben Wissensdatenbanken und Freigaben frei (und legen Wissensdatenbanken nativ an). Tools und Skills geben nur Admins frei.")
        admins_can_approve: bool = Field(default=True, description="Admins dürfen Wissensdatenbanken und Freigaben genehmigen.")
        allow_self_approval: bool = Field(default=False, description="Aus = Vier-Augen-Prinzip, gilt für alle Antragsarten.")
        maintainer_group_id: str = Field(default="", description="Optional: Gruppe mit workspace.knowledge (ohne Sharing-Rechte), in die Antragsteller:innen bei Freigabe einer Wissensdatenbank aufgenommen werden.")
        guard_native_create: bool = Field(default=True, description="POST /api/v1/knowledge/create für Nicht-Approver abfangen.")
        guard_mode: Literal["capture", "block"] = Field(default="capture", description="capture = nativen Dialog als Antrag übernehmen; block = auf das Portal verweisen.")
        max_open_requests_per_user: int = Field(default=3, description="Max. offene Anträge pro Person (alle Arten zusammen).")
        tool_max_kb: int = Field(default=256, description="Maximale Größe eingereichten Tool-Codes in KB.")
        skill_max_kb: int = Field(default=1024, description="Maximale Gesamtgröße eines eingereichten Skills (alle Dateien) in KB.")
        enable_connector: bool = Field(default=True, description="Konnektor-Katalog und Zugriffsanträge (MCP/OpenAPI-Tool-Server)")
        connector_reviewers: Literal["admins", "approvers"] = Field(
            default="admins",
            description="Wer Konnektor-Zugriffe entscheidet: admins (Standard) oder die Approver-Gruppen",
        )
        notify_inbox: bool = Field(default=True, description="Inbox-Benachrichtigungen an Prüfende und Antragsteller:innen (benötigt aktivierte Notifications in Open WebUI).")

    def __init__(self):
        self.valves = self.Valves()

    async def event(self, event: dict, __event_name__: str = None, __app__=None, __id__: str = None, **kwargs):
        name = __event_name__ or ""
        if __id__:
            _STATE["function_id"] = __id__
        subject_id = ((event or {}).get("subject") or {}).get("id")
        own = subject_id == __id__
        valves = self.valves.model_dump()

        if name == "system.startup.completed":  # feuert auf jeder Replica
            await _init(__app__, valves)
            return
        # 0.13.x: function.enable_started; 0.14: function.enabling
        if own and name in ("function.enable_started", "function.enabling", "function.valves_updated", "function.updated"):
            _STATE["cache"] = {}
            await _init(__app__, valves, force=True)
            return
        if own and name in ("function.disable_started", "function.disabling"):
            _STATE["cache"] = {}
            return
        if not _STATE["mounted"]:  # Code-Update ohne Neustart
            await _init(__app__, valves)


# ===========================================================================
# Seite (inline, keine externen Ressourcen -> air-gapped tauglich)
# ===========================================================================
_PAGE_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Self-Service</title>
<style>
:root{color-scheme:light dark;--bg:#fff;--fg:#111;--mut:#666;--card:#f6f6f7;--bd:#ddd;--acc:#2563eb;--ok:#15803d;--err:#b91c1c;--warn:#b45309}
@media (prefers-color-scheme:dark){:root{--bg:#111;--fg:#eee;--mut:#9a9a9a;--card:#1b1b1d;--bd:#333;--warn:#f59e0b}}
body{margin:0;font:14px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
main{max-width:1040px;margin:0 auto;padding:24px}
h1{margin:8px 0 4px}h2{margin:0 0 8px;font-size:17px}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0}
nav button{background:transparent;color:var(--fg);border:1px solid var(--bd)}
nav button.on{background:var(--acc);color:#fff;border-color:var(--acc)}
section{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px 18px;margin:12px 0}
label{display:block;margin:10px 0 4px;font-weight:600}
input[type=text],textarea,select{width:100%;box-sizing:border-box;padding:8px;border:1px solid var(--bd);border-radius:6px;background:var(--bg);color:var(--fg);font:inherit}
textarea{min-height:64px}textarea.code{min-height:280px;font:12px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre}
button{padding:6px 12px;border:0;border-radius:6px;background:var(--acc);color:#fff;font:inherit;cursor:pointer}
button.sec{background:transparent;color:var(--fg);border:1px solid var(--bd)}button.danger{background:var(--err)}
button:disabled{opacity:.5;cursor:default}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--bd);vertical-align:top}
.muted{color:var(--mut)}.small{font-size:12px}
.st-approved{color:var(--ok);font-weight:600}.st-rejected,.st-failed{color:var(--err);font-weight:600}
.badge{display:inline-block;padding:1px 8px;border-radius:999px;border:1px solid var(--bd);font-size:12px;margin-right:6px}
.groups label{display:inline-flex;gap:6px;font-weight:400;margin-right:14px}
.warn{color:var(--warn)}.err{color:var(--err)}.ok{color:var(--ok)}
pre.code{max-height:420px;overflow:auto;background:var(--bg);border:1px solid var(--bd);border-radius:6px;padding:8px;font:12px/1.45 ui-monospace,Menlo,Consolas,monospace}
.card{border:1px solid var(--bd);border-radius:8px;padding:12px;margin:10px 0;background:var(--bg)}
.row{display:flex;gap:12px;flex-wrap:wrap}.row>div{flex:1;min-width:220px}
#msg{min-height:1.5em;margin:8px 0}
.chip{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;margin-left:8px;border:1px solid currentColor}
dl.kv{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;margin:8px 0}dl.kv dt{color:var(--mut)}dl.kv dd{margin:0}
.toolbar{display:flex;gap:12px;flex-wrap:wrap;align-items:center}.toolbar input[type=text]{flex:1;min-width:200px}
.toolbar label{display:inline-flex;gap:6px;font-weight:400;margin:0}
details.req{margin-top:8px}details.req summary{cursor:pointer;color:var(--acc)}
</style></head><body><main>
<p><a href="/">&larr; zur&uuml;ck zu Open WebUI</a></p>
<h1>Self-Service</h1>
<p class="muted">Antr&auml;ge auf Wissensdatenbanken, Freigaben f&uuml;r eigene Modelle, Tool- und Skill-Einreichungen sowie Zugriff auf Konnektoren. Jeder Antrag wird gepr&uuml;ft, bevor er wirksam wird.</p>
<nav id="tabs"></nav>
<div id="msg"></div>

<section data-tab="knowledge" hidden><h2>Neue Wissensdatenbank beantragen</h2>
<p class="muted small">Nach der Freigabe wird die Wissensdatenbank angelegt. Sie werden Eigent&uuml;mer:in und k&ouml;nnen Dokumente hochladen.</p>
<form id="f-knowledge">
<label for="kb-name">Name *</label><input id="kb-name" type="text" maxlength="120" required>
<label for="kb-desc">Beschreibung (wof&uuml;r wird die Wissensdatenbank im Chat genutzt?)</label><textarea id="kb-desc" maxlength="2000"></textarea>
<label for="kb-just">Begr&uuml;ndung / Zweck *</label><textarea id="kb-just" maxlength="2000" required></textarea>
<label>Lesezugriff f&uuml;r Gruppen / Teams</label><div class="groups" data-aud="knowledge"></div>
<p><button type="submit">Antrag einreichen</button></p></form></section>

<section data-tab="share" hidden><h2 id="sh-title">Modell freigeben</h2>
<p class="muted small">Eigene Modelle sind zun&auml;chst nur f&uuml;r Sie sichtbar. Hier beantragen Sie, dass Gruppen oder Teams sie lesen und nutzen d&uuml;rfen.</p>
<form id="f-share">
<label for="sh-item">Objekt *</label><select id="sh-item" required></select>
<div id="sh-current" class="muted small"></div>
<label>Freigeben f&uuml;r *</label><div class="groups" data-aud="share"></div>
<label for="sh-just">Begr&uuml;ndung *</label><textarea id="sh-just" maxlength="2000" required></textarea>
<p><button type="submit">Freigabe beantragen</button></p></form></section>

<section data-tab="tool" hidden><h2>Tool einreichen</h2>
<p class="muted small">Tools sind Python-Code, der auf dem Server l&auml;uft. Ein Admin pr&uuml;ft den Code und installiert das Tool. Sie erhalten danach Lesezugriff, &Auml;nderungen laufen &uuml;ber eine neue Einreichung.</p>
<form id="f-tool">
<div class="row"><div><label for="tl-id">Tool-ID *</label><input id="tl-id" type="text" maxlength="64" placeholder="z. B. wetter_abfrage" required></div>
<div><label for="tl-name">Name *</label><input id="tl-name" type="text" maxlength="120" required></div></div>
<label for="tl-desc">Beschreibung</label><textarea id="tl-desc" maxlength="2000"></textarea>
<label for="tl-just">Begr&uuml;ndung / Einsatzzweck *</label><textarea id="tl-just" maxlength="2000" required></textarea>
<label>Lesezugriff f&uuml;r Gruppen / Teams</label><div class="groups" data-aud="tool"></div>
<label for="tl-code">Code *</label><textarea id="tl-code" class="code" spellcheck="false" required></textarea>
<div id="tl-analysis" class="small"></div>
<p><button type="button" class="sec" id="tl-check">Code pr&uuml;fen</button> <button type="submit">Einreichen</button></p></form></section>

<section data-tab="skill" hidden><h2>Skill einreichen</h2>
<p class="muted small">Skills werden in Chats automatisch angeboten und k&ouml;nnen das Modell anleiten, Skripte oder Befehle auszuf&uuml;hren. Ein Admin pr&uuml;ft den Inhalt und ver&ouml;ffentlicht den Skill. Sie erhalten danach Lesezugriff, &Auml;nderungen laufen &uuml;ber eine neue Einreichung.</p>
<form id="f-skill">
<label>Quelle</label>
<div class="groups"><label><input type="radio" name="sk-src" value="own" id="sk-src-own"> eigener Skill</label>
<label><input type="radio" name="sk-src" value="paste" id="sk-src-paste" checked> SKILL.md einf&uuml;gen</label></div>
<div id="sk-own-box" hidden><label for="sk-source">Eigener Skill *</label><select id="sk-source"></select></div>
<div class="row"><div><label for="sk-id">Skill-ID der Ver&ouml;ffentlichung *</label><input id="sk-id" type="text" maxlength="64" placeholder="z. B. angebotsvorlage" required></div>
<div><label for="sk-name">Name *</label><input id="sk-name" type="text" maxlength="120" required></div></div>
<label for="sk-desc">Beschreibung (leer = aus dem Frontmatter)</label><textarea id="sk-desc" maxlength="2000"></textarea>
<label for="sk-just">Begr&uuml;ndung / Einsatzzweck *</label><textarea id="sk-just" maxlength="2000" required></textarea>
<label>Lesezugriff f&uuml;r Gruppen / Teams</label><div class="groups" data-aud="skill"></div>
<div id="sk-paste-box"><label for="sk-content">SKILL.md *</label><textarea id="sk-content" class="code" spellcheck="false" placeholder="---&#10;name: angebotsvorlage&#10;description: ...&#10;---&#10;# Angebotsvorlage"></textarea></div>
<div id="sk-analysis" class="small"></div>
<p><button type="button" class="sec" id="sk-check">Inhalt pr&uuml;fen</button> <button type="submit">Einreichen</button></p></form></section>

<section data-tab="connectors" hidden><h2>Konnektoren</h2>
<p class="muted small">Alle in Open WebUI angebundenen Tool-Server (MCP und OpenAPI): wie man sich anmeldet, wer Zugriff hat und in welchen Modellen sie hinterlegt sind. Zugangsdaten werden nicht angezeigt.</p>
<div class="toolbar"><input type="text" id="cn-q" placeholder="Suchen (Name, Beschreibung, Modell)">
<label><input type="checkbox" id="cn-mine"> nur nutzbare</label><label><input type="checkbox" id="cn-models"> nur in Modellen hinterlegte</label></div>
<div id="cn-list" class="muted">l&auml;dt&hellip;</div></section>

<section data-tab="mine" hidden><h2>Meine Antr&auml;ge</h2><div id="mine" class="muted">l&auml;dt&hellip;</div></section>
<section data-tab="review" hidden><h2>Zu pr&uuml;fen</h2><div id="pending" class="muted">l&auml;dt&hellip;</div></section>
</main><script>
(function(){
const P='__PREFIX__';
const token=localStorage.getItem('token');
const STATUS={pending:'offen',approving:'in Bearbeitung',approved:'freigegeben',rejected:'abgelehnt',failed:'Fehler',withdrawn:'zur\\u00fcckgezogen'};
const KIND={knowledge:'Wissensdatenbank',share:'Freigabe',tool:'Tool',skill:'Skill',connector:'Konnektor-Zugriff'};
const CTYPE={mcp:'MCP',openapi:'OpenAPI'};
const TARGET={model:'Modell',skill:'Skill',tool:'Tool'};
function reviewer(){return me.is_approver||me.is_admin_reviewer;}
let me=null,items=[],current='mine',conns=[];
async function api(path,opts){
  opts=opts||{};
  const r=await fetch(P+'/api'+path,Object.assign({},opts,{headers:{'Content-Type':'application/json','Authorization':'Bearer '+token}}));
  const d=await r.json().catch(function(){return {};});
  if(!r.ok) throw new Error(typeof d.detail==='string'?d.detail:('HTTP '+r.status));
  return d;
}
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;}
function fmt(ts){return ts?new Date(ts*1000).toLocaleString('de-DE'):'';}
function msg(text,err){const m=document.getElementById('msg');m.textContent=text||'';m.className=err?'err':'ok';}
function audText(list){return (list||[]).map(function(a){return a.name+(a.type==='team'?' (Team)':'');}).join(', ');}
function statusNode(it){return el('span',STATUS[it.status]||it.status,'st-'+it.status);}
function kindText(it){return it.kind==='share'?('Freigabe '+(TARGET[it.target_type]||'')):KIND[it.kind]||it.kind;}

function tabs(){
  const t=[];
  if(me.enabled.knowledge)t.push(['knowledge','Wissensdatenbank']);
  if(me.enabled.share&&me.share_types.length)t.push(['share',(me.share_types.indexOf('skill')>=0?'Modell/Skill':'Modell')+' freigeben']);
  if(me.enabled.tool)t.push(['tool','Tool einreichen']);
  if(me.enabled.skill)t.push(['skill','Skill einreichen']);
  if(me.enabled.connector)t.push(['connectors','Konnektoren']);
  t.push(['mine','Meine Antr\\u00e4ge']);
  if(reviewer())t.push(['review','Zu pr\\u00fcfen']);
  const nav=document.getElementById('tabs');nav.textContent='';
  t.forEach(function(x){const b=el('button',x[1]);b.type='button';b.dataset.tab=x[0];b.onclick=function(){show(x[0]);};nav.appendChild(b);});
}
function show(name){
  current=name;msg('');
  document.querySelectorAll('section[data-tab]').forEach(function(s){s.hidden=s.dataset.tab!==name;});
  document.querySelectorAll('#tabs button').forEach(function(b){b.className=b.dataset.tab===name?'on':'';});
  if(name==='mine')loadMine();if(name==='review')loadPending();if(name==='share'||name==='skill')loadItems();if(name==='connectors')loadConnectors();
}
function audiencePickers(){
  document.querySelectorAll('[data-aud]').forEach(function(g){
    g.textContent='';
    if(!me.audiences.length){g.appendChild(el('span','Sie sind in keiner Gruppe und keinem Team.','muted'));return;}
    me.audiences.forEach(function(x){const l=el('label');const i=el('input');i.type='checkbox';i.value=x.type+':'+x.id;l.appendChild(i);l.appendChild(document.createTextNode(x.name+(x.type==='team'?' (Team)':'')));g.appendChild(l);});
  });
}
function picked(kind){return Array.prototype.map.call(document.querySelectorAll('[data-aud="'+kind+'"] input:checked'),function(i){const p=i.value.split(':');return {type:p[0],id:p.slice(1).join(':')};});}
function render(target,list,cols){
  target.textContent='';target.className='';
  if(!list.length){target.appendChild(el('p','Keine Eintr\\u00e4ge.','muted'));return;}
  const t=el('table'),h=el('tr');cols.forEach(function(c){h.appendChild(el('th',c[0]));});t.appendChild(h);
  list.forEach(function(it){const tr=el('tr');cols.forEach(function(c){const td=el('td');const v=c[1](it);if(v instanceof Node)td.appendChild(v);else td.textContent=v==null?'':v;tr.appendChild(td);});t.appendChild(tr);});
  target.appendChild(t);
}
function analysisNode(a){
  const w=el('div',null,'small');if(!a)return w;
  if(a.error)w.appendChild(el('div',a.error,'err'));
  if(a.has_tools_class)w.appendChild(el('div','Funktionen: '+(a.methods.join(', ')||'keine \\u00f6ffentlichen Methoden'),'ok'));
  if(a.frontmatter&&a.frontmatter.requirements)w.appendChild(el('div','requirements im Frontmatter: '+a.frontmatter.requirements+' \\u2013 Pakete m\\u00fcssen offline verf\\u00fcgbar sein.','warn'));
  if(a.imports&&a.imports.length)w.appendChild(el('div','Imports: '+a.imports.join(', '),'muted'));
  if(a.files){w.appendChild(el('div','Dateien ('+a.files.length+', davon '+a.scripts+' Skripte): '+a.files.map(function(f){return f.path+' ('+f.bytes+' B'+(f.binary?', bin\\u00e4r':'')+')';}).join(', '),'muted'));
    if(a.frontmatter&&a.frontmatter.name)w.appendChild(el('div','Frontmatter: '+a.frontmatter.name+(a.frontmatter.description?' \\u2013 '+a.frontmatter.description:''),'ok'));}
  if(a.flags&&a.flags.length){w.appendChild(el('div','Hinweise f\\u00fcr die Pr\\u00fcfung ('+a.flags.length+'):','warn'));const ul=el('ul');a.flags.forEach(function(f){ul.appendChild(el('li',(f.file?f.file+(f.line?':'+f.line:''):'Zeile '+f.line)+' \\u2013 '+f.text));});w.appendChild(ul);}
  else if(a.ok)w.appendChild(el('div','Nichts Auff\\u00e4lliges gefunden. Das ersetzt keine Pr\\u00fcfung.','muted'));
  return w;
}
function codeNode(content,title){
  const d=el('details');d.appendChild(el('summary',(title||'Code anzeigen')+' ('+((content||'').split('\\n').length)+' Zeilen)'));
  const lines=(content||'').split('\\n').map(function(l,i){return String(i+1).padStart(4,' ')+'  '+l;});
  d.appendChild(el('pre',lines.join('\\n'),'code'));return d;
}
function filesNode(files){
  const w=el('div');(files||[]).forEach(function(f){
    if(f.encoding==='base64'){w.appendChild(el('div',f.path+' \\u2013 Bin\\u00e4rdatei, nicht angezeigt','warn small'));return;}
    const d=codeNode(f.content,f.path);if(f.path==='SKILL.md')d.open=true;w.appendChild(d);});
  return w;
}
async function loadMine(){
  const d=await api('/requests?scope=mine');
  render(document.getElementById('mine'),d.items,[
    ['Art',kindText],
    ['Name',function(it){return it.name;}],
    ['Status',statusNode],
    ['Gruppen/Teams',function(it){return it.kind==='connector'&&it.personal?'nur ich':(audText(it.audience)||'\\u2013');}],
    ['Eingereicht',function(it){return fmt(it.created_at);}],
    ['Kommentar',function(it){return it.decision_comment||'';}],
    ['',function(it){
      if(it.status==='approved'&&it.kind==='knowledge'&&it.knowledge_id){const a=el('a','\\u00f6ffnen');a.href='/workspace/knowledge/'+encodeURIComponent(it.knowledge_id);return a;}
      if(it.status==='approved'&&(it.kind==='tool'||it.kind==='skill'||it.kind==='connector'))return el('span','im Chat verf\\u00fcgbar','muted');
      if(it.status==='pending'){const b=el('button','zur\\u00fcckziehen','sec');b.onclick=async function(){try{await api('/requests/'+it.id+'/withdraw',{method:'POST'});loadMine();}catch(e){msg(e.message,true);}};return b;}
      return '';}]
  ]);
}
async function loadPending(){
  const d=await api('/requests?scope=pending');const box=document.getElementById('pending');box.textContent='';box.className='';
  if(!d.items.length){box.appendChild(el('p','Nichts zu pr\\u00fcfen.','muted'));return;}
  let cmap={};if(me.enabled.connector&&d.items.some(function(it){return it.kind==='connector';})){
    try{(await api('/connectors')).items.forEach(function(c){cmap[c.key]=c;});}catch(e){}}
  d.items.forEach(function(it){
    const c=el('div',null,'card');
    const head=el('div');head.appendChild(el('span',kindText(it),'badge'));head.appendChild(el('strong',it.name));
    if(it.status==='failed')head.appendChild(el('span',' \\u2013 letzter Versuch fehlgeschlagen','err'));c.appendChild(head);
    c.appendChild(el('div','von '+(it.requester?it.requester.name+' <'+it.requester.email+'>':'?')+' am '+fmt(it.created_at),'muted small'));
    if(it.kind==='share')c.appendChild(el('div',(TARGET[it.target_type]||'')+'-ID: '+it.target_id,'small'));
    if(it.kind==='tool')c.appendChild(el('div','Tool-ID: '+it.target_id,'small'));
    if(it.kind==='skill')c.appendChild(el('div','Skill-ID: '+it.target_id+(it.source_skill_id?' \\u2013 Quelle: eigener Skill '+it.source_skill_id:' \\u2013 eingef\\u00fcgte SKILL.md'),'small'));
    if(it.description)c.appendChild(el('div',it.description,'small'));
    c.appendChild(el('div','Begr\\u00fcndung: '+it.justification,'small'));
    if(it.kind==='connector'){const cc=cmap[it.target_id];
      c.appendChild(el('div','Konnektor: '+it.target_id+(cc?' \\u00b7 Anmeldung: '+cc.auth_label+' \\u00b7 Zugriff bisher: '+accessText(cc.access):''),'small'));
      c.appendChild(el('div','Zugriff f\\u00fcr: '+(it.personal?'Antragsteller:in pers\\u00f6nlich':audText(it.audience)),'small'));
      if(cc&&cc.meta.data_class)c.appendChild(el('div','Datenklasse: '+cc.meta.data_class,'small'));
      c.appendChild(el('div','Freigeben erg\\u00e4nzt die Zugriffsrechte dieser Verbindung (Admin-Einstellungen \\u2192 Verbindungen). Es werden keine Zugangsdaten weitergegeben.','warn small'));}
    else c.appendChild(el('div','Gruppen/Teams: '+(audText(it.audience)||'\\u2013'),'small'));
    if(it.kind==='tool'){c.appendChild(analysisNode(it.analysis));c.appendChild(codeNode(it.content));
      c.appendChild(el('div','Freigeben installiert das Tool: Der Code wird dabei auf dem Server geladen und ausgef\\u00fchrt.','warn small'));}
    if(it.kind==='skill'){c.appendChild(analysisNode(it.analysis));c.appendChild(filesNode(it.files));
      c.appendChild(el('div','Freigeben ver\\u00f6ffentlicht diese Fassung f\\u00fcr die Zielgruppen. Der Skill wird dort automatisch angeboten.','warn small'));}
    const cm=el('textarea');cm.placeholder='Kommentar (optional)';cm.style.minHeight='40px';c.appendChild(cm);
    const ok=el('button','freigeben'),no=el('button','ablehnen','danger');no.style.marginLeft='6px';
    const act=function(path){return async function(){ok.disabled=no.disabled=true;try{await api('/requests/'+it.id+'/'+path,{method:'POST',body:JSON.stringify({comment:cm.value})});msg(path==='approve'?'Freigegeben.':'Abgelehnt.');loadPending();}catch(e){msg(e.message,true);ok.disabled=no.disabled=false;}};};
    ok.onclick=act('approve');no.onclick=act('reject');
    const p=el('p');p.appendChild(ok);p.appendChild(no);c.appendChild(p);box.appendChild(c);
  });
}
async function loadItems(){
  const d=await api('/my-items');items=d.items;const s=document.getElementById('sh-item');s.textContent='';
  document.getElementById('sh-title').textContent=(me.share_types.indexOf('skill')>=0?'Modell oder Skill':'Modell')+' freigeben';
  const shareable=items.filter(function(i){return i.shareable;});
  if(!shareable.length){const o=el('option','Keine eigenen freigebbaren Objekte vorhanden');o.value='';s.appendChild(o);}
  ['model','skill'].forEach(function(t){const g=el('optgroup');g.label=t==='model'?'Modelle':'Skills';
    shareable.filter(function(i){return i.type===t;}).forEach(function(i){const o=el('option',i.name);o.value=i.type+':'+i.id;g.appendChild(o);});
    if(g.children.length)s.appendChild(g);});
  showCurrent();
  const src=document.getElementById('sk-source');src.textContent='';
  const own=items.filter(function(i){return i.type==='skill';});
  own.forEach(function(i){const o=el('option',i.name+' ('+i.id+')');o.value=i.id;src.appendChild(o);});
  document.getElementById('sk-src-own').disabled=!own.length;
  if(!own.length){document.getElementById('sk-src-paste').checked=true;}
  skillMode();
}
function skillMode(){
  const own=document.getElementById('sk-src-own').checked;
  document.getElementById('sk-own-box').hidden=!own;document.getElementById('sk-paste-box').hidden=own;
  document.getElementById('sk-content').required=!own;
  if(own)prefillFromSource();
}
function prefillFromSource(){
  const id=val('sk-source');const it=items.find(function(i){return i.type==='skill'&&i.id===id;});if(!it)return;
  document.getElementById('sk-id').value=it.id+'-freigabe';document.getElementById('sk-name').value=it.name+' (freigegeben)';
}
function skillBody(){
  const own=document.getElementById('sk-src-own').checked;
  return own?{source_skill_id:val('sk-source')}:{content:document.getElementById('sk-content').value};
}
document.getElementById('sk-src-own').addEventListener('change',skillMode);
document.getElementById('sk-src-paste').addEventListener('change',skillMode);
document.getElementById('sk-source').addEventListener('change',prefillFromSource);
function showCurrent(){
  const v=document.getElementById('sh-item').value;const it=items.find(function(i){return i.type+':'+i.id===v;});
  document.getElementById('sh-current').textContent=it?('Aktuell freigegeben f\\u00fcr: '+(it.public?'alle':(audText(it.audience)||'niemanden (privat)'))):'';
}
document.getElementById('sh-item').addEventListener('change',showCurrent);
function accessText(a){
  if(a.public)return 'alle';if(a.admins_only)return 'nur Admins';
  const p=[];if(a.groups.length)p.push('Gruppen: '+a.groups.join(', '));if(a.persons)p.push(a.persons+(a.persons===1?' Einzelperson':' Einzelpersonen'));
  return p.join(' \\u00b7 ');
}
function kv(dl,k,v){if(v==null||v==='')return;dl.appendChild(el('dt',k));const dd=el('dd');if(v instanceof Node)dd.appendChild(v);else dd.textContent=v;dl.appendChild(dd);}
async function loadConnectors(){
  const box=document.getElementById('cn-list');
  try{const d=await api('/connectors');conns=d.items;
    if(!d.persistent)msg('Hinweis: ENABLE_PERSISTENT_CONFIG ist aus \\u2013 Zugriffsantr\\u00e4ge k\\u00f6nnen nicht gespeichert werden.',true);
    renderConnectors();}catch(e){box.textContent=e.message;box.className='err';}
}
function renderConnectors(){
  const box=document.getElementById('cn-list');box.textContent='';box.className='';
  const q=val('cn-q').toLowerCase(),onlyMine=document.getElementById('cn-mine').checked,onlyModels=document.getElementById('cn-models').checked;
  const list=conns.filter(function(c){
    if(onlyMine&&!c.my_access)return false;if(onlyModels&&!c.models.length&&!c.hidden_models)return false;
    if(!q)return true;
    return [c.name,c.description,c.key].concat(c.models.map(function(m){return m.name;})).join(' ').toLowerCase().indexOf(q)>=0;});
  box.appendChild(el('p',list.length+' von '+conns.length+' Konnektoren','muted small'));
  list.forEach(function(c){box.appendChild(connectorCard(c));});
}
function connectorCard(c){
  const card=el('div',null,'card');const head=el('div');
  head.appendChild(el('span',CTYPE[c.type]||c.type,'badge'));head.appendChild(el('strong',c.name));
  if(!c.enabled)head.appendChild(el('span','deaktiviert','chip muted'));
  else if(c.my_access)head.appendChild(el('span','nutzbar','chip ok'));
  else if(c.pending)head.appendChild(el('span','Antrag offen','chip warn'));
  else head.appendChild(el('span','kein Zugriff','chip muted'));
  card.appendChild(head);
  if(c.description)card.appendChild(el('div',c.description,'small'));
  const dl=el('dl',null,'kv small');
  kv(dl,'Anmeldung',c.auth_label+(c.personal_login?' \\u2013 beim ersten Aufruf meldet man sich selbst beim Dienst an':''));
  kv(dl,'Zugriff',accessText(c.access));
  let models=c.models.map(function(m){return m.name+(m.base?' (Basismodell)':'');}).join(', ');
  if(c.hidden_models)models+=(models?' + ':'')+c.hidden_models+' weitere ohne Ihren Zugriff';
  kv(dl,'In Modellen',models||'in keinem Modell hinterlegt \\u2013 bei Zugriff im Chat \\u00fcber das Werkzeug-Men\\u00fc zuschaltbar');
  kv(dl,'Anbindung',c.meta.route_label);kv(dl,'Verantwortlich',c.meta.owner);kv(dl,'Datenklasse',c.meta.data_class);kv(dl,'Hinweise',c.meta.notes);
  if(c.url!==undefined){kv(dl,'URL (nur Admins)',c.url+(c.path?' \\u00b7 '+c.path:''));kv(dl,'Katalog-Schl\\u00fcssel',c.key);
    if(c.meta.hidden)kv(dl,'Sichtbarkeit','im Katalog nur f\\u00fcr Personen mit Zugriff sichtbar');}
  card.appendChild(dl);
  if(!c.my_access&&c.enabled&&c.models.length)card.appendChild(el('div','In den genannten Modellen wird dieser Konnektor ohne Zugriff stillschweigend \\u00fcbersprungen.','warn small'));
  if(c.pending)card.appendChild(el('div','Ihr Antrag l\\u00e4uft. Den Stand sehen Sie unter \\u201eMeine Antr\\u00e4ge\\u201c.','muted small'));
  else if(c.requestable)card.appendChild(requestForm(c));
  else if(!c.my_access&&c.not_requestable_reason)card.appendChild(el('div',c.not_requestable_reason,'muted small'));
  if(me.is_admin_reviewer)card.appendChild(metaForm(c));
  return card;
}
function requestForm(c){
  const groups=me.audiences.filter(function(a){return a.type==='group';});
  if(c.my_access&&!groups.length)return el('span');
  const d=el('details',null,'req');d.appendChild(el('summary',c.my_access?'F\\u00fcr eine Gruppe beantragen':'Zugriff beantragen'));
  const f=el('form');const name='cn-for-'+c.key;
  const opt=function(value,text,checked){const l=el('label');l.style.fontWeight='400';const i=el('input');i.type='radio';i.name=name;i.value=value;i.checked=checked;l.appendChild(i);l.appendChild(document.createTextNode(' '+text));return l;};
  const gbox=el('div',null,'groups');
  groups.forEach(function(g){const l=el('label');const i=el('input');i.type='checkbox';i.value=g.id;l.appendChild(i);l.appendChild(document.createTextNode(g.name));gbox.appendChild(l);});
  if(!c.my_access)f.appendChild(opt('me','f\\u00fcr mich',true));
  if(groups.length){f.appendChild(opt('groups','f\\u00fcr Gruppen, in denen ich Mitglied bin',c.my_access));f.appendChild(gbox);}
  gbox.hidden=!c.my_access;
  f.addEventListener('change',function(){const r=f.querySelector('input[type=radio]:checked');gbox.hidden=!r||r.value!=='groups';});
  f.appendChild(el('label','Begr\\u00fcndung'));const j=el('textarea');j.required=true;j.placeholder='Wof\\u00fcr wird der Konnektor ben\\u00f6tigt?';f.appendChild(j);
  const b=el('button','Antrag stellen');b.type='submit';const p=el('p');p.appendChild(b);f.appendChild(p);
  f.addEventListener('submit',async function(ev){ev.preventDefault();
    const r=f.querySelector('input[type=radio]:checked');const forGroups=r&&r.value==='groups';
    const aud=forGroups?Array.prototype.map.call(gbox.querySelectorAll('input:checked'),function(i){return {type:'group',id:i.value};}):[];
    if(forGroups&&!aud.length){msg('Bitte mindestens eine Gruppe w\\u00e4hlen.',true);return;}
    b.disabled=true;
    try{await api('/requests',{method:'POST',body:JSON.stringify({kind:'connector',connector_key:c.key,justification:j.value,audience:aud})});
      msg('Antrag eingereicht.');loadConnectors();}catch(e){msg(e.message,true);b.disabled=false;}});
  d.appendChild(f);return d;
}
function metaForm(c){
  const d=el('details',null,'req');d.appendChild(el('summary','Katalogangaben bearbeiten (Admin)'));
  const f=el('form');const m=c.meta;
  const field=function(label,node){f.appendChild(el('label',label));f.appendChild(node);return node;};
  const route=el('select');[['','\\u2013'],['direct','direkt'],['litellm','\\u00fcber LiteLLM'],['other','sonstige']].forEach(function(o){const x=el('option',o[1]);x.value=o[0];x.selected=(m.route||'')===o[0];route.appendChild(x);});
  field('Anbindung',route);
  const inp=function(v){const i=el('input');i.type='text';i.value=v||'';return i;};
  const owner=field('Verantwortlich',inp(m.owner)),dc=field('Datenklasse',inp(m.data_class));
  const notes=field('Hinweise f\\u00fcr Nutzende',el('textarea'));notes.value=m.notes||'';
  const chk=function(text,v){const l=el('label');l.style.fontWeight='400';const i=el('input');i.type='checkbox';i.checked=v;l.appendChild(i);l.appendChild(document.createTextNode(' '+text));f.appendChild(l);return i;};
  const req=chk('Zugriffsantr\\u00e4ge erlauben',m.requestable!==false),hid=chk('im Katalog verbergen (nur f\\u00fcr Personen mit Zugriff sichtbar)',!!m.hidden);
  const b=el('button','Speichern');b.type='submit';const p=el('p');p.appendChild(b);f.appendChild(p);
  f.addEventListener('submit',async function(ev){ev.preventDefault();b.disabled=true;
    try{await api('/connectors/meta',{method:'PUT',body:JSON.stringify({key:c.key,route:route.value,owner:owner.value,data_class:dc.value,notes:notes.value,requestable:req.checked,hidden:hid.checked})});
      msg('Katalogangaben gespeichert.');loadConnectors();}catch(e){msg(e.message,true);b.disabled=false;}});
  d.appendChild(f);return d;
}
['cn-q','cn-mine','cn-models'].forEach(function(id){document.getElementById(id).addEventListener('input',renderConnectors);document.getElementById(id).addEventListener('change',renderConnectors);});
async function submit(body,form){try{await api('/requests',{method:'POST',body:JSON.stringify(body)});form.reset();msg('Antrag eingereicht.');return true;}catch(e){msg(e.message,true);return false;}}
document.getElementById('f-knowledge').addEventListener('submit',function(ev){ev.preventDefault();
  submit({kind:'knowledge',name:val('kb-name'),description:val('kb-desc'),justification:val('kb-just'),audience:picked('knowledge')},ev.target);});
document.getElementById('f-share').addEventListener('submit',function(ev){ev.preventDefault();
  const p=val('sh-item').split(':');submit({kind:'share',target_type:p[0],target_id:p.slice(1).join(':'),justification:val('sh-just'),audience:picked('share')},ev.target).then(loadItems);});
document.getElementById('f-tool').addEventListener('submit',function(ev){ev.preventDefault();
  submit({kind:'tool',tool_id:val('tl-id'),name:val('tl-name'),description:val('tl-desc'),justification:val('tl-just'),content:document.getElementById('tl-code').value,audience:picked('tool')},ev.target)
  .then(function(ok){if(ok)document.getElementById('tl-analysis').textContent='';});});
document.getElementById('tl-check').addEventListener('click',async function(){
  const box=document.getElementById('tl-analysis');box.textContent='pr\\u00fcfe\\u2026';
  try{const a=await api('/tools/analyze',{method:'POST',body:JSON.stringify({content:document.getElementById('tl-code').value})});box.textContent='';box.appendChild(analysisNode(a));}
  catch(e){box.textContent=e.message;box.className='err small';}});
document.getElementById('f-skill').addEventListener('submit',function(ev){ev.preventDefault();
  submit(Object.assign({kind:'skill',skill_id:val('sk-id'),name:val('sk-name'),description:val('sk-desc'),justification:val('sk-just'),audience:picked('skill')},skillBody()),ev.target)
  .then(function(ok){if(ok){document.getElementById('sk-analysis').textContent='';loadItems();}});});
document.getElementById('sk-check').addEventListener('click',async function(){
  const box=document.getElementById('sk-analysis');box.textContent='pr\\u00fcfe\\u2026';box.className='small';
  try{const a=await api('/skills/analyze',{method:'POST',body:JSON.stringify(skillBody())});box.textContent='';box.appendChild(analysisNode(a));}
  catch(e){box.textContent=e.message;box.className='err small';}});
function val(id){return document.getElementById(id).value;}
(async function(){
  if(!token){location.href='/';return;}
  try{me=await api('/me');tabs();audiencePickers();
    const first=me.enabled.knowledge?'knowledge':(me.enabled.share&&me.share_types.length)?'share':me.enabled.tool?'tool':me.enabled.skill?'skill':'mine';
    show(location.hash==='#review'&&reviewer()?'review':first);
  }catch(e){msg(e.message,true);}
})();
})();
</script></body></html>
"""
