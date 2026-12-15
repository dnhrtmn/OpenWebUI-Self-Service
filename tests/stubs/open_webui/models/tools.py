from types import SimpleNamespace
from typing import Optional
from pydantic import BaseModel
TOOLS = {'vorhanden': SimpleNamespace(id='vorhanden', name='Vorhandenes Tool', user_id='u-adm', access_grants=[],
                                      meta={'description': 'Wetterdaten'})}
class ToolForm(BaseModel):
    id: str
    name: str
    content: str
    meta: dict
    access_grants: Optional[list[dict]] = None
class _T:
    async def get_tool_by_id(self, id, db=None):
        return TOOLS.get(id)
    async def get_tools(self, defer_content=False, db=None):
        return [t for t in TOOLS.values() if getattr(t, 'name', None)]
Tools = _T()
