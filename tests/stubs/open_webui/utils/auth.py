from fastapi import Depends, HTTPException, Request, Response, BackgroundTasks
from fastapi.security import HTTPBearer
from open_webui.models.users import USERS
bearer_security = HTTPBearer(auto_error=False)
async def get_current_user(request: Request, response: Response, background_tasks: BackgroundTasks, auth_token=Depends(bearer_security)):
    tok = auth_token.credentials if auth_token else request.cookies.get('token')
    if tok not in USERS:
        raise HTTPException(401, 'not authenticated')
    return USERS[tok]
def get_verified_user(user=Depends(get_current_user)):
    return user
