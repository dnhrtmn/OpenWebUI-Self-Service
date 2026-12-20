"""Grunddaten fürs Portal: Rollen der Person, Konnektor-Katalog, eigene Objekte."""

import json

from fastapi import Depends, HTTPException, Request

from ..core import CONFIRM_KINDS, KINDS
from ..settings import _kind_enabled, _settings
from ..sidebar import _sidebar_label
from ..access import (
    _audience_names, _decide_ctx, _grant_tuples, _is_admin_reviewer, _share_types, _user_audiences,
)
from ..security import _audit, _require_write_auth
from ..items import _owned_items
from ..connectors import _catalog, _conn_key, _connections, _persistent_connections, _save_conn_meta
from ..kinds.share import _release_id, _release_meta, _release_of
from ..recert import _recert_scope
from ..catalog import _cat_list, _is_provider, _provider_ctx, _visible
from ..chat import _chat_reset
from .schemas import ConnectorMetaBody
from .common import _active_user


def _routes_portal(router, prefix: str) -> None:
    """Grunddaten fürs Portal: Rollen der Person, Konnektor-Katalog, eigene Objekte."""
    @router.get(f"{prefix}/api/me", include_in_schema=False)
    async def me(user=Depends(_active_user)):
        v, _ = await _settings()
        ctx = await _decide_ctx(user, v)
        dept = any(st == "group" and gid in ctx["member"] for (st, _sid), gid in ctx["resp"].items())
        catalog = {"enabled": _kind_enabled("access", v), "provider": False, "visible": 0}
        if catalog["enabled"]:  # Reiter „Plugins“: für Anbieter immer, sonst sobald etwas sichtbar ist
            pctx = await _provider_ctx(user, v)
            catalog["provider"] = _is_provider(pctx)
            catalog["visible"] = sum(1 for e in await _cat_list() if _visible(e, pctx["member"]))
        return {
            "is_approver": ctx["central"] or dept or bool(ctx["providers"]),
            "catalog": catalog,
            "recert": user.role == "admin" or bool(await _recert_scope(user)),
            "share_mode": v.get("share_mode", "copy"),
            "is_admin_reviewer": _is_admin_reviewer(user),
            "audiences": await _user_audiences(user),
            "max_open": v["max_open_requests_per_user"],
            "enabled": {k: _kind_enabled(k, v) for k in KINDS},
            "share_types": _share_types(v),
            "tool_max_kb": v["tool_max_kb"],
            "skill_max_kb": v["skill_max_kb"],
            "connector_reviewers": v.get("connector_reviewers", "admins"),
            "is_admin": user.role == "admin",
            "confirm_kinds": list(CONFIRM_KINDS),
            "plugins": bool(v.get("sidebar_enabled")),
            "plugins_label": _sidebar_label(v),
        }

    @router.get(f"{prefix}/api/sidebar", include_in_schema=False)
    async def sidebar(user=Depends(_active_user)):
        # Schlank für loader.js (P01): nur ob der Eintrag erscheint und wie er heißt. Das Skript fragt
        # alle fünf Minuten nach, /api/me wäre dafür zu teuer (Gruppen, Zuständigkeiten, Katalog).
        v, _ = await _settings()
        return {"enabled": bool(v.get("sidebar_enabled")), "label": _sidebar_label(v)}

    # ---- Konnektor-Katalog ----
    @router.get(f"{prefix}/api/connectors", include_in_schema=False)
    async def connectors(user=Depends(_active_user)):
        v, _ = await _settings()
        if not _kind_enabled("connector", v):
            raise HTTPException(status_code=403, detail="Der Konnektor-Katalog ist deaktiviert.")
        return {"items": await _catalog(user, v), "persistent": _persistent_connections()}

    @router.put(f"{prefix}/api/connectors/meta", include_in_schema=False)
    async def connector_meta(request: Request, body: ConnectorMetaBody, user=Depends(_active_user)):
        _require_write_auth(request)
        if not _is_admin_reviewer(user):
            raise HTTPException(status_code=403, detail="Nur Admins pflegen den Katalog.")
        conns = await _connections()
        if body.key not in {_conn_key(c, i)[0] for i, c in enumerate(conns)}:
            raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
        data = body.model_dump(exclude={"key"})
        await _save_conn_meta(body.key, data, user.id)
        _chat_reset()  # Suchbegriffe und chat_hint wirken auf dieser Replica sofort, sonst nach CHAT_INDEX_TTL
        _audit("connector_meta", {"kind": "connector", "target_type": "connector", "target_id": body.key,
                                  "name": json.dumps(data, ensure_ascii=False)[:500]}, user)
        return {"ok": True}

    @router.get(f"{prefix}/api/my-items", include_in_schema=False)
    async def my_items(user=Depends(_active_user)):
        v, _ = await _settings()
        shareable = _share_types(v)
        names = await _audience_names()
        items = []
        for it in await _owned_items(user):
            shared = [{"type": t, "id": i, "name": names.get((t, i), i)} for t, i, _ in it["grants"] if t in ("group", "team")]
            public = any(i == "*" for _, i, _ in it["grants"])
            entry = {"type": it["type"], "id": it["id"], "name": it["name"], "audience": shared, "public": public,
                     "shareable": it["type"] in shareable}
            if it["type"] == "model" and v.get("share_mode", "copy") == "copy":
                try:
                    pub = await _release_of(it["id"])
                except LookupError:
                    pub, entry["shareable"], entry["blocked"] = None, False, f"ID {_release_id(it['id'])} fremd belegt"
                if pub is not None:
                    entry["published"] = {
                        "id": pub.id, "version": _release_meta(pub).get("version"),
                        "audience": [{"type": t, "id": i, "name": names.get((t, i), i)}
                                     for t, i, _ in _grant_tuples(pub.access_grants) if t in ("group", "team")]}
            items.append(entry)
        return {"items": items}
