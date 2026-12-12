from types import SimpleNamespace
from open_webui.models.access_grants import AccessGrantModel
MODELS = {
    'm-1': SimpleNamespace(id='m-1', name='Vertriebsassistent', user_id='u-1', base_model_id='llm',
                           meta={'toolIds': ['server:mcp:crm']},
                           access_grants=[AccessGrantModel(principal_type='user', principal_id='u-3', permission='write')]),
    'm-2': SimpleNamespace(id='m-2', name='Fremdes Modell', user_id='u-2', base_model_id='llm', access_grants=[]),
    'm-3': SimpleNamespace(id='m-3', name='Recherche-Assistent', user_id='u-1', base_model_id='llm', access_grants=[],
                           meta={'toolIds': ['server:mcp:git', 'server:2']}),
    'gpt-oss': SimpleNamespace(id='gpt-oss', name='GPT-OSS', user_id='u-adm', base_model_id=None,
                               meta={'toolIds': ['server:mcp:crm']},
                               access_grants=[AccessGrantModel(principal_type='group', principal_id='g-sales', permission='read')]),
}
UPDATED = []
class _M:
    async def get_all_models(self, db=None):
        return list(MODELS.values())
    async def get_models(self, writable_by_user_id=None, db=None, ids=None):
        return [m for m in MODELS.values() if m.base_model_id is not None]
    async def get_model_by_id(self, id, db=None):
        return MODELS.get(id)
    async def update_model_updated_at_by_id(self, id, db=None):
        UPDATED.append(id)
Models = _M()
