"""Zugriff auf einen Katalogeintrag (ab 2.0): Lesezugriff auf das Objekt in Open WebUI für die
antragstellende Person oder eigene Gruppen und Teams. Nur ergänzen, nie die Liste zurückschreiben."""

from fastapi import Request

from open_webui.events import EVENTS, publish_event

from ..core import ITEM_EFFECT, SOURCE, log
from ..access import _grant_each, _grant_tuples, _grants
from ..catalog import _object


def _access_wanted(rec: dict, audience: list) -> list[dict]:
    if (rec.get("payload") or {}).get("personal"):
        return [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}]
    return _grants(audience)


async def _do_access(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    p = rec.get("payload") or {}
    item_type, object_id = rec["target_type"], p.get("object_id")
    obj = await _object(item_type, object_id)
    if obj is None:
        raise LookupError("Das Objekt zum Katalogeintrag existiert nicht mehr.")
    wanted = _access_wanted(rec, audience)
    if not wanted:
        raise LookupError("Keine gültige Zielgruppe.")
    added = await _grant_each(item_type, object_id, wanted, set(_grant_tuples(getattr(obj, "access_grants", None))))
    if item_type == "model":
        try:  # Modelllisten der Replicas neu laden lassen
            from open_webui.models.models import Models

            await Models.update_model_updated_at_by_id(object_id)
        except Exception as e:
            log.warning("self-service: updated_at nicht gesetzt: %s", e)
    name = item_type.upper()
    try:  # für Skills kennt Open WebUI kein eigenes ACCESS_UPDATED
        event = getattr(EVENTS, "SKILL_UPDATED" if item_type == "skill" else f"{name}_ACCESS_UPDATED")
        await publish_event(request, event, actor=approver, subject_id=object_id, source=SOURCE,
                            data={"name": rec["name"], "request_id": rec["id"], "catalog_id": p.get("catalog_id")})
    except Exception as e:
        log.warning("self-service: Event nicht publiziert: %s", e)
    who = "Sie" if p.get("personal") else "Die gewählten Gruppen und Teams"
    return {"values": {"payload": {**p, "granted": wanted, "added": added}},
            "message": f"Ihr Antrag auf „{rec['name']}“ wurde freigegeben. {who} haben jetzt Lesezugriff, "
                       f"„{rec['name']}“ {ITEM_EFFECT.get(item_type, 'ist nutzbar')}."}
