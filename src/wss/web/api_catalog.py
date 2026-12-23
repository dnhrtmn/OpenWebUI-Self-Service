"""Katalog (ab 2.0): Suche, Details und Hinzufügen für alle; Pflege für Admins und die Anbietergruppe."""

from fastapi import Depends, HTTPException, Query, Request

from ..core import _STATE, ITEM_EFFECT, ITEM_LABEL, ITEM_TYPES, LIMIT_STATES
from ..db import T
from ..settings import _kind_enabled, _settings
from ..access import _access_reviewers, _admin_user_ids, _audience_names, _member_ids, _user_audiences
from ..security import _audit, _rate_limit, _require_write_auth
from ..connectors import _conn_metas
from ..notify import _inbox
from ..submit import _create_request, _submit_connector
from ..catalog import (
    _baseline, _can_maintain, _candidates, _cat_delete, _cat_get, _cat_insert, _cat_list, _cat_update, _check_entry,
    _eligible, _entry_public, _is_provider, _matches, _object, _object_details, _open_access_requests,
    _outside_visibility, _provider_ctx, _provider_of, _states, _trust_issue, _visible,
)
from .schemas import CatalogEntryBody, InstallBody
from .common import _active_user

REVIEW_PENDING = "Der Eintrag wird gerade neu geprüft. Hinzufügen ist bis dahin nicht möglich."


async def _catalog_on() -> dict:
    v, _ = await _settings()
    if not _kind_enabled("access", v):
        raise HTTPException(status_code=403, detail="Der Katalog ist deaktiviert.")
    return v


def _clean_tags(tags) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        t = " ".join(str(t).split())[:30]
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[:10]


def _clean_entry(body: CatalogEntryBody, pctx: dict, names: dict) -> dict:
    """Felder eines Eintrags prüfen. Anbieter wählen eine eigene Anbietergruppe, Admins eine der
    Anbietergruppen oder keine (dann entscheidet die zentrale Freigabe)."""
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(status_code=400, detail="Titel fehlt.")
    pg = body.provider_group_id.strip() or None
    if pctx["admin"]:
        if pg and pg not in pctx["providers"]:
            raise HTTPException(status_code=400, detail="Die Anbietergruppe steht nicht in catalog_provider_group_ids.")
    elif pg not in pctx["groups"]:
        raise HTTPException(status_code=403, detail="Bitte eine eigene Anbietergruppe wählen.")
    vis = [x.strip() for x in body.visibility if x.strip()]
    if "*" in vis:
        vis = ["*"]
    else:
        unknown = [g for g in vis if ("group", g) not in names]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unbekannte Gruppe: {', '.join(unknown[:5])}.")
        vis = list(dict.fromkeys(vis))
    return {"title": title, "summary": " ".join(body.summary.split()), "description": body.description.strip(),
            "category": " ".join(body.category.split()), "tags": _clean_tags(body.tags), "provider_group_id": pg,
            "visibility": vis, "version": body.version.strip(), "status": body.status}


def _cat_audit(rec: dict) -> dict:
    return {"kind": "catalog", "id": rec["id"], "name": rec.get("title"), "target_type": rec.get("item_type"),
            "target_id": rec.get("object_id"), "status": rec.get("status")}


def _routes_catalog(router, prefix: str) -> None:
    """Katalog: Suche, Details, Hinzufügen; Pflege unter /api/admin/catalog."""
    @router.get(f"{prefix}/api/catalog", include_in_schema=False)
    async def catalog_search(q: str = "", item_type: str = Query("", alias="type"), category: str = "",
                             page: int = 1, per_page: int = 24, user=Depends(_active_user)):
        v = await _catalog_on()
        member = await _member_ids(user)
        visible = [e for e in await _cat_list() if _visible(e, member)]
        hits = [e for e in visible if _matches(e, q[:200], item_type, category)]
        page, per_page = max(1, page), min(max(1, per_page), 100)
        rows = hits[(page - 1) * per_page: page * per_page]
        states = await _states(user, rows, member)
        names = await _audience_names()
        counts = {t: sum(1 for e in visible if e["item_type"] == t) for t in ITEM_TYPES}
        return {"items": [_entry_public(e, names, state=states[e["id"]]) for e in rows], "total": len(hits),
                "page": page, "per_page": per_page,
                "categories": sorted({e["category"] for e in visible if e["category"]}, key=str.lower),
                "types": [{"id": t, "label": ITEM_LABEL[t], "count": n} for t, n in counts.items() if n],
                "connector_requests": _kind_enabled("connector", v)}

    @router.get(f"{prefix}/api/catalog/{{entry_id}}", include_in_schema=False)
    async def catalog_detail(entry_id: str, user=Depends(_active_user)):
        v = await _catalog_on()
        pctx = await _provider_ctx(user, v)
        e = await _cat_get(entry_id)
        if e is None or not (_visible(e, pctx["member"]) or _can_maintain(pctx, e)):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        obj = await _object(e["item_type"], e["object_id"])
        review = await _check_entry(e, v, obj) if e["status"] == "published" else e.get("review_reason")  # S03
        names = await _audience_names()
        out = _entry_public(e, names, state=(await _states(user, [e], pctx["member"]))[e["id"]], full=True)
        out["object"] = await _object_details(user, e["item_type"], e["object_id"], obj, v)
        out["effect"] = f"„{e['title']}“ {ITEM_EFFECT.get(e['item_type'], 'ist nutzbar')}."
        reason = None
        if e["status"] != "published":
            reason = "Der Eintrag ist nicht veröffentlicht."
        elif obj is None:
            reason = "Das Objekt existiert nicht mehr."
        elif review:
            reason = REVIEW_PENDING
        elif e["item_type"] == "connector":
            if not _kind_enabled("connector", v):
                reason = "Zugriffsanträge auf Konnektoren sind deaktiviert."
            elif not out["object"].get("requestable", True):
                reason = out["object"].get("not_requestable_reason")
        # Zielgruppen nur innerhalb der Sichtbarkeit (S01), Konnektoren nur Gruppen
        auds = [a for a in await _user_audiences(user) if not _outside_visibility(e, [a])
                and (e["item_type"] != "connector" or a["type"] == "group")]
        out["install"] = {"possible": reason is None, "reason": reason, "groups_only": e["item_type"] == "connector",
                          "audiences": auds, "groups_limited": "*" not in (e.get("visibility") or [])}
        out["can_maintain"] = _can_maintain(pctx, e)
        if out["can_maintain"]:
            out.update({k: x for k, x in _entry_public(e, names, maint=True).items() if k not in out})
            out["review_reason"] = review
        return out

    @router.post(f"{prefix}/api/catalog/{{entry_id}}/install", include_in_schema=False)
    async def catalog_install(request: Request, entry_id: str, body: InstallBody, user=Depends(_active_user)):
        # Phase 1: Hinzufügen ist immer ein Antrag. Er geht an die Anbietergruppe des Eintrags,
        # bei Konnektoren an die Zuständigen wie im Reiter Konnektoren.
        _require_write_auth(request)
        v = await _catalog_on()
        await _rate_limit(request, user, "write", v)
        member = await _member_ids(user)
        e = await _cat_get(entry_id)
        if e is None or not _visible(e, member):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        if not body.justification.strip():
            raise HTTPException(status_code=400, detail="Begründung fehlt.")
        desc = f"Aus dem Katalog: {e['title']}" + (f", Version {e['version']}" if e.get("version") else "")
        if await _check_entry(e, v):  # geprüfter Stand (S03), markiert den Eintrag bei einer Abweichung
            raise HTTPException(status_code=409, detail=REVIEW_PENDING)
        if _outside_visibility(e, body.audience):  # S01: nur Zielgruppen, die den Eintrag sehen dürfen
            raise HTTPException(status_code=400, detail="Nur Gruppen, die den Eintrag sehen dürfen. Teams nur bei Einträgen, "
                                                        "die für alle sichtbar sind.")
        if e["item_type"] == "connector":
            if not _kind_enabled("connector", v):
                raise HTTPException(status_code=403, detail="Zugriffsanträge auf Konnektoren sind deaktiviert.")
            rec = await _submit_connector(user, e["object_id"], body.audience, description=desc,
                                          justification=body.justification, source="catalog", v=v,
                                          extra={"catalog_id": e["id"]})  # S04: Katalogbedingungen bei der Freigabe
            return {"ok": True, "id": rec["id"], "kind": "connector"}
        personal = not body.audience
        if personal:
            if (await _states(user, [e], member))[e["id"]] == "added":
                raise HTTPException(status_code=409, detail="Sie haben bereits Zugriff.")
        else:
            own = {(a["type"], a["id"]) for a in await _user_audiences(user)}
            if any((a.type, a.id) not in own for a in body.audience):
                raise HTTPException(status_code=400, detail="Nur eigene Gruppen und Teams können gewählt werden.")
        rec = await _create_request(
            user, kind="access", name=e["title"], description=desc, justification=body.justification,
            audience=body.audience, source="catalog", v=v, target_type=e["item_type"], target_id=e["id"],
            payload={"catalog_id": e["id"], "object_id": e["object_id"], "personal": personal,
                     "provider_group_id": e.get("provider_group_id"), "version": e.get("version") or ""},
            conflicts=[((T.c.kind == "access", T.c.target_id == e["id"], T.c.user_id == user.id,
                         T.c.status.in_(LIMIT_STATES)), "Für diesen Eintrag läuft bereits ein Antrag von Ihnen.")])
        return {"ok": True, "id": rec["id"], "kind": "access"}

    # ---- Pflege: Admins alle Einträge, die Anbietergruppe ihre eigenen ----
    async def _maintainer(user) -> tuple[dict, dict]:
        v = await _catalog_on()
        pctx = await _provider_ctx(user, v)
        if not _is_provider(pctx):
            raise HTTPException(status_code=403, detail="Den Katalog pflegen Admins und die Anbietergruppe.")
        return v, pctx

    @router.get(f"{prefix}/api/admin/catalog", include_in_schema=False)
    async def catalog_admin(user=Depends(_active_user)):
        _v, pctx = await _maintainer(user)
        names = await _audience_names()
        entries = await _cat_list()
        provider_ids = pctx["providers"] if pctx["admin"] else pctx["groups"]
        return {
            "items": [_entry_public(e, names, maint=True) for e in entries if _can_maintain(pctx, e)],
            "provider_groups": sorted(({"id": g, "name": names.get(("group", g), g)} for g in provider_ids),
                                      key=lambda x: x["name"].lower()),
            "provider_required": not pctx["admin"],
            "groups": sorted(({"id": i, "name": n} for (t, i), n in names.items() if t == "group"),
                             key=lambda x: x["name"].lower()),
            "types": [{"id": t, "label": ITEM_LABEL[t]} for t in ITEM_TYPES],
            "categories": sorted({e["category"] for e in entries if e["category"]}, key=str.lower),
        }

    @router.get(f"{prefix}/api/admin/catalog/candidates", include_in_schema=False)
    async def catalog_candidates(item_type: str = Query("model", alias="type"), user=Depends(_active_user)):
        v, _pctx = await _maintainer(user)
        if item_type not in ITEM_TYPES:
            raise HTTPException(status_code=400, detail="Unbekannter Inhaltstyp.")
        return {"items": await _candidates(user, item_type, v)}

    @router.post(f"{prefix}/api/admin/catalog", include_in_schema=False)
    async def catalog_create(request: Request, body: CatalogEntryBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, pctx = await _maintainer(user)
        await _rate_limit(request, user, "write", v)
        values = _clean_entry(body, pctx, await _audience_names())
        oid = body.object_id.strip()
        obj = await _object(body.item_type, oid)
        if obj is None:
            raise HTTPException(status_code=404, detail="Objekt nicht gefunden.")
        metas = await _conn_metas() if body.item_type == "connector" else {}
        reason = await _eligible(user, body.item_type, oid, obj, v, await _admin_user_ids(), metas)
        if reason:
            raise HTTPException(status_code=403, detail=reason)
        rec = await _cat_insert({"item_type": body.item_type, "object_id": oid, "open_for": [], "review_reason": None,
                                 "baseline": _baseline(body.item_type, obj, user.id), **values}, user.id)
        _audit("catalog_publish", _cat_audit(rec), user, change="created", provider_group_id=rec["provider_group_id"],
               visibility=rec["visibility"], version=rec["version"])
        return {"ok": True, "id": rec["id"]}

    @router.put(f"{prefix}/api/admin/catalog/{{entry_id}}", include_in_schema=False)
    async def catalog_update(request: Request, entry_id: str, body: CatalogEntryBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, pctx = await _maintainer(user)
        await _rate_limit(request, user, "write", v)
        e = await _cat_get(entry_id)
        if e is None or not _can_maintain(pctx, e):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        if body.item_type != e["item_type"] or (body.object_id.strip() and body.object_id.strip() != e["object_id"]):
            raise HTTPException(status_code=400, detail="Art und Objekt eines Eintrags lassen sich nicht ändern.")
        values = _clean_entry(body, pctx, await _audience_names())
        obj = await _object(e["item_type"], e["object_id"])
        if values["status"] == "published":
            if obj is None:
                raise HTTPException(status_code=409, detail="Das Objekt existiert nicht mehr, der Eintrag kann nicht veröffentlicht werden.")
            admins = await _admin_user_ids()
            metas = await _conn_metas() if e["item_type"] == "connector" else {}
            if body.reconfirm:  # S03: erneut geprüft, nur wer das Objekt auch aufnehmen dürfte
                reason = await _eligible(user, e["item_type"], e["object_id"], obj, v, admins, metas)
                if reason:
                    raise HTTPException(status_code=403, detail=reason)
                values.update(baseline=_baseline(e["item_type"], obj, user.id), review_reason=None)
            else:
                issue = await _trust_issue(e, obj, v, admins, metas)
                if issue:
                    raise HTTPException(status_code=409, detail=f"{issue} Bitte das Objekt prüfen und mit „Objekt erneut "
                                                                 "geprüft“ speichern.")
                values["review_reason"] = None
                if not e.get("baseline"):  # angelegt mit 2.0.0-phase1: aktuellen Stand übernehmen
                    values["baseline"] = _baseline(e["item_type"], obj, user.id)
        rec = await _cat_update(entry_id, values, user.id)
        old_pg, new_pg = _provider_of(e, v), _provider_of(rec, v)
        if old_pg != new_pg:  # S02: offene Anträge liegen ab jetzt bei der neuen Zuständigkeit
            open_ = await _open_access_requests(entry_id)
            if open_:
                what = "Ein offener Antrag" if len(open_) == 1 else f"{len(open_)} offene Anträge"
                await _inbox(await _access_reviewers(new_pg, v),
                             f"{what} auf „{rec['title']}“ {'liegt' if len(open_) == 1 else 'liegen'} jetzt bei Ihnen. Prüfung unter "
                                  f"{_STATE['prefix']}#review", f"wss:catalog:{entry_id}:provider:{new_pg}:{rec['updated_at']}", v)
        _audit("catalog_publish", _cat_audit(rec), user, change="updated",
               before={k: e.get(k) for k in ("status", "visibility", "provider_group_id", "version", "review_reason")},
               reconfirmed=bool(body.reconfirm),
               provider_group_id=rec["provider_group_id"], visibility=rec["visibility"], version=rec["version"])
        return {"ok": True, "id": entry_id}

    @router.delete(f"{prefix}/api/admin/catalog/{{entry_id}}", include_in_schema=False)
    async def catalog_delete(request: Request, entry_id: str, user=Depends(_active_user)):
        # Entfernt nur den Eintrag. Erteilte Zugriffe bleiben, offene Anträge darauf lassen sich nur noch ablehnen.
        _require_write_auth(request)
        _v, pctx = await _maintainer(user)
        e = await _cat_get(entry_id)
        if e is None or not _can_maintain(pctx, e):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        await _cat_delete(entry_id)
        _audit("catalog_delete", _cat_audit(e), user)
        return {"ok": True}
