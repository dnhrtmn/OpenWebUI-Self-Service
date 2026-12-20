"""Herkunftsprüfung für schreibende Aufrufe, Audit-Log, Inhalts-Hashes und Rate-Limit."""

import hashlib
import json
import time
from typing import Optional
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

from .core import _RATE, SOURCE, log, _now


def _same_origin(request: Request) -> bool:
    """Kommt der Aufruf aus einer Seite derselben Herkunft? Fetch Metadata wie Open WebUI ab 0.14.2
    (utils/sessions.same_origin). Sec-Fetch-Site und Origin setzt der Browser, Skripte können sie nicht fälschen."""
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site == "same-origin" and origin != "null":
        return True
    if site or not origin or origin == "null":
        return False
    # Browser ohne Fetch Metadata: Origin muss zum Host passen, unter dem die Anfrage ankam.
    return urlsplit(origin).netloc.lower() == (request.headers.get("host") or "").strip().lower()


def _require_write_auth(request: Request) -> None:
    # CSRF-Härtung für zustandsändernde Aufrufe: mit Bearer-Header (Skripte, API-Keys) oder aus dem Browser
    # nur von derselben Herkunft. Seit Open WebUI 0.14.2 liegt im Browser kein Token mehr im localStorage,
    # das Portal meldet sich per Cookie an. Bis 2.1.0 galt: nie ohne Bearer-Header.
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="Invalid request origin")


def _audit(action: str, rec: dict, actor, **extra) -> None:
    # Strukturiertes Audit-Log auf stdout (für SIEM / Revision).
    log.info(
        "AUDIT %s",
        json.dumps(
            {
                **extra,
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
                "sha256": (rec.get("payload") or {}).get("sha256") if isinstance(rec.get("payload"), dict) else None,
                "ts": _now(),
            },
            ensure_ascii=False,
            default=str,
        ),
    )


def _sha256_of(kind: str, payload: dict) -> Optional[str]:
    """Hash des eingereichten Inhalts (S02/S13): Tool-Code bzw. alle Skill-Dateien, sortiert nach Pfad."""
    if kind == "tool":
        return hashlib.sha256((payload.get("content") or "").encode()).hexdigest()
    if kind == "skill":
        files = sorted(payload.get("files") or [], key=lambda f: f.get("path") or "")
        canon = json.dumps([[f.get("path"), f.get("encoding") or "", f.get("content") or ""] for f in files],
                           ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()
    return None


async def _rate_limit(request: Request, user, bucket: str, v: dict) -> None:
    """Rate-Limit je Person und Minute (S05). Über Redis replica-übergreifend, sonst je Replica."""
    limit = int(v.get("rate_limit_per_minute") or 0)
    if limit <= 0:
        return
    minute = int(time.time() // 60)
    count = None
    redis = getattr(getattr(request.app, "state", None), "redis", None)
    if redis is not None:
        try:
            key = f"wss:rl:{bucket}:{user.id}:{minute}"
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, 120)
        except Exception as e:
            log.debug("self-service: Redis-Rate-Limit nicht verfügbar: %s", e)
            count = None
    if count is None:
        for k in [k for k in _RATE if k[2] < minute - 1]:
            _RATE.pop(k, None)
        k = (bucket, user.id, minute)
        _RATE[k] = count = _RATE.get(k, 0) + 1
    if count > limit:
        raise HTTPException(status_code=429, detail="Zu viele Aufrufe. Bitte eine Minute warten.")
