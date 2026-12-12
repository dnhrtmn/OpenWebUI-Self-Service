"""Guard auf POST /api/v1/knowledge/create, fail-closed (S04).

Der Guard hängt nicht am Aktiv-Status der Function: Deaktivieren schaltet nur das Portal ab."""

from fastapi import Depends, HTTPException, Request

from open_webui.models.knowledge import KnowledgeForm
from open_webui.utils.auth import get_verified_user

from ..core import log
from ..settings import _kind_enabled, _settings
from ..access import _is_approver
from ..submit import _create_request


def _routes_guard(router, prefix: str) -> None:
    """Guard auf den nativen Create-Endpunkt für Wissensdatenbanken."""
    # ---- Guard: nativer Create-Endpunkt für Wissensdatenbanken ----
    from open_webui.routers import knowledge as core_knowledge

    @router.post("/api/v1/knowledge/create", include_in_schema=False)
    async def guarded_create(request: Request, form_data: KnowledgeForm, user=Depends(get_verified_user)):
        # Admins immer durchlassen (unabhängig von admins_can_approve).
        if user.role == "admin":
            return await core_knowledge.create_new_knowledge(request=request, form_data=form_data, user=user)
        # Fail-closed (S04): Fehler beim Lesen von Valves oder Gruppen -> 503, kein Durchlass.
        try:
            v, active = await _settings()
            approver = await _is_approver(user, v)
        except Exception as e:
            log.error("self-service: Guard ohne Entscheidungsgrundlage, blockiere: %s", e)
            raise HTTPException(status_code=503, detail="Freigabeprüfung derzeit nicht verfügbar. Bitte später erneut versuchen.")
        # Der Guard hängt bewusst nicht am Aktiv-Status: Deaktivieren schaltet nur das Portal ab.
        # Durchlass nur, wenn der Guard per Valve aus ist, oder für Approver.
        if not v["guard_native_create"] or approver:
            return await core_knowledge.create_new_knowledge(request=request, form_data=form_data, user=user)
        if not active or not v.get("portal_enabled", True):
            raise HTTPException(status_code=403, detail="Neue Wissensdatenbanken sind derzeit gesperrt. Bitte an das Admin-Team wenden.")
        if v["guard_mode"] == "capture" and _kind_enabled("knowledge", v):
            requested = [{"type": g.get("principal_type"), "id": g.get("principal_id")}
                         for g in (form_data.access_grants or [])
                         if g.get("principal_type") in ("group", "team")]
            rec = await _create_request(
                user, kind="knowledge", name=form_data.name, description=form_data.description,
                justification="(über den nativen Dialog eingereicht)", audience=requested, source="native", v=v,
            )
            # Das native Frontend zeigt 'detail' als Toast an.
            raise HTTPException(
                status_code=403,
                detail=f"Antrag „{rec['name']}“ wurde zur Freigabe eingereicht. Status und Begründung: {prefix}",
            )
        raise HTTPException(status_code=403, detail=f"Neue Wissensdatenbanken bitte unter {prefix} beantragen.")
