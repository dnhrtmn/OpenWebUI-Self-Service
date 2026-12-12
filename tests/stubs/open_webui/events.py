from types import SimpleNamespace
CALLS = []
_NAMES = {'knowledge.created', 'model.access_updated', 'skill.updated', 'config.tool_servers.updated', 'model.created'}
EVENTS = SimpleNamespace(
    KNOWLEDGE_CREATED=SimpleNamespace(name='knowledge.created'),
    MODEL_ACCESS_UPDATED=SimpleNamespace(name='model.access_updated'),
    SKILL_UPDATED=SimpleNamespace(name='skill.updated'),
    CONFIG_TOOL_SERVERS_UPDATED=SimpleNamespace(name='config.tool_servers.updated'),
    MODEL_CREATED=SimpleNamespace(name='model.created'),
)
async def publish_event(request, event, **kw):
    name = getattr(event, 'name', event)
    if name not in _NAMES:  # wie Open WebUI: nur Katalog-Events
        raise ValueError(f'Unknown event: {name}')
    CALLS.append((name, kw))
