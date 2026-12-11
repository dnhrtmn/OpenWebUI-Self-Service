from fastapi import APIRouter, Depends, Request
from open_webui.models.knowledge import KnowledgeForm
from open_webui.utils.auth import get_verified_user
router = APIRouter()
EMBEDDED = []
@router.post('/create')
async def create_new_knowledge(request: Request, form_data: KnowledgeForm, user=Depends(get_verified_user)):
    return {'core': True, 'name': form_data.name, 'by': user.id}
async def embed_knowledge_base_metadata(request, knowledge_base_id, name, description):
    EMBEDDED.append(knowledge_base_id)
    return True
