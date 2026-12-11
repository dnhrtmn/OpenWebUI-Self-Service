from types import SimpleNamespace
CALLS = []
EVENTS = SimpleNamespace(KNOWLEDGE_CREATED=SimpleNamespace(name='knowledge.created'))
async def publish_event(request, event, **kw):
    name = getattr(event, 'name', event)
    if name not in ('knowledge.created',):
        raise ValueError(f'Unknown event: {name}')
    CALLS.append((name, kw))
