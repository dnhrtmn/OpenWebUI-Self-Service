"""Anträge anlegen: Limits, Konflikte mit offenen Anträgen, Benachrichtigung der Prüfenden."""

import uuid
from typing import Optional

from fastapi import HTTPException
from pydantic import BaseModel

from .core import ADMIN_KINDS, LIMIT_STATES, _STATE, _now
from .db import T, _insert_checked
from .access import _clean_audience, _reviewers_for, _user_audiences
from .connectors import _catalog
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


async def _submit_connector(user, key: str, audience: list, *, description: str, justification: str, source: str,
                            v: dict, extra: Optional[dict] = None) -> dict:
    """Zugriff auf einen Konnektor beantragen: für sich (ohne Zielgruppe) oder für eigene Gruppen.
    Genutzt vom Reiter Konnektoren und, ab 2.0, vom Katalog."""
    aud = [a.model_dump() if isinstance(a, BaseModel) else dict(a) for a in audience or []]
    entry = next((c for c in await _catalog(user, v) if c["key"] == key), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
    if entry["my_access"] and not aud:
        raise HTTPException(status_code=409, detail="Sie haben bereits Zugriff auf diesen Konnektor.")
    if not entry["requestable"]:
        raise HTTPException(status_code=403, detail=entry.get("not_requestable_reason") or "Für diesen Konnektor sind keine Anträge möglich.")
    if any(a.get("type") != "group" for a in aud):
        raise HTTPException(status_code=400, detail="Konnektoren lassen sich nur für Personen und Gruppen freigeben, nicht für Teams.")
    personal = not aud
    if not personal:  # vor dem Anlegen prüfen: nur eigene Gruppen
        own = {a["id"] for a in await _user_audiences(user) if a["type"] == "group"}
        if not any(a.get("id") in own for a in aud):
            raise HTTPException(status_code=400, detail="Nur eigene Gruppen können gewählt werden.")
    return await _create_request(
        user, kind="connector", name=entry["name"], target_type="connector", target_id=entry["key"],
        payload={"personal": personal, "type": entry["type"], **(extra or {})},  # Katalog: catalog_id (S04)
        conflicts=[((T.c.kind == "connector", T.c.target_id == entry["key"], T.c.user_id == user.id,
                     T.c.status.in_(LIMIT_STATES)), "Für diesen Konnektor läuft bereits ein Antrag von Ihnen.")],
        description=description, justification=justification, audience=aud, source=source, v=v)
