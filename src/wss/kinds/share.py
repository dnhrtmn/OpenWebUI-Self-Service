"""Eigene Modelle und Skills mit Gruppen oder Teams teilen.

share_mode copy (Standard ab 0.8): versionierte, geprüfte Kopie mit der ID <Original-ID>-freigabe,
das Original bleibt privat. share_mode grant: das Original selbst freigeben (Verhalten bis 0.7)."""

import difflib
import hashlib
import json
from typing import Optional

from fastapi import Request

from open_webui.events import EVENTS, publish_event

from ..core import RELEASE_SUFFIX, SOURCE, TARGET_LABEL, log, _now
from ..db import T, _list, _set_values
from ..settings import _settings
from ..access import _grant_each, _grant_tuples, _grants
from ..items import _get_item
from ..notify import _describe
from ..fingerprint import _dump, _item_hash


def _snapshot(item) -> dict:
    """Stand des Originals beim Einreichen. Veröffentlicht wird genau dieser Stand."""
    meta = {k: val for k, val in _dump(getattr(item, "meta", None)).items() if k != "self_service"}
    return {"name": item.name, "base_model_id": getattr(item, "base_model_id", None),
            "params": _dump(getattr(item, "params", None)), "meta": meta}


def _snapshot_sha(snap: dict) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _release_id(model_id: str) -> str:
    return f"{model_id}{RELEASE_SUFFIX}"


def _release_meta(model) -> dict:
    return (_dump(getattr(model, "meta", None)) or {}).get("self_service") or {}


async def _release_of(model_id: str):
    """Veröffentlichte Kopie zu einem Original, None wenn es keine gibt.

    LookupError, wenn die ID fremd belegt ist oder die Kopie nicht dem Veröffentlichungskonto gehört
    (S29). Zulässige Owner: publisher_user_id oder wer eine Freigabe dieser Kopie entschieden hat
    (Rückfall ohne Service-Konto). Wer das Modell <ID>-freigabe vorab selbst anlegt, behielte sonst
    Schreibrechte an der geprüften Fassung.
    """
    from open_webui.models.models import Models

    pub = await Models.get_model_by_id(_release_id(model_id))
    if pub is None:
        return None
    if _release_meta(pub).get("source_model_id") != model_id:
        raise LookupError(f"Die ID {_release_id(model_id)} ist von einem anderen Modell belegt.")
    owner = getattr(pub, "user_id", None)
    v, _ = await _settings()
    if owner and owner == v.get("publisher_user_id"):
        return pub
    deciders = {r.get("decided_by") for r in await _list(
        T.c.kind == "share", T.c.target_id == model_id, T.c.status.in_(("approving", "approved", "failed", "revoked")),
        limit=1000) if (r.get("payload") or {}).get("published_id") == pub.id}
    if owner not in deciders - {None}:
        raise LookupError(f"Die Kopie {pub.id} gehört nicht dem Veröffentlichungskonto. Bitte das Admin-Team prüfen lassen.")
    return pub


def _changes(before: Optional[dict], after: dict) -> list[dict]:
    """Unterschiede zwischen veröffentlichtem Stand und neuem Stand, je Feld, für die Prüfung."""
    def flat(snap: Optional[dict]) -> dict:
        if not snap:
            return {}
        out = {"Name": snap.get("name"), "Basismodell": snap.get("base_model_id")}
        for k, val in (snap.get("params") or {}).items():
            out["Systemprompt" if k == "system" else f"Parameter {k}"] = val
        for k, val in (snap.get("meta") or {}).items():
            if k not in ("profile_image_url", "self_service"):
                out[f"meta.{k}"] = val
        return out

    def show(val) -> str:
        return val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, sort_keys=True, indent=1, default=str)

    def entry(k: str) -> dict:
        old, new = None if k not in b else show(b[k]), None if k not in a else show(a[k])
        out = {"field": k, "before": old, "after": new}
        # Lange oder mehrzeilige Werte vollständig als Zeilen-Diff (S17): nichts wird abgeschnitten,
        # auch Änderungen weit hinten im Systemprompt sind sichtbar.
        if old is not None and new is not None and (len(old) > 300 or len(new) > 300 or "\n" in old or "\n" in new):
            out["diff"] = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), "bisher", "neu",
                                                         n=2, lineterm=""))
        return out

    b, a = flat(before), flat(after)
    return [entry(k) for k in sorted(set(b) | set(a)) if b.get(k) != a.get(k)]


async def _publish_copy(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.models import ModelForm, Models

    p = rec.get("payload") or {}
    snap = p["snapshot"]
    pid = p["published_id"]
    existing = await _release_of(rec["target_id"])
    version = int(_release_meta(existing).get("version") or 0) + 1 if existing else 1
    meta = dict(snap["meta"])
    meta["self_service"] = {"source_model_id": rec["target_id"], "request_id": rec["id"], "version": version,
                            "released_at": _now()}
    message = f"Self-Service: Version {version}, Antrag {rec['id']}"
    if existing is None:
        owner = v.get("publisher_user_id") or approver.id
        form = ModelForm(id=pid, base_model_id=snap["base_model_id"], name=snap["name"], meta=meta, params=snap["params"],
                         access_grants=_grants(audience), commit_message=message)
        model = await Models.insert_new_model(form, owner)
        added = _grants(audience)
        event = getattr(EVENTS, "MODEL_CREATED", None)
    else:
        form = ModelForm(id=pid, base_model_id=snap["base_model_id"], name=snap["name"], meta=meta, params=snap["params"],
                         commit_message=message)
        model = await Models.update_model_by_id(pid, form)  # Owner bleibt; Open WebUI legt einen Historien-Eintrag an
        added = await _grant_each("model", pid, _grants(audience), set(_grant_tuples(existing.access_grants)))
        event = getattr(EVENTS, "MODEL_ACCESS_UPDATED", None)
    if model is None:
        raise RuntimeError("Modellkopie konnte nicht geschrieben werden")
    baseline = _item_hash("model", model)
    # Frühere Freigaben derselben Kopie gelten jetzt für den neuen, geprüften Stand.
    for old in await _list(T.c.kind == "share", T.c.status == "approved", T.c.target_id == rec["target_id"], limit=1000):
        op = dict(old.get("payload") or {})
        if op.get("published_id") == pid:
            op.update(baseline=baseline, baseline_at=_now(), version=version)
            await _set_values(old["id"], {"payload": op})
    if event is not None:
        try:
            await publish_event(request, event, actor=approver, subject_id=pid, source=SOURCE,
                                data={"name": snap["name"], "request_id": rec["id"], "version": version})
        except Exception as e:
            log.warning("self-service: Event nicht publiziert: %s", e)
    payload = {**p, "granted": added, "baseline": baseline, "baseline_at": _now(), "version": version}
    return {
        "values": {"payload": payload},
        "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. Veröffentlicht ist Version {version} als eigenes "
                   f"Modell; Ihr Original bleibt privat. Änderungen veröffentlichen Sie mit einem neuen Antrag.",
    }


async def _do_share(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    if (rec.get("payload") or {}).get("mode") == "copy":
        item = await _get_item("model", rec["target_id"])
        if item is None:
            raise LookupError("Modell existiert nicht mehr.")
        if item.user_id != rec["user_id"]:
            raise PermissionError("Antragsteller:in ist nicht mehr Owner.")
        return await _publish_copy(request, approver, rec, audience, v)
    item = await _get_item(rec["target_type"], rec["target_id"])
    if item is None:
        raise LookupError(f"{TARGET_LABEL.get(rec['target_type'], 'Objekt')} existiert nicht mehr.")
    if item.user_id != rec["user_id"]:
        raise PermissionError("Antragsteller:in ist nicht mehr Owner.")
    # Nur ergänzen, nie die Liste zurückschreiben: parallel entzogene Rechte bleiben entzogen.
    added = await _grant_each(rec["target_type"], rec["target_id"], _grants(audience), set(_grant_tuples(item.access_grants)))
    if rec["target_type"] == "model":
        try:
            from open_webui.models.models import Models

            await Models.update_model_updated_at_by_id(rec["target_id"])
        except Exception as e:
            log.warning("self-service: updated_at nicht gesetzt: %s", e)
    event = getattr(EVENTS, "MODEL_ACCESS_UPDATED" if rec["target_type"] == "model" else "SKILL_UPDATED", None)
    if event is not None:
        try:
            await publish_event(request, event, actor=approver, subject_id=rec["target_id"], source=SOURCE,
                                data={"name": rec["name"], "request_id": rec["id"]})
        except Exception as e:
            log.warning("self-service: Event nicht publiziert: %s", e)
    payload = {**(rec.get("payload") or {}), "granted": added, "baseline": _item_hash(rec["target_type"], item),
               "baseline_at": _now()}
    return {
        "values": {"payload": payload},
        "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. Die gewählten Gruppen/Teams haben jetzt Lesezugriff. "
                   "Ändern Sie das Objekt, braucht es eine neue Freigabe.",
    }
