from types import SimpleNamespace
GROUPS = {'g-approve': ('KB-Freigabe', {'u-appr'}), 'g-sales': ('Vertrieb', {'u-1', 'u-appr'}), 'g-pflege': ('KB-Pflege', set())}
PERMISSIONS = {'g-pflege': {'workspace': {'knowledge': True}}}
PARENTS = {}  # Untergruppe -> übergeordnete Gruppe; Open WebUI vererbt Mitgliedschaften nach oben
def _members(gid, inherited):
    out = set(GROUPS[gid][1])
    for child, parent in PARENTS.items():
        if inherited and parent == gid:
            out |= _members(child, True)
    return out
class _G:
    async def get_groups_by_member_id(self, user_id, db=None, *, include_inherited=False):
        return [SimpleNamespace(id=k, name=v[0]) for k, v in GROUPS.items() if user_id in _members(k, include_inherited)]
    async def get_group_user_ids_by_id(self, id, db=None, *, include_inherited=False):
        return list(_members(id, include_inherited))
    async def get_all_groups(self, db=None):
        return [SimpleNamespace(id=k, name=v[0], permissions=PERMISSIONS.get(k)) for k, v in GROUPS.items()]
    async def add_users_to_group(self, id, user_ids=None, db=None):
        GROUPS[id][1].update(user_ids or [])
Groups = _G()
