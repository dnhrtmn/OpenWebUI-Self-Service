from types import SimpleNamespace
SKILLS = {'s-1': SimpleNamespace(id='s-1', name='Angebotsvorlage', user_id='u-1', access_grants=[])}
class _S:
    async def get_skills(self, user_id=None, ids=None, db=None):
        return list(SKILLS.values())
    async def get_skill_by_id(self, id, db=None):
        return SKILLS.get(id)
Skills = _S()
