from types import SimpleNamespace
from typing import Optional
from pydantic import BaseModel
SKILLS = {
    's-1': SimpleNamespace(id='s-1', name='Angebotsvorlage', user_id='u-1', access_grants=[], version_id='v1',
                           content='---\nname: angebotsvorlage\ndescription: Erstellt Angebote.\n---\n# Angebot\nNutze scripts/calc.py',
                           data={'files': [
                               {'path': 'SKILL.md', 'content': '---\nname: angebotsvorlage\ndescription: Erstellt Angebote.\n---\n# Angebot\nNutze scripts/calc.py'},
                               {'path': 'scripts/calc.py', 'content': 'import subprocess\nprint(1)\n'},
                               {'path': 'logo.png', 'content': 'iVBORw0KGgo=', 'encoding': 'base64'}]}),
    's-2': SimpleNamespace(id='s-2', name='Fremder Skill', user_id='u-2', access_grants=[], version_id='v1',
                           content='x', data={'files': [{'path': 'SKILL.md', 'content': 'x'}]}),
}
class SkillForm(BaseModel):
    id: str
    name: str
    description: Optional[str] = None
    content: Optional[str] = None
    files: Optional[list[dict]] = None
    commit_message: Optional[str] = None
    access_grants: Optional[list[dict]] = None
class _S:
    async def get_skills(self, user_id=None, ids=None, db=None):
        return list(SKILLS.values())
    async def get_skill_by_id(self, id, db=None):
        return SKILLS.get(id)
    async def get_skill_by_name(self, name, db=None):
        return next((s for s in SKILLS.values() if s.name == name), None)
Skills = _S()
