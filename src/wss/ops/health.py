"""Zustand für /api/health und den Admin-Status, ohne personenbezogene Daten."""

from ..core import RECOVERY_AFTER, _STATE, VERSION, log, _now
from ..db import T, _list
from ..settings import _settings
from ..chat import CHAT_API


async def _health() -> tuple[int, dict]:
    problems, warnings = [], []
    try:
        v, active = await _settings()
    except Exception as e:
        log.error("self-service: Health ohne Einstellungen: %s", e)
        return 503, {"status": "error", "version": VERSION, "guard": "unknown", "problems": ["settings_unreadable"]}
    if _STATE["valves_error"]:
        problems.append("valves_invalid")
    if _STATE["core_handler"] is False:
        problems.append("core_handler_missing")
    if _STATE["schema_error"]:
        problems.append("schema_missing")
    if _STATE["prefix_error"]:
        warnings.append("route_prefix_invalid")
    if not active:
        warnings.append("function_inactive")
    if not v["guard_native_create"]:
        warnings.append("guard_disabled")
    if not v.get("portal_enabled", True):
        warnings.append("portal_disabled")
    if _STATE["unique_indexes"] is False:
        warnings.append("unique_indexes_missing")
    try:  # Entzug, den auch die Wartung nicht abschließen konnte (S16/S33)
        if any(int(((r.get("payload") or {}).get("recert") or {}).get("at") or 0) < _now() - 2 * RECOVERY_AFTER
               for r in await _list(T.c.status == "revoking", limit=50)):
            warnings.append("revocation_stuck")
    except Exception as e:
        log.warning("self-service: Health ohne Entzugsstatus: %s", e)
    sidebar = _STATE["sidebar"] or {}
    if sidebar.get("enabled") and not sidebar.get("installed"):
        warnings.append("sidebar_not_installed")
    policy = _STATE["policy"]
    if policy and policy["violations"]:
        warnings.append("policy_violations")
    guard = "degraded" if _STATE["core_handler"] is False else ("active" if v["guard_native_create"] else "disabled")
    body = {
        "status": "error" if problems else ("warning" if warnings else "ok"),
        "version": VERSION,
        "code_sha256": _STATE["code_sha256"],
        "guard": guard,
        "function_active": active,
        "problems": problems,
        "warnings": warnings,
        "policy_violations": len(policy["violations"]) if policy else None,
        "policy_checked_at": policy["checked_at"] if policy else None,
        "maintenance_at": (_STATE["maintenance"] or {}).get("at"),
        "sidebar": {"enabled": bool(sidebar.get("enabled")), "installed": bool(sidebar.get("installed")),
                    "sha256": sidebar.get("sha256"), "entry": bool(sidebar.get("entry")),
                    "chat_links": bool(sidebar.get("chat_links"))},
        "chat": {"registered": bool(_STATE["chat"]), "api": CHAT_API},  # ab 2.0.0-phase1.2
        "ts": _now(),
    }
    return (503 if problems else 200), body
