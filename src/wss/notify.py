"""Benachrichtigungen, nur über die Open-WebUI-Inbox."""

from open_webui.internal.db import get_async_db_context

from .core import ITEM_LABEL, TARGET_LABEL, log


async def _inbox(user_ids: set[str], message: str, key: str, v: dict) -> None:
    if not v["notify_inbox"] or not user_ids:
        return
    try:
        from open_webui.models.notifications import emit_changes, insert_notifications

        async with get_async_db_context() as db:
            delivered = await insert_notifications(
                recipients={uid: "system.announcement" for uid in user_ids},
                event_key=key[:512],
                data={"message": message[:2000]},
                db=db,
            )
            await db.commit()
        await emit_changes(delivered)
    except Exception as e:  # Inbox abgeschaltet o. Ä.: Antrag bleibt gültig
        log.warning("self-service: Inbox-Benachrichtigung fehlgeschlagen: %s", e)


def _describe(rec: dict) -> str:
    if rec["kind"] == "share":
        return f"Freigabe für {TARGET_LABEL.get(rec.get('target_type'), 'Objekt')} „{rec['name']}“"
    if rec["kind"] == "tool":
        return f"Tool „{rec['name']}“ ({rec.get('target_id')})"
    if rec["kind"] == "skill":
        return f"Skill „{rec['name']}“ ({rec.get('target_id')})"
    if rec["kind"] == "connector":
        return f"Zugriff auf Konnektor „{rec['name']}“"
    if rec["kind"] == "access":
        return f"Zugriff auf {ITEM_LABEL.get(rec.get('target_type'), 'Objekt')} „{rec['name']}“"
    return f"Wissensdatenbank „{rec['name']}“"
