"""Tool-Einreichungen annehmen (ab 1.0 ohne Installation).

Die Function legt kein Tool an und lädt keinen Code. Annehmen heißt: Das AI-Team übernimmt die
Einreichung und entscheidet selbst über die Umsetzung, z. B. als MCP-Server. Den Code und die
Prüfhinweise zeigt die Prüfkarte, die Function wird damit keine Plattform zur Ausführung von Code.
"""

from fastapi import Request

from ..notify import _describe


async def _do_tool(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    return {
        "values": {},
        "message": f"Ihr {_describe(rec)} wurde angenommen. Das AI-Team setzt es um und meldet sich, sobald es "
                   "verfügbar ist.",
    }
