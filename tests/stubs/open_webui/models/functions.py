from types import SimpleNamespace
VALVES = {}
ACTIVE = {'v': True}
class _F:
    async def get_function_by_id(self, id, db=None):
        return SimpleNamespace(id=id, is_active=ACTIVE['v'], content='# function code')
    async def get_function_valves_by_id(self, id, db=None):
        return dict(VALVES)
Functions = _F()
