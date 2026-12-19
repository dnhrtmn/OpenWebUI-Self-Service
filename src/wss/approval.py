"""Freigeben und Ablehnen.

Prüfung zum Freigabezeitpunkt (_precheck), atomarer Wechsel nach approving, Ausführung über
HANDLERS, bei Fehlern Status failed (erneut freigebbar)."""

from typing import Optional

from fastapi import HTTPException, Request

from open_webui.models.users import Users

from .core import ADMIN_KINDS, CONFIRM_KINDS, OPEN_STATES, VERIFIED_ROLES, log, _now
from .db import _get, _transition
from .settings import _kind_enabled
from .access import _audience_names, _clean_audience, _decide_ctx, _grant_tuples, _member_ids, _share_types, _user_audiences
from .security import _audit, _sha256_of
from .analysis.skill import _analyze_skill
from .analysis.run import _run_analysis
from .notify import _describe, _inbox
from .kinds.knowledge import _do_knowledge
from .kinds.share import _do_share, _release_of, _snapshot_sha
from .kinds.tool import _do_tool
from .kinds.skill import _do_skill
from .kinds.connector import _connector_status, _do_connector
from .kinds.access import _do_access
from .catalog import _cat_get, _check_entry, _object, _outside_visibility, _provider_of, _visible


async def _fail(req_id: str, claimed: dict, approver, detail: str, status_code: int = 500):
    payload = {k: x for k, x in (claimed.get("payload") or {}).items() if k != "interrupted"}
    failed = await _transition(req_id, ("approving",), {"status": "failed", "payload": payload})
    _audit("failed", failed or claimed, approver, detail=detail)
    raise HTTPException(status_code=status_code, detail=f"{detail} Der Antrag steht auf „Fehler“ und kann erneut freigegeben werden.")


async def _cross_departments(rec: dict, final: list, resp: dict, names: dict) -> list[str]:
    """Zuständige, wenn die Kopie nach dieser Freigabe mehr als einen Fachbereich erreicht, sonst [] (S28).

    Gezählt werden die neue Zielgruppe und alle, die die veröffentlichte Kopie schon nutzen. Gruppen
    ohne Zuordnung, Teams und einzelne Personen zählen als zentrale Zuständigkeit.
    """
    try:
        pub = await _release_of(rec["target_id"])
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    reach = {(a["type"], a["id"]) for a in final}
    if pub is not None:
        reach |= {(t, i) for t, i, _ in _grant_tuples(getattr(pub, "access_grants", None) or [])}
    owners = {resp.get(("group", i)) if t == "group" else None for t, i in reach}
    if len(owners) <= 1:
        return []
    return sorted(names.get(("group", o), o) if o else "zentral" for o in owners)


HANDLERS = {"knowledge": _do_knowledge, "share": _do_share, "tool": _do_tool, "skill": _do_skill,
            "connector": _do_connector, "access": _do_access}


async def _precheck(approver, rec: dict, audience: Optional[list], v: dict) -> list:
    """Alles, was beim Antrag galt, zum Freigabezeitpunkt erneut prüfen (S07, S08, S15).

    Liefert die endgültige Zielgruppe. Bei Abweichung 403/409, der Antrag bleibt unverändert offen.
    """
    kind = rec["kind"]
    if not _kind_enabled(kind, v):
        raise HTTPException(status_code=403, detail="Diese Antragsart ist deaktiviert. Freigabe nicht möglich.")
    if kind == "share" and rec.get("target_type") not in _share_types(v):
        raise HTTPException(status_code=403, detail="Dieser Freigabetyp ist deaktiviert (share_types).")
    requester = await Users.get_user_by_id(rec["user_id"])
    if requester is None or requester.role not in VERIFIED_ROLES:
        raise HTTPException(status_code=409, detail="Antragsteller:in existiert nicht mehr oder ist gesperrt. Bitte ablehnen.")

    names = await _audience_names()
    requested = [a for a in rec.get("audience") or []]
    requested_keys = {(a["type"], a["id"]) for a in requested}
    if audience is None:
        gone = [a["id"] for a in requested if (a["type"], a["id"]) not in names]
        if gone:
            raise HTTPException(status_code=409, detail=f"Zielgruppe existiert nicht mehr: {', '.join(gone)}. Bitte abwählen.")
        final = _clean_audience(requested, set(names))
    else:
        final = _clean_audience(audience, set(names))
        extra = [a for a in final if (a["type"], a["id"]) not in requested_keys]
        if extra and approver.role != "admin":
            raise HTTPException(status_code=403, detail="Approver dürfen Zielgruppen nur einschränken. Erweitern dürfen nur Admins.")
    # Mitgliedschaft der antragstellenden Person in den beantragten Zielgruppen (von Admins ergänzte ausgenommen)
    member = {(a["type"], a["id"]) for a in await _user_audiences(requester)}
    lost = [names.get((a["type"], a["id"]), a["id"]) for a in final
            if (a["type"], a["id"]) in requested_keys and (a["type"], a["id"]) not in member]
    if lost:
        raise HTTPException(status_code=409, detail=f"Antragsteller:in ist nicht mehr Mitglied in: {', '.join(lost)}. "
                                                     "Zielgruppe abwählen oder Antrag ablehnen.")

    payload = rec.get("payload") or {}
    if kind in ("knowledge", "share") and not (approver.role == "admin" and v["admins_can_approve"]):
        # Zuständigkeit je Zielgruppe (S15, ab 0.8): zugeordnete Gruppen entscheidet der Fachbereich,
        # alle anderen die zentralen Approver.
        ctx = await _decide_ctx(approver, v)
        foreign = []
        cross = await _cross_departments(rec, final, ctx["resp"], names) if kind == "share" and payload.get("mode") == "copy" else []
        if cross:
            # Die veröffentlichte Kopie erreicht mehrere Fachbereiche (S28): Eine neue Version änderte das
            # Modell auch für die anderen. Das entscheidet die zentrale Freigabe, nicht ein Fachbereich.
            if not ctx["central"]:
                raise HTTPException(status_code=403, detail=f"Das Modell erreicht mehrere Fachbereiche ({', '.join(cross)}). "
                                                             "Diese Freigabe entscheidet die zentrale Freigabe.")
        for a in final if not cross else []:
            owners = ctx["resp"].get(("group", a["id"])) if a["type"] == "group" else None
            if not (owners in ctx["member"] if owners else ctx["central"]):
                foreign.append(names.get((a["type"], a["id"]), a["id"]))
        if foreign:
            raise HTTPException(status_code=403, detail=f"Für {', '.join(foreign)} entscheidet ein anderer Fachbereich bzw. "
                                                         "die zentrale Freigabe. Zielgruppe abwählen.")
        if not final and not ctx["central"]:
            raise HTTPException(status_code=403, detail="Anträge ohne Zielgruppe entscheidet die zentrale Freigabe.")

    if kind == "share" and not final:
        raise HTTPException(status_code=400, detail="Mindestens eine Zielgruppe nötig.")
    if kind == "share" and payload.get("mode") == "copy":
        if payload.get("snapshot_sha256") != _snapshot_sha(payload.get("snapshot") or {}):
            raise HTTPException(status_code=409, detail="Stand wurde nach dem Einreichen verändert. Bitte ablehnen.")
        if v.get("publisher_user_id") and await Users.get_user_by_id(v["publisher_user_id"]) is None:
            raise HTTPException(status_code=409, detail="publisher_user_id verweist auf keine vorhandene Person.")
    if kind == "connector":
        _, reason = await _connector_status(rec["target_id"])
        if reason:
            raise HTTPException(status_code=409, detail=reason)
        if payload.get("catalog_id"):  # aus dem Katalog beantragt (S04): Katalogbedingungen gelten weiter
            await _precheck_catalog(rec, requester, final, payload, v, item_type="connector", object_id=rec["target_id"])
        if not payload.get("personal") and not [a for a in final if a["type"] == "group"]:
            raise HTTPException(status_code=400, detail="Mindestens eine Gruppe nötig.")
    if kind == "access":
        await _precheck_access(approver, rec, requester, final, payload, v)
    if kind in ADMIN_KINDS:
        if payload.get("sha256") and payload["sha256"] != _sha256_of(kind, payload):
            raise HTTPException(status_code=409, detail="Inhalt wurde nach dem Einreichen verändert. Bitte ablehnen.")
        if kind == "skill":
            check = await _run_analysis(_analyze_skill, payload.get("files") or [], v)
            if not check["ok"]:
                raise HTTPException(status_code=409, detail=f"Skill entspricht nicht mehr den Regeln: {check['error']}")
    return final


async def _precheck_catalog(rec: dict, requester, final: list, payload: dict, v: dict, *, item_type: str,
                            object_id: str) -> dict:
    """Katalog (ab 2.0), für access und für Konnektor-Anträge aus dem Katalog: Eintrag veröffentlicht,
    unverändert zugeordnet, im geprüften Stand (S03), für die Person sichtbar, Zielgruppen innerhalb der
    Sichtbarkeit (S01). Liefert den Eintrag."""
    entry = await _cat_get(payload.get("catalog_id"))
    if entry is None or entry["status"] != "published":
        raise HTTPException(status_code=409, detail="Der Katalogeintrag ist nicht mehr veröffentlicht. Bitte ablehnen.")
    if entry["item_type"] != item_type or entry["object_id"] != object_id:
        raise HTTPException(status_code=409, detail="Der Katalogeintrag verweist inzwischen auf ein anderes Objekt. Bitte ablehnen.")
    obj = await _object(entry["item_type"], entry["object_id"])
    if obj is None:
        raise HTTPException(status_code=409, detail="Das Objekt zum Katalogeintrag existiert nicht mehr. Bitte ablehnen.")
    reason = await _check_entry(entry, v, obj)
    if reason:
        raise HTTPException(status_code=409, detail=f"Der Katalogeintrag muss neu geprüft werden: {reason}")
    if not _visible(entry, await _member_ids(requester)):
        raise HTTPException(status_code=409, detail="Der Eintrag ist für die antragstellende Person nicht mehr sichtbar. Bitte ablehnen.")
    outside = _outside_visibility(entry, final)
    if outside:
        names = await _audience_names()
        raise HTTPException(status_code=409, detail="Diese Zielgruppen dürfen den Eintrag nicht sehen: "
                            + ", ".join(names.get((a["type"], a["id"]), a["id"]) for a in outside) + ". Abwählen oder ablehnen.")
    return entry


async def _precheck_access(approver, rec: dict, requester, final: list, payload: dict, v: dict) -> None:
    """Katalog (ab 2.0): Katalogbedingungen, dazu die Zuständigkeit der aktuellen Anbietergruppe (S02, S05)."""
    entry = await _precheck_catalog(rec, requester, final, payload, v, item_type=rec.get("target_type"),
                                    object_id=payload.get("object_id"))
    pg = _provider_of(entry, v)
    if approver.role != "admin":
        ctx = await _decide_ctx(approver, v)
        if not (pg in ctx["providers"] if pg else ctx["central"]):
            raise HTTPException(status_code=403, detail="Über diesen Eintrag entscheidet seine Anbietergruppe.")
    if not payload.get("personal") and not final:
        raise HTTPException(status_code=400, detail="Mindestens eine Gruppe oder ein Team nötig.")


async def _approve(request: Request, approver, rec: dict, comment: str, audience: Optional[list], v: dict,
                   confirm: bool = False):
    req_id = rec["id"]
    if rec["user_id"] == approver.id and not v["allow_self_approval"]:
        raise HTTPException(status_code=403, detail="Vier-Augen-Prinzip: eigener Antrag kann nicht freigegeben werden.")
    if rec["kind"] in CONFIRM_KINDS and not confirm:
        raise HTTPException(status_code=400, detail="Bitte bestätigen, dass Inhalt und alle Hinweise geprüft wurden.")
    final_audience = await _precheck(approver, rec, audience, v)

    claimed = await _transition(
        req_id, OPEN_STATES,
        {"status": "approving", "decided_by": approver.id, "decided_at": _now(),
         "decision_comment": (comment or "")[:2000], "audience": final_audience},
    )
    if claimed is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")

    try:
        result = await HANDLERS[claimed["kind"]](request, approver, claimed, final_audience, v)
    except HTTPException as e:  # z. B. Tool-ID vergeben, Modul lädt nicht
        log.warning("self-service: Freigabe %s fehlgeschlagen: %s", req_id, e.detail)
        await _fail(req_id, claimed, approver, f"Anlage fehlgeschlagen: {e.detail}.", status_code=400)
    except (LookupError, PermissionError) as e:
        await _fail(req_id, claimed, approver, str(e), status_code=409)
    except Exception as e:
        log.exception("self-service: Freigabe %s fehlgeschlagen: %s", req_id, e)
        await _fail(req_id, claimed, approver, "Anlage fehlgeschlagen.")

    done = await _transition(req_id, ("approving",), {"status": "approved", **result["values"]})
    if done is None:  # z. B. vom Abgleich nach sehr langer Laufzeit auf "failed" gesetzt; erneute Freigabe ist idempotent
        log.warning("self-service: Status von %s wurde während der Freigabe geändert", req_id)
        return await _get(req_id) or claimed
    changed = {(a["type"], a["id"]) for a in final_audience} != {(a["type"], a["id"]) for a in rec.get("audience") or []}
    _audit("approved", done, approver, **({"audience_requested": rec.get("audience")} if changed else {}))
    await _inbox({claimed["user_id"]}, result["message"], f"wss:{req_id}:approved", v)
    return done


async def _reject(approver, rec: dict, comment: str, v: dict):
    done = await _transition(
        rec["id"], OPEN_STATES,
        {"status": "rejected", "decided_by": approver.id, "decided_at": _now(), "decision_comment": (comment or "")[:2000]},
    )
    if done is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
    _audit("rejected", done, approver)
    await _inbox(
        {done["user_id"]},
        f"Ihr Antrag auf {_describe(done)} wurde abgelehnt. {('Begründung: ' + comment) if comment else ''}",
        f"wss:{rec['id']}:rejected",
        v,
    )
    return done
