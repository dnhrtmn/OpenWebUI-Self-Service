"""Eingereichten Skill anlegen. Owner wird die freigebende Admin-Person."""

from fastapi import Request

from ..access import _grant_each, _grant_tuples, _grants
from ..notify import _describe


def _skill_files_key(files) -> list:
    return sorted((f.get("path"), f.get("encoding") or None, f.get("content")) for f in files or [] if isinstance(f, dict))


def _skill_matches(skill, files: list) -> bool:
    """Vorhandener Skill entspricht genau den eingereichten Dateien, nicht nur der SKILL.md (S30)."""
    data = getattr(skill, "data", None)
    stored = data.get("files") if isinstance(data, dict) else None
    if stored is None:  # Fassung ohne Dateiliste: nur SKILL.md vergleichbar
        return getattr(skill, "content", None) == next((f.get("content") for f in files if f.get("path") == "SKILL.md"), None)
    return _skill_files_key(stored) == _skill_files_key(files)


async def _do_skill(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.skills import SkillForm, Skills
    from open_webui.routers import skills as core_skills

    files = (rec.get("payload") or {}).get("files") or []
    content = next((f.get("content") for f in files if f.get("path") == "SKILL.md"), "")
    grants = [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}] + _grants(audience)
    existing = await Skills.get_skill_by_id(rec["target_id"])
    if existing is not None:
        if not _skill_matches(existing, files):
            raise LookupError("Die Skill-ID ist inzwischen mit anderem Inhalt belegt.")
        await _grant_each("skill", existing.id, grants, set(_grant_tuples(getattr(existing, "access_grants", []))))
        skill = existing
    else:
        form = SkillForm(id=rec["target_id"], name=rec["name"], description=rec["description"] or None, content=content,
                         files=files, commit_message=f"Freigegeben über Self-Service (Antrag {rec['id']})",
                         access_grants=grants)
        # Wie das Chat-Built-in create_skill: Original-Handler mit db=None. Owner = freigebende Admin-Person.
        skill = await core_skills.create_new_skill(request, form, approver, None)
    return {
        "values": {"target_id": getattr(skill, "id", rec["target_id"])},
        "message": f"Ihr {_describe(rec)} wurde geprüft und freigegeben. Er steht im Chat zur Verfügung.",
    }
