from pydantic import BaseModel
SET_CALLS = []
class AccessGrantModel(BaseModel):
    principal_type: str
    principal_id: str
    permission: str
class _AG:
    async def set_access_grants(self, resource_type, resource_id, access_grants, db=None):
        from open_webui.models import models as M, skills as S
        store = M.MODELS if resource_type == 'model' else S.SKILLS
        store[resource_id].access_grants = [AccessGrantModel(**g) for g in access_grants]
        SET_CALLS.append((resource_type, resource_id, list(access_grants)))
        return store[resource_id].access_grants
AccessGrants = _AG()
