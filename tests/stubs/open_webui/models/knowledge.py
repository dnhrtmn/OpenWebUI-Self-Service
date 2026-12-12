import uuid
from typing import Optional
from types import SimpleNamespace
from pydantic import BaseModel
CREATED = []
class KnowledgeForm(BaseModel):
    name: str
    description: str
    access_grants: Optional[list[dict]] = None
class _K:
    async def insert_new_knowledge(self, user_id, form_data, db=None):
        kb = SimpleNamespace(id=str(uuid.uuid4()), user_id=user_id, name=form_data.name, description=form_data.description, access_grants=form_data.access_grants)
        CREATED.append(kb)
        return kb
    async def get_knowledge_by_id(self, id, db=None):
        return next((k for k in CREATED if k.id == id), None)
Knowledges = _K()
