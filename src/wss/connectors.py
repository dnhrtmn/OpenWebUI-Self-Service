"""Konnektoren aus tool_server.connections und der Katalog dazu.

Katalogangaben der Admins liegen in einer eigenen Tabelle (db.T_CONN), damit die Function die
Verbindungsdaten nur für Freigaben anfasst. Der Katalog gibt keine Geheimnisse aus (key, headers,
OAuth-Daten)."""

import asyncio
import hashlib
import json
import re

from pydantic import BaseModel
from sqlalchemy import insert, select, update

from open_webui.internal.db import get_async_db_context
from open_webui.models.groups import Groups

from .core import AUTH_LABEL, LIMIT_STATES, PERSONAL_AUTH, ROUTE_LABEL, log, _now
from .db import T, T_CONN, _list
from .settings import _kind_enabled
from .access import _audience_names, _grant_tuples


CONNECTIONS_KEY = "tool_server.connections"
_CONN_LOCK = asyncio.Lock()  # serialisiert Schreibzugriffe im Prozess (SQLite kennt keine Zeilensperre)


async def _connections() -> list[dict]:
    from open_webui.models.config import Config

    return [dict(c) for c in (await Config.get(CONNECTIONS_KEY, []) or []) if isinstance(c, dict)]


def _list_sha(conns: list) -> str:
    return hashlib.sha256(json.dumps(conns, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


async def _edit_connection(key: str, edit, before_write=None):
    """Eine Verbindung in tool_server.connections ändern, ohne parallele Änderungen zu verlieren.

    Open WebUI speichert alle Verbindungen als eine Liste in einer Zeile der Tabelle config. Lesen,
    Ändern und Schreiben laufen deshalb in einer Transaktion: PostgreSQL sperrt die Zeile
    (SELECT ... FOR UPDATE), ein zweiter Schreiber wartet und liest danach den neuen Stand. Das gilt
    für Freigaben und Entzüge auf anderen Replicas ebenso wie für Speichern in den Admin-Einstellungen.

    edit(config) ändert die config der Verbindung und liefert ein Ergebnis. before_write(ergebnis,
    hash_vorher, hash_nachher) läuft vor dem Schreiben (Audit mit Rollback-Information, K3).
    Rückgabe: Ergebnis von edit. LookupError, wenn die Verbindung nicht mehr existiert.
    """
    from open_webui.internal.db import engine
    from open_webui.models.config import Config

    async with _CONN_LOCK:
        async with get_async_db_context() as db:
            pg = engine.dialect.name == "postgresql"
            if pg:
                row = (await db.execute(
                    select(Config).where(Config.key == CONNECTIONS_KEY).with_for_update())).scalar_one_or_none()
                raw = row.value if row is not None else []
            else:
                raw = await Config.get(CONNECTIONS_KEY, [])
            conns = [dict(c) for c in (raw or []) if isinstance(c, dict)]
            idx = next((i for i, c in enumerate(conns) if _conn_key(c, i)[0] == key), None)
            if idx is None:
                raise LookupError("Konnektor existiert nicht mehr.")
            sha_before = _list_sha(conns)
            conn = dict(conns[idx])
            config = _conn_config(conn)
            result = edit(config)
            conn["config"] = config
            conns[idx] = conn
            sha_after = _list_sha(conns)
            if sha_after != sha_before:
                if before_write is not None:
                    before_write(result, sha_before, sha_after)
                await Config.upsert({CONNECTIONS_KEY: conns}, db=db if pg else None)
            if pg:
                await db.commit()
    return result


def _conn_key(conn: dict, idx: int) -> tuple[str, str]:
    """Katalogschlüssel und Tool-ID, wie Open WebUI sie bildet (MCP: server:mcp:<id>, OpenAPI: server:<id|idx>)."""
    ctype = conn.get("type") or "openapi"
    cid = (conn.get("info") or {}).get("id")
    if cid:
        key = f"{ctype}:{cid}"
    else:  # ohne ID: stabil über URL/Pfad statt Listenposition, ohne die URL preiszugeben
        digest = hashlib.sha1(f"{conn.get('url', '')}|{conn.get('path', '')}".encode()).hexdigest()[:12]
        key = f"{ctype}:url-{digest}"
    tool_id = f"server:mcp:{cid}" if ctype == "mcp" else f"server:{cid or idx}"
    return key, tool_id


def _conn_config(conn: dict) -> dict:
    config = dict(conn.get("config") or {})
    try:  # Altformat access_control -> access_grants, wie Open WebUI selbst
        from open_webui.utils.access_control import migrate_access_control

        migrate_access_control(config)
    except Exception:
        pass
    return config


def _conn_name(conn: dict, idx: int) -> str:
    info = conn.get("info") or {}
    if info.get("name"):
        return info["name"]
    if info.get("id"):
        return info["id"]
    url = conn.get("url") or ""
    return re.sub(r"^https?://", "", url).split("/")[0] or f"Verbindung {idx + 1}"


async def _conn_metas() -> dict[str, dict]:
    async with get_async_db_context() as db:
        rows = (await db.execute(select(T_CONN))).all()
        return {r._mapping["connector_key"]: dict(r._mapping["data"] or {}) for r in rows}


async def _save_conn_meta(key: str, data: dict, user_id: str) -> None:
    async with get_async_db_context() as db:
        exists = (await db.execute(select(T_CONN.c.connector_key).where(T_CONN.c.connector_key == key))).first()
        values = {"data": data, "updated_by": user_id, "updated_at": _now()}
        if exists:
            await db.execute(update(T_CONN).where(T_CONN.c.connector_key == key).values(**values))
        else:
            await db.execute(insert(T_CONN).values(connector_key=key, **values))
        await db.commit()


def _model_tool_ids(model) -> list[str]:
    meta = getattr(model, "meta", None)
    if isinstance(meta, BaseModel):
        meta = meta.model_dump()
    return list((meta or {}).get("toolIds") or []) if isinstance(meta, dict) else []


async def _models_by_tool() -> dict[str, list]:
    from open_webui.models.models import Models

    out: dict[str, list] = {}
    try:
        for m in await Models.get_all_models():
            for tid in _model_tool_ids(m):
                out.setdefault(tid, []).append(m)
    except Exception as e:
        log.warning("self-service: Modelle nicht lesbar: %s", e)
    return out


async def _model_visible(user, model, user_group_ids: set[str]) -> bool:
    if user.role == "admin" or getattr(model, "user_id", None) == user.id:
        return True
    from open_webui.utils.access_control import has_access

    grants = [{"principal_type": t, "principal_id": i, "permission": p} for t, i, p in _grant_tuples(model.access_grants)]
    return await has_access(user.id, "read", grants, user_group_ids)


def _persistent_connections() -> bool:
    try:
        from open_webui.models.config import Config

        return bool(Config.persistent_enabled_for(CONNECTIONS_KEY))
    except Exception:
        return True


async def _conn_access(user, conn: dict, user_group_ids: set[str]) -> bool:
    from open_webui.utils.access_control import has_connection_access

    return await has_connection_access(user, conn, user_group_ids)


async def _pending_connectors(user) -> set[str]:
    """Konnektoren mit offenem Antrag der Person, auch fehlgeschlagene: Ein weiterer Antrag endete mit 409."""
    return {r["target_id"] for r in await _list(T.c.user_id == user.id, T.c.kind == "connector",
                                                T.c.status.in_(LIMIT_STATES))}


async def _catalog(user, v: dict) -> list[dict]:
    """Konnektoren aus tool_server.connections, ohne Geheimnisse (key, headers, OAuth-Daten)."""
    is_admin = user.role == "admin"
    user_group_ids = {g.id for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)}
    metas = await _conn_metas()
    by_tool = await _models_by_tool()
    names = await _audience_names()
    pending = await _pending_connectors(user)
    out = []
    for idx, raw in enumerate(await _connections()):
        key, tool_id = _conn_key(raw, idx)
        config = _conn_config(raw)
        conn = {**raw, "config": config}
        meta = {"route": "", "owner": "", "data_class": "", "notes": "", "requestable": True, "hidden": False,
                "keywords": "", "chat_hint": True, **metas.get(key, {})}
        enabled = bool(config.get("enable"))
        my_access = await _conn_access(user, conn, user_group_ids)
        if not is_admin and (not enabled or (meta["hidden"] and not my_access)):
            continue
        grants = _grant_tuples(config.get("access_grants") or [])
        public = any(t == "user" and i == "*" for t, i, _ in grants)
        group_ids = {i for t, i, _ in grants if t == "group"}
        shown = group_ids if is_admin or v.get("catalog_group_names", "all") == "all" else group_ids & user_group_ids
        groups = sorted({names.get(("group", i), i) for i in shown})  # K4: optional nur eigene Gruppen namentlich
        persons = len({i for t, i, _ in grants if t == "user" and i != "*"})
        models, hidden_models = [], 0
        for m in by_tool.get(tool_id, []):
            if await _model_visible(user, m, user_group_ids):
                models.append({"id": m.id, "name": m.name, "base": getattr(m, "base_model_id", None) is None})
            else:
                hidden_models += 1
        auth = raw.get("auth_type") or "bearer"
        reason = None
        if not _kind_enabled("connector", v):
            reason = "Zugriffsanträge sind deaktiviert."
        elif not enabled:
            reason = "Konnektor ist deaktiviert."
        elif not meta["requestable"]:
            reason = "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
        elif not _persistent_connections():
            reason = "Konnektoren werden nicht in der Datenbank gespeichert."
        entry = {
            "key": key,
            "tool_id": tool_id,
            "name": _conn_name(raw, idx),
            "description": (raw.get("info") or {}).get("description", ""),
            "type": raw.get("type") or "openapi",
            "auth_type": auth,
            "auth_label": AUTH_LABEL.get(auth, auth),
            "personal_login": auth in PERSONAL_AUTH,
            "enabled": enabled,
            "access": {"public": public, "groups": groups, "other_groups": len(group_ids) - len(shown),
                       "persons": persons, "admins_only": not grants},
            "my_access": my_access,
            "pending": key in pending,
            "models": models,
            "hidden_models": hidden_models,
            "meta": {**meta, "route_label": ROUTE_LABEL.get(meta.get("route") or "", "")},
            # Gruppenfreigaben auch dann beantragbar, wenn die Person selbst schon Zugriff hat
            "requestable": reason is None,
            "not_requestable_reason": reason,
        }
        if is_admin:
            entry["url"] = raw.get("url", "")
            entry["path"] = raw.get("path", "")
            entry["has_function_filter"] = bool(config.get("function_name_filter_list"))
        out.append(entry)
    return out
