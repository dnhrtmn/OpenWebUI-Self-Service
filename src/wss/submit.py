"""Anträge anlegen: Limits, Konflikte mit offenen Anträgen, Benachrichtigung der Prüfenden."""

import uuid
from typing import Optional

from fastapi import HTTPException

from .core import ADMIN_KINDS, _STATE, _now
from .db import _insert_checked
from .access import _clean_audience, _reviewers_for, _user_audiences
from .security import _audit, _sha256_of
from .notify import _describe, _inbox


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
    conflicts: list = (),
) -> dict:
    name = (name or "").strip()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="Name fehlt.")
    allowed = {(a["type"], a["id"]) for a in await _user_audiences(user)}
    audience = _clean_audience(audience, allowed)
    if payload is not None and kind in ADMIN_KINDS:
        payload = {**payload, "sha256": _sha256_of(kind, payload)}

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
    await _insert_checked(rec, int(v["max_open_requests_per_user"]), list(conflicts))
    _audit("submitted", rec, user)
    recipients = await _reviewers_for(rec, v)
    recipients.discard(user.id)
    await _inbox(
        recipients,
        f"Neuer Antrag: {_describe(rec)} von {user.name}. Prüfung unter {_STATE['prefix']}#review",
        f"wss:{rec['id']}:submitted",
        v,
    )
    return rec
