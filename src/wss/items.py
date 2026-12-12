"""Eigene Modelle und Skills der Antragsteller:innen (Grundlage für Freigabe-Anträge)."""

from .core import log
from .access import _grant_tuples


async def _get_item(target_type: str, target_id: str):
    if target_type == "model":
        from open_webui.models.models import Models

        return await Models.get_model_by_id(target_id)
    if target_type == "skill":
        from open_webui.models.skills import Skills

        return await Skills.get_skill_by_id(target_id)
    return None


async def _owned_items(user) -> list[dict]:
    """Eigene Workspace-Modelle und Skills. Lädt alle und filtert – für einige Hundert Einträge ausreichend."""
    out = []
    try:
        from open_webui.models.models import Models

        for m in await Models.get_models():
            if m.user_id == user.id:
                out.append({"type": "model", "id": m.id, "name": m.name, "grants": _grant_tuples(m.access_grants)})
    except Exception as e:
        log.warning("self-service: Modelle nicht lesbar: %s", e)
    try:
        from open_webui.models.skills import Skills

        for s in await Skills.get_skills():
            if s.user_id == user.id:
                out.append({"type": "skill", "id": s.id, "name": s.name, "grants": _grant_tuples(s.access_grants)})
    except Exception as e:
        log.warning("self-service: Skills nicht lesbar: %s", e)
    return out
