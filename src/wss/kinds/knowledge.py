"""Wissensdatenbank anlegen, Owner ist die antragstellende Person."""

from fastapi import Request

from open_webui.events import EVENTS, publish_event
from open_webui.models.groups import Groups
from open_webui.models.knowledge import KnowledgeForm, Knowledges

from ..core import SOURCE, log
from ..db import _set_values
from ..access import _grants


async def _do_knowledge(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.routers.knowledge import embed_knowledge_base_metadata

    kb = await Knowledges.get_knowledge_by_id(rec["knowledge_id"]) if rec.get("knowledge_id") else None
    if kb is None:
        kb = await Knowledges.insert_new_knowledge(
            rec["user_id"],  # Antragsteller:in wird Eigentümer:in
            KnowledgeForm(name=rec["name"], description=rec["description"], access_grants=_grants(audience)),
        )
        if kb is None:
            raise RuntimeError("insert_new_knowledge lieferte None")
        # Idempotenz (S09): ID sofort sichern, eine erneute Freigabe legt dann nichts doppelt an.
        await _set_values(rec["id"], {"knowledge_id": kb.id})
        try:  # Seiteneffekte wie im nativen Endpunkt, best effort
            await embed_knowledge_base_metadata(request, kb.id, kb.name, kb.description)
        except Exception as e:
            log.warning("self-service: KB-Metadaten-Embedding fehlgeschlagen: %s", e)
        try:
            await publish_event(request, EVENTS.KNOWLEDGE_CREATED, actor=approver, subject_id=kb.id, source=SOURCE,
                                data={"name": kb.name, "owner_id": rec["user_id"], "request_id": rec["id"]})
        except Exception as e:
            log.warning("self-service: knowledge.created nicht publiziert: %s", e)
    if v["maintainer_group_id"]:
        try:  # Pflege in der nativen UI braucht workspace.knowledge
            await Groups.add_users_to_group(v["maintainer_group_id"], [rec["user_id"]])
        except Exception as e:
            log.warning("self-service: Aufnahme in Pflege-Gruppe fehlgeschlagen: %s", e)
    return {
        "values": {"knowledge_id": kb.id},
        "message": f"Ihre Wissensdatenbank „{kb.name}“ wurde freigegeben und angelegt: /workspace/knowledge/{kb.id}",
    }
