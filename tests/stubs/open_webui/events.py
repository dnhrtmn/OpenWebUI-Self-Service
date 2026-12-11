from types import SimpleNamespace
CALLS = []
_NAMES = {'knowledge.created', 'model.access_updated', 'skill.updated'}
EVENTS = SimpleNamespace(
    KNOWLEDGE_CREATED=SimpleNamespace(name='knowledge.created'),
    MODEL_ACCESS_UPDATED=SimpleNamespace(name='model.access_updated'),
    SKILL_UPDATED=SimpleNamespace(name='skill.updated'),
)
async def publish_event(request, event, **kw):
    name = getattr(event, 'name', event)
    if name not in _NAMES:  # wie Open WebUI: nur Katalog-Events
        raise ValueError(f'Unknown event: {name}')
    CALLS.append((name, kw))
