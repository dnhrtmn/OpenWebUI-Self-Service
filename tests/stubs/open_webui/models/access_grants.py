from pydantic import BaseModel
SET_CALLS = []
GRANT_CALLS = []
REVOKE_CALLS = []
class AccessGrantModel(BaseModel):
    principal_type: str
    principal_id: str
    permission: str
def _store(resource_type):
    from open_webui.models import models as M, skills as S, tools as T
    return {'model': M.MODELS, 'skill': S.SKILLS, 'tool': T.TOOLS}[resource_type]
def _as_model(g):
    return g if isinstance(g, AccessGrantModel) else AccessGrantModel(**(g if isinstance(g, dict) else vars(g)))
class _AG:
    async def set_access_grants(self, resource_type, resource_id, access_grants, db=None):
        store = _store(resource_type)
        store[resource_id].access_grants = [AccessGrantModel(**g) for g in access_grants]
        SET_CALLS.append((resource_type, resource_id, list(access_grants)))
        return store[resource_id].access_grants
    async def grant_access(self, resource_type, resource_id, principal_type, principal_id, permission, db=None):
        # wie 0.13/0.14: einzelner Grant, idempotent
        obj = _store(resource_type)[resource_id]
        grants = [_as_model(g) for g in (getattr(obj, 'access_grants', None) or [])]
        g = AccessGrantModel(principal_type=principal_type, principal_id=principal_id, permission=permission)
        if not any(x == g for x in grants):
            grants.append(g)
        obj.access_grants = grants
        GRANT_CALLS.append((resource_type, resource_id, principal_type, principal_id, permission))
        return g
    async def revoke_access(self, resource_type, resource_id, principal_type, principal_id, permission, db=None):
        obj = _store(resource_type)[resource_id]
        grants = [_as_model(g) for g in (getattr(obj, 'access_grants', None) or [])]
        keep = [x for x in grants if not (x.principal_type == principal_type and x.principal_id == principal_id and x.permission == permission)]
        obj.access_grants = keep
        REVOKE_CALLS.append((resource_type, resource_id, principal_type, principal_id, permission))
        return len(keep) != len(grants)
AccessGrants = _AG()
