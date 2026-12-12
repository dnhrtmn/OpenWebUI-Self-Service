"""Eingereichtes Tool anlegen. Owner wird die freigebende Admin-Person, die antragstellende
Person erhält Lesezugriff."""

from fastapi import Request

from ..access import _grant_each, _grant_tuples, _grants
from ..notify import _describe


async def _do_tool(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.tools import ToolForm, Tools
    from open_webui.routers import tools as core_tools

    content = (rec.get("payload") or {}).get("content") or ""
    grants = [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}] + _grants(audience)
    existing = await Tools.get_tool_by_id(rec["target_id"])
    if existing is not None:
        if getattr(existing, "content", None) != content:
            raise LookupError("Die Tool-ID ist inzwischen mit anderem Code belegt.")
        # Unterbrochene frühere Freigabe (S09): nicht erneut laden, nur Rechte ergänzen.
        await _grant_each("tool", existing.id, grants, set(_grant_tuples(getattr(existing, "access_grants", []))))
        tool = existing
    else:
        form = ToolForm(id=rec["target_id"], name=rec["name"], content=content,
                        meta={"description": rec["description"]}, access_grants=grants)
        # Wie das Chat-Built-in: Original-Handler mit db=None. Owner = freigebende Admin-Person.
        # Achtung: Der Handler lädt das Modul, d. h. der Code wird hier zum ersten Mal ausgeführt.
        tool = await core_tools.create_new_tools(request, form, approver, None)
    return {
        "values": {"target_id": getattr(tool, "id", rec["target_id"])},
        "message": f"Ihr {_describe(rec)} wurde geprüft und installiert. Es steht im Chat zur Verfügung.",
    }
