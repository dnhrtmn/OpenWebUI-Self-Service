"""Rollen, Zuständigkeiten und Zielgruppen.

Wer beantragen und wer entscheiden darf: zentrale Approver, Admins, ab 0.8 Fachbereiche je
Zielgruppe (S15) und Datenverantwortliche je Konnektor (K5). Dazu Hilfen für access_grants."""

import time
from typing import Optional

from pydantic import BaseModel
from sqlalchemy import select

from open_webui.internal.db import get_async_db_context
from open_webui.models.groups import Groups
from open_webui.models.teams import Teams
from open_webui.models.users import Users

from .core import ADMIN_KINDS, CACHE_TTL, _STATE, _csv, log
from .db import T_RESP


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


async def _responsibilities() -> dict[tuple, str]:
    c = _STATE["resp"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["map"]
    async with get_async_db_context() as db:
        rows = (await db.execute(select(T_RESP))).all()
    m = {(r._mapping["scope_type"], r._mapping["scope_id"]): r._mapping["approver_group_id"] for r in rows}
    _STATE["resp"] = {"at": time.monotonic(), "map": m}
    return m


async def _member_ids(user) -> set[str]:
    return {g.id for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)}


async def _decide_ctx(user, v: dict) -> dict:
    """Was eine Person entscheiden darf, einmal je Aufruf berechnet."""
    member = await _member_ids(user)
    return {"admin": user.role == "admin", "central": await _is_approver(user, v),
            "member": member, "resp": await _responsibilities(),
            "providers": set(_csv(v.get("catalog_provider_group_ids", ""))) & member}


def _can_decide_ctx(ctx: dict, rec: dict, v: dict) -> bool:
    kind = rec["kind"]
    if kind in ADMIN_KINDS:
        return ctx["admin"]
    if kind == "access":
        # Katalog (ab 2.0): die Anbietergruppe des Eintrags, nur solange sie in catalog_provider_group_ids
        # steht (S05); ohne gültige Zuordnung die zentrale Freigabe. Die Aufrufer setzen vorher die aktuelle
        # Gruppe des Eintrags ein (catalog._with_current_provider, S02).
        pg = (rec.get("payload") or {}).get("provider_group_id")
        return ctx["admin"] or (pg in ctx["providers"] if pg else ctx["central"])
    resp = ctx["resp"]
    if kind == "connector":
        owners = resp.get(("connector", rec.get("target_id")))
        if owners:  # Datenverantwortliche des Konnektors (K5) und Admins
            return ctx["admin"] or owners in ctx["member"]
        return ctx["admin"] if "connector" in _admin_kinds(v) else ctx["central"]
    if ctx["central"]:
        return True
    # Fachbereichs-Approver: zuständig für mindestens eine beantragte Zielgruppe
    return any(resp.get(("group", a["id"])) in ctx["member"] for a in rec.get("audience") or [] if a["type"] == "group")


def _decides_any(ctx: dict) -> bool:
    """Entscheidet die Person (ohne Admin-Rolle) überhaupt etwas? Zentrale Approver, Anbietergruppe, Fachbereich
    einer Zielgruppe oder Datenverantwortliche. Gilt für die Liste „Zu prüfen“ und den Reiter im Portal."""
    return ctx["central"] or bool(ctx["providers"]) or any(gid in ctx["member"] for gid in ctx["resp"].values())


async def _can_decide(user, rec: dict, v: dict) -> bool:
    return _can_decide_ctx(await _decide_ctx(user, v), rec, v)


async def _without_archived(ids: set[str]) -> set[str]:
    """Archivierte Konten bleiben in ihren Gruppen, können sich aber nicht mehr anmelden.
    Als Prüfende und Empfänger:innen zählen sie nicht, sonst fiele z. B. der Rückfall auf die Admins weg."""
    if not ids:
        return ids
    try:
        users = await Users.get_users_by_user_ids(list(ids))
    except Exception as e:
        log.debug("self-service: Archivstatus nicht lesbar: %s", e)
        return ids
    return ids - {u.id for u in users if u.archived_at}


async def _group_member_ids(gid: str) -> set[str]:
    """Mitglieder inklusive Untergruppen, wie bei der Rechteprüfung (_member_ids, _is_approver)."""
    try:
        return await _without_archived(set(await Groups.get_group_user_ids_by_id(gid, include_inherited=True)))
    except Exception:
        log.warning("self-service: Gruppe %s nicht lesbar", gid)
        return set()


async def _access_reviewers(pg: Optional[str], v: dict) -> set[str]:
    """Wer über Zugriffe auf einen Katalogeintrag entscheidet: seine gültige Anbietergruppe, ohne Gruppe die zentrale
    Freigabe, sonst Admins. pg: siehe catalog._provider_of."""
    return (await _group_member_ids(pg) if pg else await _approver_user_ids(v)) or await _admin_user_ids()


async def _reviewers_for(rec: dict, v: dict) -> set[str]:
    """Empfänger der Inbox-Nachricht zu einem neuen Antrag. Ist sonst niemand zuständig, gehen Anträge, die Admins
    entscheiden dürfen, an die Admins; sie blieben sonst unbemerkt liegen."""
    kind, resp = rec["kind"], await _responsibilities()
    if kind in ADMIN_KINDS:
        return await _admin_user_ids()
    if kind == "access":
        pg = (rec.get("payload") or {}).get("provider_group_id")
        return await _access_reviewers(pg if pg in set(_csv(v.get("catalog_provider_group_ids", ""))) else None, v)
    if kind == "connector":
        owners = resp.get(("connector", rec.get("target_id")))
        if owners:
            return await _group_member_ids(owners) or await _admin_user_ids()
        if "connector" in _admin_kinds(v):
            return await _admin_user_ids()
        return await _approver_user_ids(v) or await _fallback_admins(v)
    out, central = set(), False
    for a in rec.get("audience") or []:
        gid = resp.get(("group", a["id"])) if a["type"] == "group" else None
        if gid:
            out |= await _group_member_ids(gid)
        else:
            central = True
    if central or not rec.get("audience"):
        out |= await _approver_user_ids(v)
    return out or await _fallback_admins(v)


async def _fallback_admins(v: dict) -> set[str]:
    return await _admin_user_ids() if v["admins_can_approve"] else set()


def _share_types(v: dict) -> list[str]:
    return [t for t in _csv(v.get("share_types", "model")) if t in ("model", "skill")]


async def _approver_user_ids(v: dict) -> set[str]:
    ids: set[str] = set()
    for gid in _csv(v["approver_group_ids"]):
        ids |= await _group_member_ids(gid)
    return ids


async def _admin_user_ids() -> set[str]:
    try:
        res = await Users.get_users(filter={"roles": ["admin"], "archived": False}, limit=500)
        users = res.get("users", []) if isinstance(res, dict) else res
        return {u["id"] if isinstance(u, dict) else u.id for u in users}
    except Exception as e:
        log.warning("self-service: Admins nicht lesbar: %s", e)
        return set()


async def _user_audiences(user) -> list[dict]:
    """Zielgruppen, die die Person beantragen darf: eigene Gruppen und eigene Teams."""
    out = [
        {"type": "group", "id": g.id, "name": g.name}
        for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)
    ]
    try:
        out += [{"type": "team", "id": t.id, "name": t.name} for t in await Teams.get_teams_by_member_id(user.id)]
    except Exception as e:
        log.debug("self-service: Teams nicht lesbar: %s", e)
    return out


async def _audience_names() -> dict[tuple, str]:
    c = _STATE["names"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["names"]
    names = {("group", g.id): g.name for g in await Groups.get_all_groups()}
    try:
        names.update({("team", t.id): t.name for t in await Teams.get_all_teams()})
    except Exception as e:
        log.debug("self-service: Teams nicht lesbar: %s", e)
    _STATE["names"] = {"at": time.monotonic(), "names": names}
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


async def _grant_each(resource_type: str, resource_id: str, grants: list[dict], current: set) -> list[dict]:
    """Grants einzeln und idempotent ergänzen (S10); liefert die tatsächlich neu gesetzten."""
    from open_webui.models.access_grants import AccessGrants

    added = []
    for g in grants:
        key = (g["principal_type"], g["principal_id"], g.get("permission", "read"))
        if key in current:
            continue
        await AccessGrants.grant_access(resource_type, resource_id, key[0], key[1], key[2])
        added.append({"principal_type": key[0], "principal_id": key[1], "permission": key[2]})
    return added
