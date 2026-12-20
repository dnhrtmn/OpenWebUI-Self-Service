"""Archivierte Konten (Open WebUI ab 0.14.1): offene Anträge schließen.

Archivierte Personen können sich nicht mehr anmelden, ihre Anträge blieben sonst offen und zählten weiter
gegen das Limit, wenn das Konto wiederhergestellt wird. Auslöser ist das Event user.archived, die stündliche
Wartung fängt verpasste Events ab."""

from typing import Optional

from open_webui.models.users import Users

from ..core import OPEN_STATES, log, _now
from ..db import T, _list, _transition
from ..security import _audit


async def _archived_ids(user_ids) -> set[str]:
    ids = list({u for u in user_ids if u})
    if not ids:
        return set()
    try:
        users = await Users.get_users_by_user_ids(ids)
    except Exception as e:
        log.debug("self-service: Archivstatus nicht lesbar: %s", e)
        return set()
    return {u.id for u in users if getattr(u, "archived_at", None)}


async def _close_archived_requests(user_id: Optional[str] = None) -> int:
    """Offene Anträge archivierter Konten zurückziehen: nach dem Event für eine Person, in der Wartung für alle."""
    where = [T.c.status.in_(OPEN_STATES)] + ([T.c.user_id == user_id] if user_id else [])
    recs = await _list(*where, limit=1000)
    archived = await _archived_ids(r["user_id"] for r in recs)
    closed = 0
    for rec in recs:
        if rec["user_id"] not in archived:
            continue
        done = await _transition(rec["id"], OPEN_STATES, {"status": "withdrawn", "decided_at": _now(),
                                                          "decision_comment": "Konto archiviert"})
        if done:
            _audit("withdrawn", done, None, reason="user_archived")
            closed += 1
    if closed:
        log.info("self-service: %d offene(r) Antrag/Anträge archivierter Konten zurückgezogen", closed)
    return closed
