from typing import Optional
from pydantic import BaseModel
TOOLS = {'vorhanden': object()}
class ToolForm(BaseModel):
    id: str
    name: str
    content: str
    meta: dict
    access_grants: Optional[list[dict]] = None
class _T:
    async def get_tool_by_id(self, id, db=None):
        return TOOLS.get(id)
Tools = _T()
