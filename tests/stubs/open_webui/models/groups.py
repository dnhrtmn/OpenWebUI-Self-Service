from types import SimpleNamespace
GROUPS = {'g-approve': ('KB-Freigabe', {'u-appr'}), 'g-sales': ('Vertrieb', {'u-1', 'u-appr'}), 'g-pflege': ('KB-Pflege', set())}
PERMISSIONS = {'g-pflege': {'workspace': {'knowledge': True}}}
class _G:
    async def get_groups_by_member_id(self, user_id, db=None, *, include_inherited=False):
        return [SimpleNamespace(id=k, name=v[0]) for k, v in GROUPS.items() if user_id in v[1]]
    async def get_group_user_ids_by_id(self, id, db=None, *, include_inherited=False):
        return list(GROUPS[id][1])
    async def get_all_groups(self, db=None):
        return [SimpleNamespace(id=k, name=v[0], permissions=PERMISSIONS.get(k)) for k, v in GROUPS.items()]
    async def add_users_to_group(self, id, user_ids=None, db=None):
        GROUPS[id][1].update(user_ids or [])
Groups = _G()
