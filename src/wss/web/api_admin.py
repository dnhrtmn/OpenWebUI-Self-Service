"""Admin-Endpunkte: Status, Policy-Check, Zuständigkeiten, Wartung."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy import insert

from open_webui.internal.db import get_async_db_context
from open_webui.models.groups import Groups

from ..core import _STATE, _now
from ..db import T, T_RESP, _count
from ..settings import _kind_enabled, _settings
from ..access import _audience_names, _responsibilities
from ..security import _audit, _require_write_auth
from ..connectors import _catalog
from ..ops.policy import _policy_check
from ..ops.maintenance import _maintenance_once
from ..ops.health import _health
from .schemas import ResponsibilityBody
from .common import _active_user


def _routes_admin(router, prefix: str) -> None:
    """Admin: Status, Policy-Check, Zuständigkeiten, Wartung."""
    @router.get(f"{prefix}/api/admin/status", include_in_schema=False)
    async def admin_status(user=Depends(_active_user)):
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        _, body = await _health()
        return {**body, "valves_error": _STATE["valves_error"], "prefix_error": _STATE["prefix_error"],
                "unique_indexes": _STATE["unique_indexes"],
                "policy": _STATE["policy"],
                "approving": await _count(T.c.status == "approving"),
                "schema_error": _STATE["schema_error"], "maintenance": _STATE["maintenance"],
                "sidebar": _STATE["sidebar"],
                "share_mode": v.get("share_mode"), "retention_days": v.get("retention_days"),
                "share_drift_action": v.get("share_drift_action")}

    @router.post(f"{prefix}/api/admin/policy-check", include_in_schema=False)
    async def admin_policy_check(request: Request, user=Depends(_active_user)):
        _require_write_auth(request)
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        return await _policy_check(v, notify=False)

    # ---- Zuständigkeiten (Admins) ----
    @router.get(f"{prefix}/api/admin/responsibilities", include_in_schema=False)
    async def responsibilities(user=Depends(_active_user)):
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        resp = await _responsibilities()
        groups = sorted(((g.id, g.name) for g in await Groups.get_all_groups()), key=lambda x: x[1].lower())
        out = {"options": [{"id": i, "name": n} for i, n in groups],
               "groups": [{"id": i, "name": n, "approver_group_id": resp.get(("group", i))} for i, n in groups],
               "connectors": []}
        if _kind_enabled("connector", v):
            out["connectors"] = [{"key": c["key"], "name": c["name"], "approver_group_id": resp.get(("connector", c["key"]))}
                                 for c in await _catalog(user, v)]
        return out

    @router.put(f"{prefix}/api/admin/responsibilities", include_in_schema=False)
    async def set_responsibility(request: Request, body: ResponsibilityBody, user=Depends(_active_user)):
        _require_write_auth(request)
        if user.role != "admin":
            raise HTTPException(status_code=403)
        names = await _audience_names()
        if body.approver_group_id and ("group", body.approver_group_id) not in names:
            raise HTTPException(status_code=404, detail="Approver-Gruppe nicht gefunden.")
        if body.scope_type == "group" and ("group", body.scope_id) not in names:
            raise HTTPException(status_code=404, detail="Zielgruppe nicht gefunden.")
        async with get_async_db_context() as db:
            await db.execute(T_RESP.delete().where(T_RESP.c.scope_type == body.scope_type, T_RESP.c.scope_id == body.scope_id))
            if body.approver_group_id:
                await db.execute(insert(T_RESP).values(scope_type=body.scope_type, scope_id=body.scope_id,
                                                       approver_group_id=body.approver_group_id,
                                                       updated_by=user.id, updated_at=_now()))
            await db.commit()
        _STATE["resp"] = {}
        _audit("responsibility", {"kind": body.scope_type, "target_id": body.scope_id,
                                  "name": body.approver_group_id or "(zentral)"}, user)
        return {"ok": True}

    @router.post(f"{prefix}/api/admin/maintenance", include_in_schema=False)
    async def admin_maintenance(request: Request, user=Depends(_active_user)):
        _require_write_auth(request)
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        return await _maintenance_once(v, hourly=True)
