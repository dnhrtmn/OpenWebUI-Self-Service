SENT = []
async def insert_notifications(*, recipients, event_key, data=None, db=None, **kw):
    SENT.append((dict(recipients), event_key, data))
    return set(recipients)
async def emit_changes(user_ids):
    pass
