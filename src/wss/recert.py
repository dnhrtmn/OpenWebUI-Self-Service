"""Rezertifizierung von Konnektor-Zugriffen (K5, ab 0.8).

Liste für Datenverantwortliche und Admins, Entziehen, Erinnerungen alle recertify_days."""

from typing import Optional

from fastapi import HTTPException, Request

from .core import RECOVERY_AFTER, _STATE, log, _now
from .db import T, _list, _state_claim, _transition
from .access import _admin_user_ids, _audience_names, _group_member_ids, _member_ids, _responsibilities
from .security import _audit
from .connectors import _edit_connection
from .notify import _inbox
from .kinds.connector import _connector_wanted
from .web.common import _users_map


async def _recert_scope(user) -> Optional[set[str]]:
    """Katalog-Schlüssel, für die die Person Datenverantwortliche:r ist; None = alle (Admin)."""
    if user.role == "admin":
        return None
    member = await _member_ids(user)
    return {sid for (st, sid), gid in (await _responsibilities()).items() if st == "connector" and gid in member}


async def _recert_list(user) -> list[dict]:
    scope = await _recert_scope(user)
    if scope is not None and not scope:
        return []
    recs = [r for r in await _list(T.c.kind == "connector", T.c.status == "approved", limit=5000)
            if scope is None or r["target_id"] in scope]
    names = await _audience_names()
    users = await _users_map({r["user_id"] for r in recs} | {r.get("decided_by") for r in recs})
    by_key: dict[str, dict] = {}
    for r in recs:
        p = r.get("payload") or {}
        e = by_key.setdefault(r["target_id"], {"key": r["target_id"], "name": r["name"], "grants": []})
        e["grants"].append({
            "request_id": r["id"], "requester": users.get(r["user_id"]), "personal": bool(p.get("personal")),
            "audience": [{**a, "name": names.get((a["type"], a["id"]), a["id"])} for a in r.get("audience") or []],
            "approved_at": r.get("decided_at"), "decided_by": users.get(r.get("decided_by")),
        })
    return sorted(by_key.values(), key=lambda e: e["name"].lower())


async def _remove_grants(rec: dict, actor) -> list[dict]:
    """Die über diesen Antrag gesetzten Grants aus der Verbindung entfernen (idempotent).

    Grants, die ein anderer aktiver Antrag auf denselben Konnektor ebenfalls gesetzt hat, bleiben.
    Existiert die Verbindung nicht mehr, gibt es nichts zu entfernen.
    """
    p = rec.get("payload") or {}
    granted = p.get("granted") or _connector_wanted(rec, rec.get("audience") or [])
    keep = set()
    for other in await _list(T.c.kind == "connector", T.c.target_id == rec["target_id"], T.c.status == "approved",
                             T.c.id != rec["id"], limit=5000):
        op = other.get("payload") or {}
        for g in op.get("granted") or _connector_wanted(other, other.get("audience") or []):
            keep.add((g["principal_type"], g["principal_id"], g.get("permission", "read")))
    drop = {(g["principal_type"], g["principal_id"], g.get("permission", "read")) for g in granted} - keep

    def remove(config: dict) -> tuple[list, list]:
        before = [g for g in (config.get("access_grants") or []) if isinstance(g, dict)]
        config["access_grants"] = [g for g in before if (g.get("principal_type"), g.get("principal_id"),
                                                         g.get("permission")) not in drop]
        return before, [g for g in before if g not in config["access_grants"]]

    def audit(result, sha_before, sha_after) -> None:
        _audit("connector_write", rec, actor, grants_before=result[0], grants_removed=result[1],
               list_sha256_before=sha_before, list_sha256_after=sha_after)

    try:
        return (await _edit_connection(rec["target_id"], remove, audit))[1]
    except LookupError:
        return []


async def _finish_revoke(rec: dict, actor, v: dict, resumed: bool = False) -> Optional[dict]:
    done = await _transition(rec["id"], ("revoking",), {"status": "revoked"})
    if done is None:
        return None
    recert = (rec.get("payload") or {}).get("recert") or {}
    _audit("revoked_recert", done, actor, comment=recert.get("comment"), **({"resumed": True} if resumed else {}))
    await _inbox({rec["user_id"]}, f"Ihr Zugriff auf Konnektor „{rec['name']}“ wurde bei der Überprüfung entzogen."
                 + (f" Begründung: {recert['comment']}" if recert.get("comment") else ""), f"wss:{rec['id']}:recert", v)
    return done


async def _recert_revoke(request: Request, actor, rec: dict, comment: str, v: dict) -> dict:
    """Über den Self-Service gesetzten Konnektor-Zugriff entziehen (S16/S33).

    Drei Schritte: Status revoking (genau ein Aufruf gewinnt), Grants aus der Verbindung entfernen,
    Status revoked. Bricht die Replica nach dem ersten Schritt ab, setzt die Wartung den Entzug fort.
    """
    p = dict(rec.get("payload") or {})
    p["recert"] = {"at": _now(), "by": actor.id, "comment": (comment or "")[:500]}
    claimed = await _transition(rec["id"], ("approved",), {"status": "revoking", "payload": p})
    if claimed is None:
        raise HTTPException(status_code=409, detail="Zugriff ist nicht mehr aktiv.")
    try:
        await _remove_grants(claimed, actor)
    except Exception as e:  # Status zurücksetzen, damit Anzeige und Verbindung übereinstimmen
        await _transition(rec["id"], ("revoking",), {"status": "approved", "payload": rec.get("payload")})
        log.exception("self-service: Entzug %s fehlgeschlagen: %s", rec["id"], e)
        raise HTTPException(status_code=500, detail="Entzug fehlgeschlagen, Zugriff unverändert.")
    return await _finish_revoke(claimed, actor, v) or claimed


async def _resume_revocations(v: dict) -> int:
    """Entzüge fortsetzen, die länger als RECOVERY_AFTER auf revoking stehen (Abbruch der Replica)."""
    n = 0
    for rec in await _list(T.c.status == "revoking", limit=200):
        if int(((rec.get("payload") or {}).get("recert") or {}).get("at") or 0) > _now() - RECOVERY_AFTER:
            continue  # läuft womöglich noch
        try:
            await _remove_grants(rec, None)
            n += 1 if await _finish_revoke(rec, None, v, resumed=True) else 0
        except Exception as e:  # nächster Durchlauf versucht es erneut, Health meldet hängende Entzüge
            log.warning("self-service: Entzug %s nicht fortgesetzt: %s", rec["id"], e)
    return n


async def _recert_remind(v: dict) -> int:
    days = int(v.get("recertify_days") or 0)
    if days <= 0:
        return 0
    resp = await _responsibilities()
    counts: dict[str, tuple] = {}
    for r in await _list(T.c.kind == "connector", T.c.status == "approved", limit=5000):
        n, name = counts.get(r["target_id"], (0, r["name"]))
        counts[r["target_id"]] = (n + 1, name)
    sent = 0
    for key, (n, name) in counts.items():
        owners = resp.get(("connector", key))
        if not owners or not await _state_claim(f"recert:{key}", days * 86400):
            continue
        await _inbox(await _group_member_ids(owners) or await _admin_user_ids(), f"Konnektor „{name}“: {n} Zugriff(e) über den Self-Service. "
                     f"Bitte prüfen, ob sie noch nötig sind: {_STATE['prefix']}#recert", f"wss:recert:{key}:{_now()}", v)
        sent += 1
    return sent
