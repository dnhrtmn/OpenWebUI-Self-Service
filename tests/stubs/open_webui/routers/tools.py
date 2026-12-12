from types import SimpleNamespace
from fastapi import HTTPException
from open_webui.models.tools import TOOLS
CREATED = []
async def create_new_tools(request, form_data, user, db):
    # Nachbildung: ID-Prüfung, "Laden" des Moduls, Anlage mit user als Owner
    if user.role != 'admin':
        raise HTTPException(401, 'Unauthorized')
    if form_data.id in TOOLS:
        raise HTTPException(400, 'ID taken')
    if 'FAIL_ON_LOAD' in form_data.content:
        raise HTTPException(400, 'Error creating tool: module could not be loaded')
    tool = SimpleNamespace(id=form_data.id, user_id=user.id, access_grants=form_data.access_grants, name=form_data.name,
                           content=form_data.content)
    TOOLS[form_data.id] = tool
    CREATED.append(tool)
    return tool
