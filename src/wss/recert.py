"""Rezertifizierung von Konnektor-Zugriffen (K5, ab 0.8).

Liste für Datenverantwortliche und Admins, Entziehen, Erinnerungen alle recertify_days."""

from typing import Optional

from fastapi import HTTPException, Request

from .core import _STATE, log, _now
from .db import T, _list, _state_claim, _transition
from .access import _audience_names, _group_member_ids, _member_ids, _responsibilities
from .security import _audit
from .connectors import _conn_config, _conn_key, _connections
from .notify import _inbox
from .kinds.connector import _connector_wanted, _list_sha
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


async def _recert_revoke(request: Request, actor, rec: dict, comment: str, v: dict) -> dict:
    """Über den Self-Service gesetzten Konnektor-Grant wieder entziehen (nur diese Einträge der einen Verbindung)."""
    from open_webui.models.config import Config

    p = dict(rec.get("payload") or {})
    granted = p.get("granted") or _connector_wanted(rec, rec.get("audience") or [])
    # Erst den Status setzen (genau ein Aufruf gewinnt), dann die Verbindung ändern
    p["recert"] = {"at": _now(), "by": actor.id, "comment": (comment or "")[:500]}
    done = await _transition(rec["id"], ("approved",), {"status": "revoked", "payload": p})
    if done is None:
        raise HTTPException(status_code=409, detail="Zugriff ist nicht mehr aktiv.")
    conns = await _connections()
    idx = next((i for i, c in enumerate(conns) if _conn_key(c, i)[0] == rec["target_id"]), None)
    if idx is not None:
        before_sha = _list_sha(conns)
        conn = dict(conns[idx])
        config = _conn_config(conn)
        before = [g for g in (config.get("access_grants") or []) if isinstance(g, dict)]
        drop = {(g["principal_type"], g["principal_id"], g.get("permission", "read")) for g in granted}
        config["access_grants"] = [g for g in before if (g.get("principal_type"), g.get("principal_id"),
                                                         g.get("permission")) not in drop]
        conn["config"] = config
        conns[idx] = conn
        _audit("connector_write", done, actor, grants_before=before, grants_removed=granted,
               list_sha256_before=before_sha, list_sha256_after=_list_sha(conns))
        try:
            await Config.upsert({"tool_server.connections": conns})
        except Exception as e:  # Status zurücksetzen, damit Anzeige und Verbindung übereinstimmen
            await _transition(rec["id"], ("revoked",), {"status": "approved", "payload": rec.get("payload")})
            log.exception("self-service: Entzug %s fehlgeschlagen: %s", rec["id"], e)
            raise HTTPException(status_code=500, detail="Entzug fehlgeschlagen, Zugriff unverändert.")
    _audit("revoked_recert", done, actor, comment=comment)
    await _inbox({rec["user_id"]}, f"Ihr Zugriff auf Konnektor „{rec['name']}“ wurde bei der Überprüfung entzogen."
                 + (f" Begründung: {comment}" if comment else ""), f"wss:{rec['id']}:recert", v)
    return done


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
        await _inbox(await _group_member_ids(owners), f"Konnektor „{name}“: {n} Zugriff(e) über den Self-Service. "
                     f"Bitte prüfen, ob sie noch nötig sind: {_STATE['prefix']}#recert", f"wss:recert:{key}:{_now()}", v)
        sent += 1
    return sent
