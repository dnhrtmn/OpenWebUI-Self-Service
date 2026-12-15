from types import SimpleNamespace
PROMPTS = {
    'p-1': SimpleNamespace(id='p-1', command='angebot', name='Angebot schreiben', user_id='u-adm', content='Schreibe ein Angebot ...',
                           access_grants=[], meta={}),
    'p-2': SimpleNamespace(id='p-2', command='privat', name='Privater Prompt', user_id='u-2', content='geheim',
                           access_grants=[], meta={}),
}
class _P:
    async def get_prompt_by_id(self, prompt_id, db=None):
        return PROMPTS.get(prompt_id)
    async def get_prompts(self, db=None):
        return list(PROMPTS.values())
Prompts = _P()
