"""Compliance-Check der Open-WebUI-Rechte gegen die Rechte-Policy (S12)."""

import hashlib
import json
from typing import Optional

from open_webui.models.groups import Groups

from ..core import _STATE, _csv, log, _now
from ..db import _state_swap
from ..access import _admin_user_ids
from ..notify import _inbox


POLICY_FORBIDDEN = ("workspace.tools", "workspace.tools_import", "sharing.models", "sharing.public_models",
                    "sharing.knowledge", "sharing.public_knowledge", "sharing.tools", "sharing.public_tools",
                    "sharing.skills", "sharing.public_skills")
POLICY_AUTHORS = ("workspace.models", "workspace.models_import", "workspace.skills", "workspace.skills_import")
POLICY_MAINTAINERS = ("workspace.knowledge",)
# Ab 2.1.1, Rechte aus Open WebUI 0.14.1. Geprüft nur, wenn die Funktion global an ist (Config-Schlüssel), und
# abschaltbar über das Valve policy_exempt_permissions, wenn ein Recht bewusst freigegeben ist.
POLICY_OPTIONAL = {
    # Über Tether eingebundene MCP- und OpenAPI-Server sieht nur die Person selbst: an Katalog und Freigabe vorbei.
    "features.tether": ("tether.enable", "umgeht Konnektor-Katalog und Freigabe"),
    "sharing.canvas": ("canvas.enable", "Teilen ohne Freigabeweg"),
    "sharing.public_canvas": ("canvas.enable", "Teilen ohne Freigabeweg"),
    "sharing.artifacts": ("artifacts.enable", "Teilen ohne Freigabeweg"),
    "sharing.public_artifacts": ("artifacts.enable", "Teilen ohne Freigabeweg"),
}


def _perm(perms: dict, dotted: str) -> bool:
    cur = perms
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return False
        cur = cur.get(part)
    return cur is True


async def _policy_check(v: dict, notify: bool = True) -> dict:
    """Standardrechte und alle Gruppen gegen die Rechte-Policy des Self-Service prüfen."""
    import copy

    from open_webui.models.config import Config

    defaults = await Config.get("user.permissions") or {}
    try:  # fehlende Schlüssel wie Open WebUI selbst mit den Standardwerten füllen
        from open_webui.config import DEFAULT_USER_PERMISSIONS
        from open_webui.utils.access_control import fill_missing_permissions

        defaults = fill_missing_permissions(copy.deepcopy(defaults), DEFAULT_USER_PERMISSIONS)
    except Exception:
        pass
    authors = set(_csv(v.get("author_group_ids", "")))
    maintainers = set(_csv(v.get("maintainer_group_id", ""))) | set(_csv(v.get("approver_group_ids", "")))
    exempt = set(_csv(v.get("policy_exempt_permissions", "")))
    # Ohne Schlüssel (Open WebUI vor 0.14.1) gilt die Funktion als aus, das Recht gibt es dort nicht.
    gates = {gate: bool(await Config.get(gate, False)) for gate, _ in POLICY_OPTIONAL.values()}
    optional = {key: rule for key, (gate, rule) in POLICY_OPTIONAL.items() if gates[gate] and key not in exempt}
    violations = []

    def check(scope: str, perms: dict, gid: Optional[str]):
        for key in POLICY_FORBIDDEN:
            if _perm(perms, key):
                violations.append({"scope": scope, "group_id": gid, "permission": key, "rule": "nur Admins"})
        for key in POLICY_AUTHORS:
            if _perm(perms, key) and gid not in authors:
                violations.append({"scope": scope, "group_id": gid, "permission": key, "rule": "nur Autorengruppen"})
        for key in POLICY_MAINTAINERS:
            if _perm(perms, key) and gid not in maintainers:
                violations.append({"scope": scope, "group_id": gid, "permission": key,
                                   "rule": "nur KB-Pflege und Approver"})
        for key, rule in optional.items():
            if _perm(perms, key):
                violations.append({"scope": scope, "group_id": gid, "permission": key, "rule": rule})

    check("Standardrechte", defaults, None)
    for g in await Groups.get_all_groups():
        check(f"Gruppe {g.name}", getattr(g, "permissions", None) or {}, g.id)
    result = {"checked_at": _now(), "violations": violations}
    _STATE["policy"] = result
    sig = hashlib.sha256(json.dumps(sorted((x["scope"], x["permission"]) for x in violations)).encode()).hexdigest()[:16]
    if await _state_swap("policy", {"sig": sig, "count": len(violations)}) and violations:
        log.warning("self-service: %d Abweichung(en) der Rechte-Policy: %s", len(violations),
                    "; ".join(f"{x['scope']}: {x['permission']}" for x in violations[:10]))
        if notify:
            first = violations[0]
            await _inbox(await _admin_user_ids(),
                         f"Self-Service: {len(violations)} Abweichung(en) der Rechte-Policy, z. B. {first['scope']} hat "
                         f"{first['permission']} ({first['rule']}). Details unter {_STATE['prefix']}#status",
                         f"wss:policy:{sig}", v)
    return result
