"""Valves lesen (mit Cache je Replica), Routen-Präfix prüfen, Antragsarten an oder aus."""

import hashlib
import time

from open_webui.models.functions import Functions

from .core import CACHE_TTL, _FALLBACK_ID, PREFIX_RE, RESERVED_PREFIXES, _STATE, log
from .event import Event


def _clean_prefix(p: str) -> str:
    # Nur /[a-z0-9-] (S14): der Prefix landet in HTML, JavaScript und Inbox-Texten.
    raw = "/" + (p or "").strip().strip("/")
    if not PREFIX_RE.fullmatch(raw) or raw.split("/")[1] in RESERVED_PREFIXES:
        _STATE["prefix_error"] = f"route_prefix {raw[:60]!r} ungültig oder reserviert, verwende /self-service"
        log.error("self-service: %s", _STATE["prefix_error"])
        return "/self-service"
    _STATE["prefix_error"] = None
    return raw


async def _settings() -> tuple[dict, bool]:
    """Valves + Aktiv-Status aus der DB (function.valves_updated feuert nur auf einer Replica)."""
    c = _STATE["cache"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["valves"], c["active"]
    fid = _STATE["function_id"] or _FALLBACK_ID
    fn = await Functions.get_function_by_id(fid)
    raw = await Functions.get_function_valves_by_id(fid) if fn else None
    try:
        valves = Event.Valves(**(raw or {})).model_dump()
        _STATE["valves_error"] = None
    except Exception as e:
        # Kein stiller Rückfall (S14, S21): Fehler melden, Health auf "error", Portal aus, Guard sperrt.
        if _STATE["valves_error"] is None:
            log.error("self-service: Valves ungültig, Portal aus, Guard sperrt: %s", e)
        _STATE["valves_error"] = str(e)[:500]
        valves = Event.Valves().model_dump()
        valves.update(guard_native_create=True, guard_mode="block", portal_enabled=False)
    if fn is not None and getattr(fn, "content", None):
        _STATE["code_sha256"] = hashlib.sha256(fn.content.encode()).hexdigest()
    active = bool(fn and fn.is_active)
    _STATE["cache"] = {"at": time.monotonic(), "valves": valves, "active": active}
    return valves, active


def _kind_enabled(kind: str, v: dict) -> bool:
    return bool(v.get(f"enable_{kind}", True))
