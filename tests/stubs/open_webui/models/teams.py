from types import SimpleNamespace
TEAMS = {'t-proj': ('Projekt Alpha', {'u-1'})}
class _T:
    async def get_teams_by_member_id(self, user_id, db=None, *, archived=False):
        return [SimpleNamespace(id=k, name=v[0]) for k, v in TEAMS.items() if user_id in v[1]]
    async def get_all_teams(self, db=None):
        return [SimpleNamespace(id=k, name=v[0]) for k, v in TEAMS.items()]
Teams = _T()
