import copy
from types import SimpleNamespace
from typing import Optional
from pydantic import BaseModel, ConfigDict
from open_webui.models.access_grants import AccessGrantModel


class ModelForm(BaseModel):  # wie 0.13/0.14 (meta/params als dict statt ModelMeta/ModelParams)
    model_config = ConfigDict(extra='ignore')
    commit_message: Optional[str] = None
    id: str
    base_model_id: Optional[str] = None
    name: str
    meta: dict
    params: dict
    access_grants: Optional[list[dict]] = None
    is_active: bool = True


HISTORY = []  # (model_id, commit_message)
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
    async def insert_new_model(self, form_data, user_id, db=None):
        if form_data.id in MODELS:
            raise ValueError('exists')
        m = SimpleNamespace(id=form_data.id, name=form_data.name, user_id=user_id, base_model_id=form_data.base_model_id,
                            meta=copy.deepcopy(form_data.meta), params=copy.deepcopy(form_data.params),
                            access_grants=[AccessGrantModel(**g) for g in (form_data.access_grants or [])])
        MODELS[m.id] = m
        HISTORY.append((m.id, form_data.commit_message))
        return m
    async def update_model_by_id(self, id, model, db=None, user_id=None, production_version_id=None):
        m = MODELS.get(id)
        if m is None:
            return None
        m.name, m.base_model_id = model.name, model.base_model_id
        m.meta, m.params = copy.deepcopy(model.meta), copy.deepcopy(model.params)
        HISTORY.append((id, model.commit_message))
        return m
Models = _M()
