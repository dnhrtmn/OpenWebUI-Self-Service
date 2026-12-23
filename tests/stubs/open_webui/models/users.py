from types import SimpleNamespace
USERS = {
  'u-1': SimpleNamespace(id='u-1', name='Anna User', email='anna@example.org', role='user', archived_at=None),
  'u-appr': SimpleNamespace(id='u-appr', name='Bernd Approver', email='bernd@example.org', role='user', archived_at=None),
  'u-adm': SimpleNamespace(id='u-adm', name='Admin', email='admin@example.org', role='admin', archived_at=None),
  'u-adm2': SimpleNamespace(id='u-adm2', name='Admin 2', email='admin2@example.org', role='admin', archived_at=None),
  'u-2': SimpleNamespace(id='u-2', name='Dora Fremd', email='dora@example.org', role='user', archived_at=None),
  'u-3': SimpleNamespace(id='u-3', name='Emil Limit', email='emil@example.org', role='user', archived_at=None),
}
class _U:
    async def get_user_by_id(self, id, db=None):
        return USERS.get(id)
    async def get_users(self, filter=None, sort=None, skip=None, limit=None, db=None):
        roles = (filter or {}).get('roles') or []
        archived = (filter or {}).get('archived')  # wie Open WebUI 0.14.3: None = alle
        users = [u for u in USERS.values() if (not roles or u.role in roles)
                 and (archived is None or bool(getattr(u, 'archived_at', None)) == archived)]
        return {'users': users, 'total': len(users)}
    async def get_users_by_user_ids(self, user_ids, db=None):
        return [USERS[i] for i in user_ids if i in USERS]
Users = _U()
