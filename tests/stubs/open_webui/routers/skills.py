import re
from types import SimpleNamespace
from fastapi import HTTPException
from open_webui.models.skills import SKILLS
CREATED = []
async def create_new_skill(request, form_data, user, db):
    # Nachbildung der Prüfungen in open_webui.routers.skills.create_new_skill
    if user.role != 'admin':
        raise HTTPException(401, 'Unauthorized')
    form_data.id = form_data.id.lower().replace(' ', '-')
    if not re.fullmatch(r'[a-z0-9_-]+', form_data.id):
        raise HTTPException(400, 'Invalid skill ID')
    if form_data.id in SKILLS:
        raise HTTPException(400, 'ID taken')
    if any(s.name == form_data.name for s in SKILLS.values()):
        raise HTTPException(409, 'A skill with this name already exists')
    skill = SimpleNamespace(id=form_data.id, name=form_data.name, user_id=user.id, access_grants=form_data.access_grants,
                            data={'files': form_data.files}, content=form_data.content, description=form_data.description,
                            version_id='v1')
    SKILLS[form_data.id] = skill
    CREATED.append(skill)
    return skill
