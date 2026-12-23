"""Rezertifizierung: Liste und Entziehen von Konnektor-Zugriffen."""

from fastapi import Depends, HTTPException, Request

from ..db import _get
from ..settings import _settings
from ..security import _require_write_auth
from ..recert import _recert_list, _recert_revoke, _recert_scope
from .schemas import DecisionBody
from .common import _active_user


def _routes_recert(router, prefix: str) -> None:
    """Rezertifizierung von Konnektor-Zugriffen."""
    # ---- Rezertifizierung (Datenverantwortliche, Admins) ----
    @router.get(f"{prefix}/api/recert", include_in_schema=False)
    async def recert_list(user=Depends(_active_user)):
        return {"items": await _recert_list(user)}

    @router.post(f"{prefix}/api/recert/{{req_id}}/revoke", include_in_schema=False)
    async def recert_revoke(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        rec = await _get(req_id)
        if rec is None or rec["kind"] != "connector":
            raise HTTPException(status_code=404, detail="Zugriff nicht gefunden.")
        scope = await _recert_scope(user)
        if scope is not None and rec["target_id"] not in scope:
            raise HTTPException(status_code=403, detail="Nur Datenverantwortliche des Konnektors und Admins.")
        await _recert_revoke(request, user, rec, body.comment, v)
        return {"ok": True}
