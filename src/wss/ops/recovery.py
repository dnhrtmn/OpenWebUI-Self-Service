"""Recovery unterbrochener Freigaben (S09).

Anträge, die länger als RECOVERY_AFTER in approving stehen, werden gegen den Ist-Zustand in
Open WebUI abgeglichen."""

from typing import Optional

from sqlalchemy import select

from open_webui.internal.db import get_async_db_context
from open_webui.models.knowledge import Knowledges

from ..core import RECOVERY_AFTER, _STATE, log, _now
from ..db import T, _list, _transition
from ..access import _grant_tuples, _grants
from ..security import _audit
from ..items import _get_item
from ..connectors import _conn_config
from ..notify import _describe, _inbox
from ..fingerprint import _item_hash
from ..kinds.share import _release_meta, _release_of
from ..kinds.skill import _skill_matches
from ..kinds.connector import _connector_status, _connector_wanted
from ..kinds.access import _access_wanted
from ..catalog import _object


async def _find_knowledge(rec: dict) -> Optional[str]:
    try:
        from open_webui.models.knowledge import Knowledge

        async with get_async_db_context() as db:
            row = (await db.execute(
                select(Knowledge.id).where(Knowledge.user_id == rec["user_id"], Knowledge.name == rec["name"],
                                           Knowledge.created_at >= (rec.get("decided_at") or 0) - 5)
            )).first()
            return row[0] if row else None
    except Exception as e:
        log.debug("self-service: Wissensdatenbank nicht abgleichbar: %s", e)
        return None


async def _probe(rec: dict) -> Optional[dict]:
    """Ist das Ergebnis einer unterbrochenen Freigabe schon da? Liefert die Werte für 'approved' oder None."""
    kind, p = rec["kind"], rec.get("payload") or {}
    if kind == "knowledge":
        if rec.get("knowledge_id") and await Knowledges.get_knowledge_by_id(rec["knowledge_id"]):
            return {}
        kid = await _find_knowledge(rec)
        return {"knowledge_id": kid} if kid else None
    if kind == "share" and p.get("mode") == "copy":
        try:
            pub = await _release_of(rec["target_id"])
        except LookupError:
            return None
        if pub is None or _release_meta(pub).get("request_id") != rec["id"]:
            return None
        return {"payload": {**p, "granted": _grants(rec.get("audience") or []), "baseline": _item_hash("model", pub),
                            "baseline_at": _now(), "version": _release_meta(pub).get("version")}}
    if kind == "share":
        item = await _get_item(rec["target_type"], rec["target_id"])
        if item is None or not rec.get("audience"):
            return None
        have = {(t, i) for t, i, _ in _grant_tuples(item.access_grants)}
        if all((a["type"], a["id"]) in have for a in rec["audience"]):
            return {"payload": {**p, "granted": _grants(rec["audience"]), "baseline": _item_hash(rec["target_type"], item),
                                "baseline_at": _now()}}
        return None
    if kind == "tool":  # Annehmen legt nichts an (ab 1.0), nichts abzugleichen
        return {}
    if kind == "skill":
        from open_webui.models.skills import Skills

        s_ = await Skills.get_skill_by_id(rec["target_id"])
        return {} if s_ is not None and _skill_matches(s_, p.get("files") or []) else None
    if kind == "access":
        obj = await _object(rec["target_type"], p.get("object_id"))
        if obj is None:
            return None
        have = {(t, i) for t, i, _ in _grant_tuples(getattr(obj, "access_grants", None))}
        wanted = _access_wanted(rec, rec.get("audience") or [])
        if wanted and all((g["principal_type"], g["principal_id"]) in have for g in wanted):
            return {"payload": {**p, "granted": wanted}}
        return None
    if kind == "connector":
        conn, _ = await _connector_status(rec["target_id"])
        if conn is None:
            return None
        have = {(g.get("principal_type"), g.get("principal_id")) for g in _conn_config(conn).get("access_grants") or []}
        wanted = _connector_wanted(rec, rec.get("audience") or [])
        if wanted and all((g["principal_type"], g["principal_id"]) in have for g in wanted):
            return {"payload": {**p, "granted": wanted}}
        return None
    return None


async def _reconcile(v: dict) -> int:
    """Anträge, die länger als RECOVERY_AFTER auf 'approving' stehen, auflösen. Jede Replica darf, CAS entscheidet."""
    n = 0
    note = " [Freigabe unterbrochen, automatisch abgeglichen]"
    for rec in await _list(T.c.status == "approving", T.c.decided_at < _now() - RECOVERY_AFTER, limit=100):
        try:
            values = await _probe(rec)
        except Exception as e:
            log.warning("self-service: Abgleich %s fehlgeschlagen: %s", rec["id"], e)
            values = None
        comment = ((rec.get("decision_comment") or "") + note)[:2000]
        if values is not None:
            done = await _transition(rec["id"], ("approving",), {"status": "approved", **values, "decision_comment": comment})
            if done:
                _audit("reconciled_approved", done, None)
                await _inbox({done["user_id"]}, f"Ihr Antrag auf {_describe(done)} wurde freigegeben.",
                             f"wss:{done['id']}:approved", v)
        else:
            # Kein automatischer Neuversuch: Die Prüfkarte zeigt "unterbrochen", Admins prüfen den Ist-Zustand.
            done = await _transition(rec["id"], ("approving",), {"status": "failed", "decision_comment": comment,
                                                                 "payload": {**(rec.get("payload") or {}),
                                                                             "interrupted": _now()}})
            if done:
                _audit("reconciled_failed", done, None)
                if done.get("decided_by"):
                    await _inbox({done["decided_by"]}, f"Die Freigabe von {_describe(done)} wurde unterbrochen und steht "
                                 f"auf „Fehler“. Bitte unter {_STATE['prefix']}#review erneut freigeben.",
                                 f"wss:{done['id']}:reconciled", v)
        n += 1 if done else 0
    return n
