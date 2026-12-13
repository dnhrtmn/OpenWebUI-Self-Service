"""Zugriff auf einen Konnektor: ergänzt die access_grants der Verbindung in
tool_server.connections."""

from typing import Optional

from fastapi import Request

from open_webui.events import EVENTS, publish_event

from ..core import SOURCE, log
from ..access import _grants
from ..security import _audit
from ..connectors import _conn_config, _conn_key, _conn_metas, _connections, _edit_connection, _persistent_connections
from ..notify import _describe


def _connector_wanted(rec: dict, audience: list) -> list[dict]:
    if (rec.get("payload") or {}).get("personal"):
        return [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}]
    return [g for g in _grants(audience) if g["principal_type"] == "group"]


async def _connector_status(key: str) -> tuple[Optional[dict], Optional[str]]:
    """Verbindung zum Katalogschlüssel und ggf. der Grund, warum sie nicht beantragbar ist."""
    if not _persistent_connections():
        return None, "Konnektoren werden nicht in der Datenbank gespeichert (ENABLE_PERSISTENT_CONFIG=False)."
    conns = await _connections()
    idx = next((i for i, c in enumerate(conns) if _conn_key(c, i)[0] == key), None)
    if idx is None:
        return None, "Konnektor existiert nicht mehr."
    conn = conns[idx]
    if not _conn_config(conn).get("enable"):
        return conn, "Konnektor ist deaktiviert."
    if (await _conn_metas()).get(key, {}).get("requestable") is False:
        return conn, "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
    return conn, None


async def _do_connector(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.config import Config

    if not Config.persistent_enabled_for("tool_server.connections"):
        raise PermissionError("Konnektoren werden nicht in der Datenbank gespeichert (ENABLE_PERSISTENT_CONFIG=False).")
    personal = bool((rec.get("payload") or {}).get("personal"))
    wanted = _connector_wanted(rec, audience)
    if not wanted:
        raise LookupError("Keine gültige Zielgruppe (Konnektoren unterstützen nur Personen und Gruppen).")

    def add(config: dict) -> tuple[list, list]:
        before = [g for g in (config.get("access_grants") or []) if isinstance(g, dict)]
        have = {(g.get("principal_type"), g.get("principal_id"), g.get("permission")) for g in before}
        added = [g for g in wanted if (g["principal_type"], g["principal_id"], "read") not in have]
        config["access_grants"] = before + added
        return before, added

    def audit(result, sha_before, sha_after) -> None:  # Rollback-Information vor dem Schreiben (K3)
        _audit("connector_write", rec, approver, grants_before=result[0], grants_added=result[1],
               list_sha256_before=sha_before, list_sha256_after=sha_after)

    # Nur die Freigaben dieser einen Verbindung ändern, gesperrt gegen parallele Schreiber.
    await _edit_connection(rec["target_id"], add, audit)
    # Zugriff wird bei jedem Aufruf live aus der Config geprüft -> wirkt sofort auf allen Replicas.
    event = getattr(EVENTS, "CONFIG_TOOL_SERVERS_UPDATED", None)
    if event is not None:
        try:
            await publish_event(request, event, actor=approver, subject_id="tool_server.connections", subject_type="config",
                                source=SOURCE, data={"connector": rec["target_id"], "request_id": rec["id"]})
        except Exception as e:
            log.warning("self-service: Event nicht publiziert: %s", e)
    who = "Sie" if personal else "die gewählten Gruppen"
    return {"values": {"payload": {**(rec.get("payload") or {}), "granted": wanted}},
            "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. {who} können ihn jetzt im Chat nutzen."}
