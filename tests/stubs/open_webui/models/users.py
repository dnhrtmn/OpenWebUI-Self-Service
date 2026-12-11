from types import SimpleNamespace
USERS = {
  'u-1': SimpleNamespace(id='u-1', name='Anna User', email='anna@example.org', role='user'),
  'u-appr': SimpleNamespace(id='u-appr', name='Bernd Approver', email='bernd@example.org', role='user'),
  'u-adm': SimpleNamespace(id='u-adm', name='Admin', email='admin@example.org', role='admin'),
}
class _U:
    async def get_user_by_id(self, id, db=None):
        return USERS.get(id)
Users = _U()
