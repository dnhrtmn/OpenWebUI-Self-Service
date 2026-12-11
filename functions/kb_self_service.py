"""
title: KB Self-Service – Antrag & Freigabe
author: dnhrtmn
version: 0.3.1
required_open_webui_version: 0.13.0
description: Self-Service für Wissensdatenbanken mit Freigabeschritt. Event-Function nach dem Prune-Muster (Classic298) – eigene Seite /kb-antrag, Freigabe durch eine Approver-Gruppe, Anlage über interne Open-WebUI-Funktionen, Guard für den nativen Create-Endpunkt. Nur Open WebUI, keine externen Dienste.
"""

# ---------------------------------------------------------------------------
# Aufbau
#   1. Persistenz: eigene Tabelle kb_selfservice_request in der Open-WebUI-DB
#   2. Fachlogik: Antrag anlegen, freigeben, ablehnen, zurückziehen
#   3. Benachrichtigung: ausschließlich Open-WebUI-Inbox (system.announcement),
#      keine externen Dienste
#   4. Routen: Seite + JSON-API unter route_prefix, Guard auf
#      POST /api/v1/knowledge/create
#   5. Event-Handler: Routen bei system.startup.completed bzw. beim
#      Aktivieren der Function mounten
#
# Gegen den Quellcode von Open WebUI v0.13.0 und v0.14.0 geprüft (Signaturen,
# Event-Namen, Rechte), nicht gegen eine laufende Instanz. Vor Produktivnahme
# auf dem Dev-System testen. Ab 0.14 werden auch Teams als Zielgruppe angeboten.
# Dokumentation: docs/ im Repository OpenWebUI-Self-Service.
# ---------------------------------------------------------------------------

import asyncio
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

log = logging.getLogger("kb_self_service")
log.setLevel(logging.INFO)

SOURCE = "kb_self_service"
ROUTE_MARK = "_kbss_route"
CACHE_TTL = 15  # Sekunden; Valves/Aktiv-Status werden pro Replica aus der DB gelesen
RESERVED_PREFIXES = {"api", "static", "ws", "oauth", "cache", "assets", "_app", "workspace", "admin", "c", "s"}
OPEN_STATES = ("pending", "failed")
VERIFIED_ROLES = ("user", "admin")  # = VERIFIED_USER_ROLES in 0.13/0.14

_STATE: dict = {"function_id": None, "mounted": False, "prefix": None, "cache": {}, "table_ready": False}
_FALLBACK_ID = re.sub(r"^function_(.+?)(_[0-9a-f]{32})?$", r"\1", __name__)

# ===========================================================================
# 1. Persistenz
# ===========================================================================
_META = MetaData(schema=DATABASE_SCHEMA)  # eigenes MetaData: nicht in Open WebUIs Alembic-Base
T = Table(
    "kb_selfservice_request",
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
)


async def _ensure_table() -> None:
    if _STATE["table_ready"]:
        return
    from open_webui.internal.db import engine  # sync engine, nur für DDL

    def _create():
        try:
            _META.create_all(engine, checkfirst=True)
        except Exception as e:  # zwei Replicas starten gleichzeitig
            log.info("kb-self-service: create_all übersprungen: %s", e)

    await asyncio.to_thread(_create)
    _STATE["table_ready"] = True


def _row(r) -> Optional[dict]:
    return dict(r._mapping) if r is not None else None


async def _get(req_id: str) -> Optional[dict]:
    async with get_async_db_context() as db:
        return _row((await db.execute(select(T).where(T.c.id == req_id))).first())


async def _list(*where, limit: int = 200) -> list[dict]:
    async with get_async_db_context() as db:
        rows = (await db.execute(select(T).where(*where).order_by(T.c.created_at.desc()).limit(limit))).all()
        return [_row(r) for r in rows]


async def _count_open(user_id: str) -> int:
    async with get_async_db_context() as db:
        stmt = select(func.count()).select_from(T).where(T.c.user_id == user_id, T.c.status == "pending")
        return int((await db.execute(stmt)).scalar() or 0)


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
        return "/kb-antrag"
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


async def _is_approver(user, v: dict) -> bool:
    if user.role == "admin" and v["admins_can_approve"]:
        return True
    ids = set(_csv(v["approver_group_ids"]))
    if not ids:
        return False
    groups = await Groups.get_groups_by_member_id(user.id, include_inherited=True)
    return any(g.id in ids for g in groups)


async def _approver_user_ids(v: dict) -> set[str]:
    ids: set[str] = set()
    for gid in _csv(v["approver_group_ids"]):
        try:
            ids.update(await Groups.get_group_user_ids_by_id(gid))
        except Exception:
            log.warning("kb-self-service: Approver-Gruppe %s nicht lesbar", gid)
    return ids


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
            log.debug("kb-self-service: Teams nicht lesbar: %s", e)
    return out


async def _audience_names() -> dict[tuple, str]:
    names = {("group", g.id): g.name for g in await Groups.get_all_groups()}
    if Teams is not None:
        try:
            names.update({("team", t.id): t.name for t in await Teams.get_all_teams()})
        except Exception as e:
            log.debug("kb-self-service: Teams nicht lesbar: %s", e)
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
    # Eigentümer:in hat immer Zugriff; Gruppen/Teams erhalten Lesezugriff.
    return [{"principal_type": a["type"], "principal_id": a["id"], "permission": "read"} for a in audience]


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
                "request_id": rec.get("id"),
                "kb_name": rec.get("name"),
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


# ===========================================================================
# 3. Benachrichtigung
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
        log.warning("kb-self-service: Inbox-Benachrichtigung fehlgeschlagen: %s", e)




# ===========================================================================
# 4. Fachlogik
# ===========================================================================
async def _create_request(
    request: Request,
    user,
    *,
    name: str,
    description: str,
    justification: str,
    audience: list,
    source: str,
    v: dict,
) -> dict:
    name = (name or "").strip()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="Name fehlt.")
    if await _count_open(user.id) >= int(v["max_open_requests_per_user"]):
        raise HTTPException(status_code=429, detail="Zu viele offene Anträge. Bitte Entscheidung abwarten.")
    allowed = {(a["type"], a["id"]) for a in await _user_audiences(user)}
    audience = _clean_audience(audience, allowed)

    rec = {
        "id": str(uuid.uuid4()),
        "user_id": user.id,
        "name": name,
        "description": (description or "").strip()[:2000],
        "justification": (justification or "").strip()[:2000],
        "audience": audience,
        "status": "pending",
        "source": source,
        "created_at": _now(),
    }
    await _insert(rec)
    _audit("submitted", rec, user)
    await _inbox(
        await _approver_user_ids(v),
        f"Neuer Antrag auf Wissensdatenbank „{name}“ von {user.name}. Freigabe unter {_STATE['prefix']}",
        f"kbss:{rec['id']}:submitted",
        v,
    )
    return rec


async def _approve(request: Request, approver, req_id: str, comment: str, audience: Optional[list], v: dict):
    from open_webui.routers.knowledge import embed_knowledge_base_metadata

    current = await _get(req_id)
    if current is None:
        raise HTTPException(status_code=404, detail="Antrag nicht gefunden.")
    if current["user_id"] == approver.id and not v["allow_self_approval"]:
        raise HTTPException(status_code=403, detail="Vier-Augen-Prinzip: eigener Antrag kann nicht freigegeben werden.")

    final_audience = current["audience"]
    if audience is not None:  # Approver darf Zielgruppen anpassen (alle existierenden Gruppen/Teams)
        final_audience = _clean_audience(audience, set(await _audience_names()))

    claimed = await _transition(
        req_id,
        OPEN_STATES,
        {
            "status": "approving",
            "decided_by": approver.id,
            "decided_at": _now(),
            "decision_comment": (comment or "")[:2000],
            "audience": final_audience,
        },
    )
    if claimed is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")

    try:
        kb = await Knowledges.insert_new_knowledge(
            claimed["user_id"],  # Antragsteller:in wird Eigentümer:in
            KnowledgeForm(
                name=claimed["name"],
                description=claimed["description"],
                access_grants=_grants(final_audience),
            ),
        )
        if kb is None:
            raise RuntimeError("insert_new_knowledge lieferte None")
    except Exception as e:
        failed = await _transition(req_id, ("approving",), {"status": "failed"})
        _audit("failed", failed or claimed, approver)
        log.exception("kb-self-service: Anlage fehlgeschlagen: %s", e)
        raise HTTPException(status_code=500, detail="Anlage fehlgeschlagen, Antrag steht auf 'Fehler' und kann erneut freigegeben werden.")

    done = await _transition(req_id, ("approving",), {"status": "approved", "knowledge_id": kb.id})
    _audit("approved", done, approver)

    # Seiteneffekte wie im nativen Endpunkt, best effort
    try:
        await embed_knowledge_base_metadata(request, kb.id, kb.name, kb.description)
    except Exception as e:
        log.warning("kb-self-service: KB-Metadaten-Embedding fehlgeschlagen: %s", e)
    try:
        await publish_event(
            request,
            EVENTS.KNOWLEDGE_CREATED,
            actor=approver,
            subject_id=kb.id,
            source=SOURCE,
            data={"name": kb.name, "owner_id": claimed["user_id"], "request_id": req_id},
        )
    except Exception as e:
        log.warning("kb-self-service: knowledge.created nicht publiziert: %s", e)

    if v["maintainer_group_id"]:
        try:  # Pflege in der nativen UI braucht workspace.knowledge
            await Groups.add_users_to_group(v["maintainer_group_id"], [claimed["user_id"]])
        except Exception as e:
            log.warning("kb-self-service: Aufnahme in Pflege-Gruppe fehlgeschlagen: %s", e)

    await _inbox(
        {claimed["user_id"]},
        f"Ihre Wissensdatenbank „{kb.name}“ wurde freigegeben und angelegt: /workspace/knowledge/{kb.id}",
        f"kbss:{req_id}:approved",
        v,
    )
    return done


async def _reject(request: Request, approver, req_id: str, comment: str, v: dict):
    done = await _transition(
        req_id,
        OPEN_STATES,
        {"status": "rejected", "decided_by": approver.id, "decided_at": _now(), "decision_comment": (comment or "")[:2000]},
    )
    if done is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
    _audit("rejected", done, approver)
    await _inbox(
        {done["user_id"]},
        f"Ihr Antrag „{done['name']}“ wurde abgelehnt. {('Begründung: ' + comment) if comment else ''}",
        f"kbss:{req_id}:rejected",
        v,
    )
    return done


# ===========================================================================
# 5. Routen
# ===========================================================================
class AudienceRef(BaseModel):
    type: Literal["group", "team"]
    id: str


class RequestBody(BaseModel):
    name: str = Field(max_length=120)
    description: str = Field(default="", max_length=2000)
    justification: str = Field(max_length=2000)
    audience: list[AudienceRef] = Field(default_factory=list)


class DecisionBody(BaseModel):
    comment: str = Field(default="", max_length=2000)
    audience: Optional[list[AudienceRef]] = None


async def _active_user(user=Depends(get_verified_user)):
    # Routen überleben Deaktivieren/Löschen bis zum Neustart -> bei jedem Aufruf prüfen.
    _, active = await _settings()
    if not active:
        raise HTTPException(status_code=404)
    return user


def _public(rec: dict, names: dict[tuple, str], users: dict[str, dict]) -> dict:
    out = {k: rec.get(k) for k in ("id", "name", "description", "justification", "status", "source",
                                    "decision_comment", "knowledge_id", "created_at", "decided_at")}
    out["audience"] = [
        {**a, "name": names.get((a["type"], a["id"]), a["id"])} for a in rec.get("audience") or []
    ]
    out["requester"] = users.get(rec["user_id"])
    out["decided_by"] = users.get(rec.get("decided_by")) if rec.get("decided_by") else None
    return out


async def _users_map(ids: set[str]) -> dict[str, dict]:
    out = {}
    for uid in ids:
        u = await Users.get_user_by_id(uid)
        if u:
            out[uid] = {"id": u.id, "name": u.name, "email": u.email}
    return out


def _mount(app, prefix: str) -> None:
    # Eigene, veraltete Routen entfernen (In-place-Code-Update), dann neu mounten.
    app.router.routes[:] = [r for r in app.router.routes if not getattr(r, ROUTE_MARK, False)]
    router = APIRouter()

    # ---- Seite: Session-Prüfung, bevor HTML ausgeliefert wird ----
    @router.get(prefix, include_in_schema=False)
    async def page(
        request: Request,
        response: Response,
        background_tasks: BackgroundTasks,
        auth_token=Depends(bearer_security),
    ):
        try:
            user = await get_current_user(request, response, background_tasks, auth_token)
        except Exception:
            user = None
        _, active = await _settings()
        if user is None or user.role not in VERIFIED_ROLES or not active:
            return RedirectResponse(url="/", status_code=302)
        return HTMLResponse(_PAGE_HTML.replace("__PREFIX__", prefix), headers={"Cache-Control": "no-store"})

    @router.get(f"{prefix}/api/me", include_in_schema=False)
    async def me(user=Depends(_active_user)):
        v, _ = await _settings()
        return {
            "is_approver": await _is_approver(user, v),
            "audiences": await _user_audiences(user),
            "max_open": v["max_open_requests_per_user"],
        }

    @router.get(f"{prefix}/api/requests", include_in_schema=False)
    async def list_requests(scope: str = "mine", user=Depends(_active_user)):
        v, _ = await _settings()
        if scope == "pending":
            if not await _is_approver(user, v):
                raise HTTPException(status_code=403)
            rows = await _list(T.c.status.in_(OPEN_STATES))
        else:
            rows = await _list(T.c.user_id == user.id)
        names = await _audience_names()
        users = await _users_map({r["user_id"] for r in rows} | {r["decided_by"] for r in rows if r["decided_by"]})
        return {"items": [_public(r, names, users) for r in rows]}

    @router.post(f"{prefix}/api/requests", include_in_schema=False)
    async def create(request: Request, body: RequestBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        if not body.justification.strip():
            raise HTTPException(status_code=400, detail="Begründung fehlt.")
        rec = await _create_request(
            request, user, name=body.name, description=body.description,
            justification=body.justification, audience=body.audience, source="portal", v=v,
        )
        return {"ok": True, "id": rec["id"]}

    @router.post(f"{prefix}/api/requests/{{req_id}}/approve", include_in_schema=False)
    async def approve(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        if not await _is_approver(user, v):
            raise HTTPException(status_code=403)
        done = await _approve(request, user, req_id, body.comment, body.audience, v)
        return {"ok": True, "knowledge_id": done["knowledge_id"]}

    @router.post(f"{prefix}/api/requests/{{req_id}}/reject", include_in_schema=False)
    async def reject(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_bearer(request)
        v, _ = await _settings()
        if not await _is_approver(user, v):
            raise HTTPException(status_code=403)
        await _reject(request, user, req_id, body.comment, v)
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

    # ---- Guard: nativer Create-Endpunkt ----
    from open_webui.routers import knowledge as core_knowledge

    @router.post("/api/v1/knowledge/create", include_in_schema=False)
    async def guarded_create(request: Request, form_data: KnowledgeForm, user=Depends(get_verified_user)):
        v, active = await _settings()
        # Admins immer durchlassen (unabhängig von admins_can_approve), ebenso Approver.
        if not active or not v["guard_native_create"] or user.role == "admin" or await _is_approver(user, v):
            return await core_knowledge.create_new_knowledge(request=request, form_data=form_data, user=user)
        if v["guard_mode"] == "capture":
            requested = [{"type": g.get("principal_type"), "id": g.get("principal_id")}
                         for g in (form_data.access_grants or [])
                         if g.get("principal_type") in ("group", "team")]
            rec = await _create_request(
                request, user, name=form_data.name, description=form_data.description,
                justification="(über den nativen Dialog eingereicht)", audience=requested,
                source="native", v=v,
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
        log.warning("kb-self-service: Core-Handler create_new_knowledge nicht gefunden – Upgrade prüfen!")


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
    log.info("kb-self-service bereit unter %s (guard=%s/%s)", prefix, valves["guard_native_create"], valves["guard_mode"])


# ===========================================================================
# 6. Event-Function
# ===========================================================================
class Event:
    class Valves(BaseModel):
        route_prefix: str = Field(default="/kb-antrag", description="Pfad der Self-Service-Seite. Änderung erfordert Neustart.")
        approver_group_ids: str = Field(default="", description="Kommagetrennte Gruppen-IDs, deren Mitglieder Anträge freigeben (und nativ anlegen) dürfen.")
        admins_can_approve: bool = Field(default=True, description="Admins dürfen freigeben.")
        allow_self_approval: bool = Field(default=False, description="Aus = Vier-Augen-Prinzip.")
        maintainer_group_id: str = Field(default="", description="Optional: Gruppe mit workspace.knowledge (ohne Sharing-Rechte), in die Antragsteller:innen bei Freigabe aufgenommen werden.")
        guard_native_create: bool = Field(default=True, description="POST /api/v1/knowledge/create für Nicht-Approver abfangen.")
        guard_mode: Literal["capture", "block"] = Field(default="capture", description="capture = nativen Dialog als Antrag übernehmen; block = auf die Antragsseite verweisen.")
        max_open_requests_per_user: int = Field(default=3, description="Max. offene Anträge pro Person.")
        notify_inbox: bool = Field(default=True, description="Inbox-Benachrichtigungen an Approver und Antragsteller:innen (benötigt aktivierte Notifications in Open WebUI).")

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
        # 0.13.x: function.enable_started; Docs/0.14: function.enabling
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
<title>Wissensdatenbank beantragen</title>
<style>
:root{color-scheme:light dark;--bg:#fff;--fg:#111;--mut:#666;--card:#f6f6f7;--bd:#ddd;--acc:#2563eb;--ok:#15803d;--err:#b91c1c}
@media (prefers-color-scheme:dark){:root{--bg:#111;--fg:#eee;--mut:#9a9a9a;--card:#1b1b1d;--bd:#333}}
body{margin:0;font:14px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}
main{max-width:980px;margin:0 auto;padding:24px}
section{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px 18px;margin:16px 0}
label{display:block;margin:10px 0 4px;font-weight:600}
input[type=text],textarea{width:100%;box-sizing:border-box;padding:8px;border:1px solid var(--bd);border-radius:6px;background:var(--bg);color:var(--fg);font:inherit}
textarea{min-height:64px}
button{padding:6px 12px;border:0;border-radius:6px;background:var(--acc);color:#fff;font:inherit;cursor:pointer}
button.sec{background:transparent;color:var(--fg);border:1px solid var(--bd)}
button.danger{background:var(--err)}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--bd);vertical-align:top}
.muted{color:var(--mut)}.st-approved{color:var(--ok);font-weight:600}.st-rejected,.st-failed{color:var(--err);font-weight:600}
.groups label{display:inline-flex;gap:6px;font-weight:400;margin-right:14px}
.small{font-size:12px}
</style></head><body><main>
<p><a href="/">&larr; zur&uuml;ck zu Open WebUI</a></p>
<h1>Wissensdatenbank beantragen</h1>
<p class="muted">Nach der Freigabe wird die Wissensdatenbank automatisch angelegt. Sie werden Eigent&uuml;mer:in und k&ouml;nnen Dokumente hochladen.</p>
<section><form id="f">
<label for="name">Name *</label><input id="name" type="text" maxlength="120" required>
<label for="desc">Beschreibung (wof&uuml;r wird die Wissensdatenbank im Chat genutzt?)</label><textarea id="desc" maxlength="2000"></textarea>
<label for="just">Begr&uuml;ndung / Zweck *</label><textarea id="just" maxlength="2000" required></textarea>
<label>Lesezugriff f&uuml;r Gruppen / Teams</label><div id="groups" class="groups muted">l&auml;dt&hellip;</div>
<p><button type="submit">Antrag einreichen</button> <span id="msg"></span></p>
</form></section>
<section><h2>Meine Antr&auml;ge</h2><div id="mine" class="muted">l&auml;dt&hellip;</div></section>
<section id="appr" hidden><h2>Offene Antr&auml;ge</h2><div id="pending" class="muted">l&auml;dt&hellip;</div></section>
</main><script>
(function(){
const P='__PREFIX__';
const token=localStorage.getItem('token');
const STATUS={pending:'offen',approving:'in Bearbeitung',approved:'freigegeben',rejected:'abgelehnt',failed:'Fehler',withdrawn:'zur\\u00fcckgezogen'};
async function api(path,opts){
  opts=opts||{};
  const r=await fetch(P+'/api'+path,Object.assign({},opts,{headers:{'Content-Type':'application/json','Authorization':'Bearer '+token}}));
  const d=await r.json().catch(function(){return {};});
  if(!r.ok) throw new Error(d.detail||('HTTP '+r.status));
  return d;
}
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;}
function fmt(ts){return ts?new Date(ts*1000).toLocaleString('de-DE'):'';}
function render(target,items,cols){
  target.textContent='';target.className='';
  if(!items.length){target.appendChild(el('p','Keine Eintr\\u00e4ge.','muted'));return;}
  const t=el('table'),h=el('tr');cols.forEach(function(c){h.appendChild(el('th',c[0]));});t.appendChild(h);
  items.forEach(function(it){const tr=el('tr');cols.forEach(function(c){const td=el('td');const v=c[1](it);if(v instanceof Node)td.appendChild(v);else td.textContent=v==null?'':v;tr.appendChild(td);});t.appendChild(tr);});
  target.appendChild(t);
}
function groupsText(it){return (it.audience||[]).map(function(a){return a.name+(a.type==='team'?' (Team)':'');}).join(', ')||'nur Eigent\\u00fcmer:in';}
function statusNode(it){return el('span',STATUS[it.status]||it.status,'st-'+it.status);}
async function loadMine(){
  const d=await api('/requests?scope=mine');
  render(document.getElementById('mine'),d.items,[
    ['Name',function(it){return it.name;}],
    ['Status',statusNode],
    ['Gruppen',groupsText],
    ['Eingereicht',function(it){return fmt(it.created_at);}],
    ['Kommentar',function(it){return it.decision_comment||'';}],
    ['',function(it){
      if(it.status==='approved'&&it.knowledge_id){const a=el('a','\\u00f6ffnen');a.href='/workspace/knowledge/'+encodeURIComponent(it.knowledge_id);return a;}
      if(it.status==='pending'){const b=el('button','zur\\u00fcckziehen','sec');b.onclick=async function(){try{await api('/requests/'+it.id+'/withdraw',{method:'POST'});await loadMine();}catch(e){alertMsg(e.message,true);}};return b;}
      return '';}]
  ]);
}
async function loadPending(){
  const d=await api('/requests?scope=pending');
  render(document.getElementById('pending'),d.items,[
    ['Antragsteller:in',function(it){return it.requester?(it.requester.name+' <'+it.requester.email+'>'):'';}],
    ['Antrag',function(it){const w=el('div');w.appendChild(el('strong',it.name));w.appendChild(el('div',it.description,'small'));w.appendChild(el('div','Begr\\u00fcndung: '+it.justification,'small muted'));if(it.status==='failed')w.appendChild(el('div','Letzter Versuch fehlgeschlagen','st-failed small'));return w;}],
    ['Gruppen',groupsText],
    ['Eingereicht',function(it){return fmt(it.created_at);}],
    ['Entscheidung',function(it){
      const w=el('div');const c=el('textarea');c.placeholder='Kommentar (optional)';c.style.minHeight='40px';w.appendChild(c);
      const ok=el('button','freigeben');const no=el('button','ablehnen','danger');no.style.marginLeft='6px';
      ok.onclick=async function(){ok.disabled=no.disabled=true;try{await api('/requests/'+it.id+'/approve',{method:'POST',body:JSON.stringify({comment:c.value})});await refresh();}catch(e){alertMsg(e.message,true);ok.disabled=no.disabled=false;}};
      no.onclick=async function(){ok.disabled=no.disabled=true;try{await api('/requests/'+it.id+'/reject',{method:'POST',body:JSON.stringify({comment:c.value})});await refresh();}catch(e){alertMsg(e.message,true);ok.disabled=no.disabled=false;}};
      w.appendChild(ok);w.appendChild(no);return w;}]
  ]);
}
function alertMsg(text,err){const m=document.getElementById('msg');m.textContent=text;m.style.color=err?'var(--err)':'var(--ok)';}
let isApprover=false;
async function refresh(){await loadMine();if(isApprover)await loadPending();}
document.getElementById('f').addEventListener('submit',async function(ev){
  ev.preventDefault();
  const audience=Array.prototype.map.call(document.querySelectorAll('#groups input:checked'),function(i){const p=i.value.split(':');return {type:p[0],id:p.slice(1).join(':')};});
  try{
    await api('/requests',{method:'POST',body:JSON.stringify({name:document.getElementById('name').value,description:document.getElementById('desc').value,justification:document.getElementById('just').value,audience:audience})});
    ev.target.reset();alertMsg('Antrag eingereicht.',false);await loadMine();
  }catch(e){alertMsg(e.message,true);}
});
(async function(){
  if(!token){location.href='/';return;}
  try{
    const me=await api('/me');isApprover=me.is_approver;
    const g=document.getElementById('groups');g.textContent='';g.className='groups';
    if(!me.audiences.length)g.appendChild(el('span','Sie sind in keiner Gruppe oder keinem Team \\u2013 Zugriff nur f\\u00fcr Sie.','muted'));
    me.audiences.forEach(function(x){const l=el('label');const i=el('input');i.type='checkbox';i.value=x.type+':'+x.id;l.appendChild(i);l.appendChild(document.createTextNode(x.name+(x.type==='team'?' (Team)':'')));g.appendChild(l);});
    document.getElementById('appr').hidden=!isApprover;
    await refresh();
  }catch(e){alertMsg(e.message,true);}
})();
})();
</script></body></html>
"""
