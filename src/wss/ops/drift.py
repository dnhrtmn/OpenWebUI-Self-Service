"""Drift-Erkennung: geteilte Modelle und Skills (S03) sowie Konnektor-Grants (K2)."""

from ..core import log, _now
from ..db import T, _list, _set_values, _transition
from ..access import _admin_user_ids, _approver_user_ids, _grants
from ..security import _audit
from ..items import _get_item
from ..connectors import _conn_config, _conn_key, _connections
from ..notify import _describe, _inbox
from ..fingerprint import _item_hash
from ..kinds.connector import _connector_wanted


async def _check_share_drift(target_type: str, target_id: str, v: dict) -> int:
    from open_webui.models.access_grants import AccessGrants

    # Freigaben im Kopie-Modus (ab 0.8) hängen an der veröffentlichten Kopie, nicht am Original.
    recs = [r for r in await _list(T.c.kind == "share", T.c.target_type == target_type, T.c.status == "approved", limit=5000)
            if ((r.get("payload") or {}).get("published_id") or r["target_id"]) == target_id]
    if not recs:
        return 0
    item = await _get_item(target_type, target_id)
    if item is None:
        return 0
    h = _item_hash(target_type, item)
    n = 0
    for rec in recs:
        p = dict(rec.get("payload") or {})
        if not p.get("baseline"):  # Freigaben vor 0.7: Fingerabdruck beim ersten Abgleich nachtragen
            p.update(baseline=h, baseline_at=_now(), baseline_source="nachgetragen")
            await _set_values(rec["id"], {"payload": p})
            continue
        if p["baseline"] == h:
            continue
        owner_and_approvers = {rec["user_id"]} | await _approver_user_ids(v)
        if v.get("share_drift_action", "revoke") == "revoke":
            p["drift"] = {"at": _now(), "hash": h, "action": "revoked"}
            done = await _transition(rec["id"], ("approved",), {"status": "revoked", "payload": p})
            if not done:
                continue
            granted = p.get("granted")
            if granted is None:  # Freigaben vor 0.7: beantragte Lesezugriffe
                granted = _grants(rec.get("audience") or [])
            for g in granted:
                try:
                    await AccessGrants.revoke_access(target_type, target_id, g["principal_type"], g["principal_id"],
                                                     g.get("permission", "read"))  # target_id = ggf. die Kopie
                except Exception as e:
                    log.warning("self-service: Grant nicht entzogen: %s", e)
            _audit("revoked_drift", done, None, revoked=granted)
            await _inbox(owner_and_approvers, f"{_describe(rec)}: Das Objekt wurde nach der Freigabe geändert. "
                         "Die Freigabe wurde entzogen. Für die neue Fassung bitte erneut beantragen.",
                         f"wss:{rec['id']}:revoked", v)
        else:
            if (p.get("drift") or {}).get("hash") == h:
                continue
            p["drift"] = {"at": _now(), "hash": h, "action": "notified"}
            await _set_values(rec["id"], {"payload": p})
            _audit("drift_notified", rec, None)
            await _inbox(owner_and_approvers, f"{_describe(rec)}: Das Objekt wurde nach der Freigabe geändert. "
                         "Die Freigabe besteht weiter, bitte prüfen.", f"wss:{rec['id']}:drift:{h[:12]}", v)
        n += 1
    return n


async def _sweep_share_drift(v: dict) -> int:
    targets = {(r["target_type"], (r.get("payload") or {}).get("published_id") or r["target_id"]) for r in
               await _list(T.c.kind == "share", T.c.status == "approved", limit=5000)}
    n = 0
    for tt, tid in targets:
        try:
            n += await _check_share_drift(tt, tid, v)
        except Exception as e:
            log.warning("self-service: Drift-Prüfung %s/%s fehlgeschlagen: %s", tt, tid, e)
    return n


async def _check_connector_grants(v: dict) -> int:
    """Über den Self-Service gesetzte Konnektor-Grants, die nicht mehr existieren, melden – nie wiederherstellen."""
    recs = await _list(T.c.kind == "connector", T.c.status == "approved", limit=5000)
    if not recs:
        return 0
    by_key = {_conn_key(c, i)[0]: _conn_config(c) for i, c in enumerate(await _connections())}
    n = 0
    for rec in recs:
        p = dict(rec.get("payload") or {})
        wanted = p.get("granted") or _connector_wanted(rec, rec.get("audience") or [])
        cfg = by_key.get(rec["target_id"])
        have = {(g.get("principal_type"), g.get("principal_id")) for g in (cfg or {}).get("access_grants") or []}
        missing = [g for g in wanted if (g["principal_type"], g["principal_id"]) not in have]
        if not missing:
            continue
        p["missing"] = {"at": _now(), "grants": missing}
        done = await _transition(rec["id"], ("approved",), {"status": "revoked", "payload": p})
        if not done:
            continue
        n += 1
        _audit("revoked_externally", done, None, missing=missing)
        await _inbox(await _admin_user_ids() | {rec["user_id"]},
                     f"{_describe(rec)}: Die Freigabe ist in den Verbindungen nicht mehr vorhanden (entfernt oder "
                     "überschrieben). Sie wird nicht automatisch wiederhergestellt, bei Bedarf bitte neu beantragen.",
                     f"wss:{rec['id']}:revoked", v)
    return n
