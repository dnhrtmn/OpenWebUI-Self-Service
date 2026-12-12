import copy

# Nachbildung von open_webui.models.config.Config: ein Wert je Schlüssel, ohne Cache.
STORE = {
    'tool_server.connections': [
        {   # MCP, Gruppe Vertrieb, in Modell m-1 hinterlegt
            'url': 'https://mcp-crm.intern', 'path': '', 'type': 'mcp', 'auth_type': 'bearer',
            'key': 'GEHEIM-CRM', 'headers': {'X-Secret': 'GEHEIM-HDR'},
            'config': {'enable': True, 'access_grants': [
                {'principal_type': 'group', 'principal_id': 'g-sales', 'permission': 'read'}]},
            'info': {'id': 'crm', 'name': 'CRM', 'description': 'Kundendaten lesen'},
        },
        {   # MCP, nur Admins (keine Grants), in m-3 hinterlegt, eigene Anmeldung
            'url': 'https://mcp-git.intern', 'type': 'mcp', 'auth_type': 'oauth_2.1',
            'config': {'enable': True, 'access_grants': []},
            'info': {'id': 'git', 'name': 'Git-Server', 'description': 'Repositories'},
        },
        {   # OpenAPI ohne info.id -> Tool-ID server:2, Altformat access_control (Person u-2)
            'url': 'https://wetter.intern', 'path': 'openapi.json', 'type': 'openapi', 'auth_type': 'none',
            'config': {'enable': True, 'access_control': {'read': {'group_ids': [], 'user_ids': ['u-2']}}},
            'info': {'name': 'Wetter'},
        },
        {   # deaktiviert
            'url': 'https://alt.intern', 'type': 'mcp', 'auth_type': 'session',
            'config': {'enable': False, 'access_grants': []},
            'info': {'id': 'alt', 'name': 'Altsystem'},
        },
    ],
}
STORE['user.permissions'] = {'workspace': {'models': False, 'knowledge': False, 'tools': False},
                             'sharing': {'models': False, 'knowledge': False}}
PERSISTENT = {'value': True}
UPSERTS = []


class Config:
    @staticmethod
    async def get(key, default=None, *, db=None):
        return copy.deepcopy(STORE.get(key, default))

    @staticmethod
    async def upsert(updates, *, db=None):
        UPSERTS.append(copy.deepcopy(updates))
        STORE.update(copy.deepcopy(updates))

    @classmethod
    def persistent_enabled_for(cls, key):
        return PERSISTENT['value']
