"""Aufbewahrungsfristen (S13, ab 0.8).

Inhalte entschiedener Anträge (Code, Dateien, Begründung) nach retention_days löschen; Hash und
Entscheidung bleiben (PURGE_KEEP)."""

import json

from ..core import FINAL_STATES, PURGE_KEEP, SOURCE, log, _now
from ..db import T, _list, _set_values


async def _purge(v: dict) -> int:
    """Inhalte entschiedener Anträge nach retention_days löschen; Hash, Metadaten und Entscheidung bleiben."""
    days = int(v.get("retention_days") or 0)
    if days <= 0:
        return 0
    # Marker: gelöschte Anträge haben eine leere Begründung (Pflichtfeld beim Einreichen)
    rows = await _list(T.c.status.in_(FINAL_STATES), T.c.decided_at < _now() - days * 86400, T.c.justification != "",
                       limit=1000)
    for r in rows:
        p = r.get("payload") or {}
        keep = {k: p[k] for k in PURGE_KEEP if k in p}
        a = p.get("analysis") or {}
        if a:  # Zählungen behalten, Fundstellen (enthalten Code-Ausschnitte) löschen
            keep["analysis"] = {"ok": a.get("ok"), "flag_count": a.get("flag_count", len(a.get("flags") or [])),
                                "high_count": a.get("high_count")}
        keep["purged_at"] = _now()
        await _set_values(r["id"], {"payload": keep, "justification": ""})
    if rows:
        log.info("AUDIT %s", json.dumps({"component": SOURCE, "action": "purged", "count": len(rows),
                                         "retention_days": days, "ts": _now()}))
    return len(rows)
