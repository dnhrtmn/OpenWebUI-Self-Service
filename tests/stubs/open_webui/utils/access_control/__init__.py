# Auszug aus open_webui.utils.access_control (0.13/0.14), gleiche Semantik.
from open_webui.models.groups import Groups

BYPASS_ADMIN_ACCESS_CONTROL = True


async def has_access(user_id, permission='read', access_grants=None, user_group_ids=None, db=None):
    if not access_grants:
        return False
    if user_group_ids is None:
        user_group_ids = {g.id for g in await Groups.get_groups_by_member_id(user_id, include_inherited=True)}
    for g in access_grants:
        if not isinstance(g, dict) or g.get('permission') != permission:
            continue
        if g.get('principal_type') == 'user' and g.get('principal_id') in ('*', user_id):
            return True
        if g.get('principal_type') == 'group' and g.get('principal_id') in (user_group_ids or set()):
            return True
    return False


async def has_connection_access(user, connection, user_group_ids=None):
    if user.role == 'admin' and BYPASS_ADMIN_ACCESS_CONTROL:
        return True
    grants = (connection.get('config') or {}).get('access_grants', [])
    if not grants:
        return user.role == 'admin'
    return await has_access(user.id, 'read', grants, user_group_ids)


def migrate_access_control(data, ac_key='access_control', grants_key='access_grants'):
    # wörtlich nach 0.14: vorhandenes access_grants gewinnt; access_control=None -> [] (privat)
    if grants_key in data:
        return
    access_control = data.get(ac_key)
    if access_control is None and ac_key not in data:
        return
    grants = []
    if access_control and isinstance(access_control, dict):
        for perm in ['read', 'write']:
            perm_data = access_control.get(perm, {})
            if not perm_data:
                continue
            for gid in perm_data.get('group_ids', []):
                grants.append({'principal_type': 'group', 'principal_id': gid, 'permission': perm})
            for uid in perm_data.get('user_ids', []):
                grants.append({'principal_type': 'user', 'principal_id': uid, 'permission': perm})
    data[grants_key] = grants
    data.pop(ac_key, None)
