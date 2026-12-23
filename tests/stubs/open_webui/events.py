from types import SimpleNamespace
CALLS = []
_NAMES = {'knowledge.created', 'model.access_updated', 'skill.updated', 'config.tool_servers.updated', 'model.created',
          'prompt.access_updated', 'knowledge.access_updated', 'tool.access_updated'}
EVENTS = SimpleNamespace(
    KNOWLEDGE_CREATED=SimpleNamespace(name='knowledge.created'),
    MODEL_ACCESS_UPDATED=SimpleNamespace(name='model.access_updated'),
    SKILL_UPDATED=SimpleNamespace(name='skill.updated'),
    CONFIG_TOOL_SERVERS_UPDATED=SimpleNamespace(name='config.tool_servers.updated'),
    MODEL_CREATED=SimpleNamespace(name='model.created'),
    PROMPT_ACCESS_UPDATED=SimpleNamespace(name='prompt.access_updated'),
    KNOWLEDGE_ACCESS_UPDATED=SimpleNamespace(name='knowledge.access_updated'),
    TOOL_ACCESS_UPDATED=SimpleNamespace(name='tool.access_updated'),
    # Empfangene Events (Namen wie in Open WebUI 0.14.3)
    MODEL_UPDATED=SimpleNamespace(name='model.updated'),
    USER_PERMISSIONS_UPDATED=SimpleNamespace(name='user.permissions_updated'),
    GROUP_UPDATED=SimpleNamespace(name='group.updated'),
    GROUP_CREATED=SimpleNamespace(name='group.created'),
    USER_ARCHIVED=SimpleNamespace(name='user.archived'),
    FUNCTION_ENABLING=SimpleNamespace(name='function.enabling'),
    FUNCTION_DISABLING=SimpleNamespace(name='function.disabling'),
    FUNCTION_VALVES_UPDATED=SimpleNamespace(name='function.valves_updated'),
    FUNCTION_UPDATED=SimpleNamespace(name='function.updated'),
)
async def publish_event(request, event, **kw):
    name = getattr(event, 'name', event)
    if name not in _NAMES:  # wie Open WebUI: nur Katalog-Events
        raise ValueError(f'Unknown event: {name}')
    CALLS.append((name, kw))
