"""Persistenz: Tabellen, Migration und atomare Zustandswechsel.

Die Antragstabelle heißt aus Kompatibilität kb_selfservice_request. Ab 0.7 sichern partielle
Unique-Indizes die Eindeutigkeit offener Anträge über Replicas ab, Statuswechsel laufen als
Compare-and-Swap (_transition). sql/generate_schema.py erzeugt aus diesen Tabellen das SQL-Skript
für Umgebungen ohne DDL-Rechte (auto_migrate aus)."""

import asyncio
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import (
    JSON, BigInteger, Column, Index, MetaData, Table, Text, UniqueConstraint, and_, func, insert, select, text, update,
)
from sqlalchemy.exc import IntegrityError

from open_webui.env import DATABASE_SCHEMA
from open_webui.internal.db import get_async_db_context

from .core import LIMIT_STATES, _STATE, log, _now


_META = MetaData(schema=DATABASE_SCHEMA)  # eigenes MetaData: nicht in Open WebUIs Alembic-Base
T = Table(
    "kb_selfservice_request",  # Name seit 0.1 unverändert (bestehende Installationen)
    _META,
    Column("id", Text, primary_key=True),
    Column("user_id", Text, nullable=False, index=True),
    Column("name", Text, nullable=False),
    Column("description", Text, nullable=False, default=""),
    Column("justification", Text, nullable=False, default=""),
    Column("audience", JSON, nullable=False),  # [{"type": "group"|"team", "id": ...}] mit Lesezugriff
    Column("status", Text, nullable=False, index=True),  # pending|approving|approved|rejected|failed|withdrawn|revoking|revoked
    Column("source", Text, nullable=False),  # portal|native|catalog|chat
    Column("decided_by", Text, nullable=True),
    Column("decision_comment", Text, nullable=True),
    Column("knowledge_id", Text, nullable=True),
    Column("created_at", BigInteger, nullable=False),
    Column("decided_at", BigInteger, nullable=True),
    # ab 0.4.0
    Column("kind", Text, nullable=True),  # core.KINDS, NULL = knowledge (Altbestand)
    Column("target_type", Text, nullable=True),  # share: model|skill, access: Inhaltstyp, sonst wie kind
    Column("target_id", Text, nullable=True),  # share: Modell-/Skill-ID, tool/skill: neue ID, connector: Katalogschlüssel, access: Eintrag
    Column("payload", JSON, nullable=True),  # tool: {"content", "analysis"}, skill: {"files", "analysis", ...}
)
_ADDED_COLUMNS = {"kind": "TEXT", "target_type": "TEXT", "target_id": "TEXT", "payload": "JSON"}

# Ab 0.7: Eindeutigkeit offener Anträge als partielle Unique-Indizes (PostgreSQL und SQLite).
# Die Anwendung prüft zusätzlich; die Indizes fangen gleichzeitige Anträge über Replicas ab.
_OPEN = T.c.status.in_(LIMIT_STATES)
UNIQUE_INDEXES = [
    Index("uq_wss_open_target", T.c.kind, T.c.target_type, T.c.target_id, unique=True,
          postgresql_where=and_(_OPEN, T.c.kind.in_(("tool", "skill", "share"))),
          sqlite_where=and_(_OPEN, T.c.kind.in_(("tool", "skill", "share")))),
    Index("uq_wss_open_connector", T.c.kind, T.c.target_id, T.c.user_id, unique=True,
          postgresql_where=and_(_OPEN, T.c.kind == "connector"),
          sqlite_where=and_(_OPEN, T.c.kind == "connector")),
    # ab 2.0: ein offener Zugriffsantrag je Person und Katalogeintrag
    Index("uq_wss_open_access", T.c.kind, T.c.target_id, T.c.user_id, unique=True,
          postgresql_where=and_(_OPEN, T.c.kind == "access"),
          sqlite_where=and_(_OPEN, T.c.kind == "access")),
]

# Ab 0.7: kleiner Schlüssel-Wert-Speicher für replica-übergreifende Entscheidungen
# (z. B. ob eine Compliance-Meldung schon verschickt wurde).
T_STATE = Table(
    "selfservice_state",
    _META,
    Column("key", Text, primary_key=True),
    Column("value", JSON, nullable=True),
    Column("updated_at", BigInteger, nullable=True),
)

# Ab 0.8: Zuständigkeiten. Zielgruppe -> Approver-Gruppe des Fachbereichs (S15),
# Konnektor -> Gruppe der Datenverantwortlichen (K5). Ohne Eintrag gilt die zentrale Regel.
T_RESP = Table(
    "selfservice_responsibility",
    _META,
    Column("scope_type", Text, primary_key=True),  # group | connector
    Column("scope_id", Text, primary_key=True),  # Gruppen-ID bzw. Katalog-Schlüssel
    Column("approver_group_id", Text, nullable=False),
    Column("updated_by", Text, nullable=True),
    Column("updated_at", BigInteger, nullable=True),
)

# Katalogangaben zu Konnektoren (ab 0.6.0). Bewusst nicht in tool_server.connections,
# damit die Function die Verbindungsdaten nur für Freigaben anfasst.
T_CONN = Table(
    "selfservice_connector_meta",
    _META,
    Column("connector_key", Text, primary_key=True),  # "<type>:<info.id>", z. B. "mcp:github"
    Column("data", JSON, nullable=False),  # route, owner, data_class, notes, requestable, hidden
    Column("updated_by", Text, nullable=True),
    Column("updated_at", BigInteger, nullable=True),
)


# Ab 2.0: Katalog des Marktplatzes. Ein Eintrag verweist auf ein geprüftes Objekt in Open WebUI,
# Zugriffe selbst stehen weiter in dessen access_grants (bzw. in tool_server.connections).
T_CAT = Table(
    "selfservice_catalog",
    _META,
    Column("id", Text, primary_key=True),
    Column("item_type", Text, nullable=False),  # model|skill|prompt|knowledge|tool|connector
    Column("object_id", Text, nullable=False),  # ID in Open WebUI, bei Konnektoren der Katalogschlüssel
    Column("title", Text, nullable=False),
    Column("summary", Text, nullable=False, default=""),  # ein Satz für Liste und Suche
    Column("description", Text, nullable=False, default=""),  # Markdown, nur in den Details
    Column("category", Text, nullable=False, default=""),
    Column("tags", JSON, nullable=True),
    Column("provider_group_id", Text, nullable=True),  # pflegt den Eintrag und entscheidet Anträge
    Column("visibility", JSON, nullable=False),  # ["*"] = alle, sonst Gruppen-IDs
    Column("open_for", JSON, nullable=True),  # Phase 2: Gruppen, die ohne Antrag hinzufügen dürfen
    Column("version", Text, nullable=False, default=""),
    Column("status", Text, nullable=False),  # draft|published|deprecated
    Column("created_by", Text, nullable=True),
    Column("updated_by", Text, nullable=True),
    Column("created_at", BigInteger, nullable=False),
    Column("updated_at", BigInteger, nullable=False),
    # nach 2.0.0-phase1: geprüfter Stand des Objekts (Owner, Fingerabdruck) und Grund für „neu prüfen“
    Column("baseline", JSON, nullable=True),
    Column("review_reason", Text, nullable=True),
    UniqueConstraint("item_type", "object_id", name="uq_wss_catalog_object"),
)
_ADDED_CATALOG_COLUMNS = {"baseline": "JSON", "review_reason": "TEXT"}
# Spalten, die nach dem ersten Anlegen einer Tabelle dazukamen (create_all ergänzt sie nicht)
_ADDED = ((T, _ADDED_COLUMNS), (T_CAT, _ADDED_CATALOG_COLUMNS))


async def _ensure_table(auto_migrate: bool = True) -> None:
    if _STATE["table_ready"]:
        return
    from open_webui.internal.db import engine  # sync engine, nur für DDL
    from sqlalchemy import inspect, text

    def _verify():
        # auto_migrate aus (Phase 2): keine DDL zur Laufzeit, nur prüfen, ob sql/ eingespielt ist.
        insp = inspect(engine)
        tables = set(insp.get_table_names(schema=DATABASE_SCHEMA))
        missing = [t.name for t in _META.sorted_tables if t.name not in tables]
        if not missing:
            for table, added in _ADDED:
                cols = {c["name"] for c in insp.get_columns(table.name, schema=DATABASE_SCHEMA)}
                missing += [f"{table.name}.{c}" for c in added if c not in cols]
        idx = {i["name"] for i in insp.get_indexes(T.name, schema=DATABASE_SCHEMA)} if T.name in tables else set()
        _STATE["unique_indexes"] = all(i.name in idx for i in UNIQUE_INDEXES)
        _STATE["schema_error"] = f"fehlt: {', '.join(missing)}" if missing else None
        if missing:
            log.error("self-service: Datenbankschema unvollständig (auto_migrate aus), %s – sql/ einspielen", _STATE["schema_error"])

    def _create():
        _STATE["schema_error"] = None
        try:
            _META.create_all(engine, checkfirst=True)
        except Exception as e:  # zwei Replicas starten gleichzeitig
            log.info("self-service: create_all übersprungen: %s", e)
        # Fehlende Spalten ergänzen (create_all ändert keine bestehende Tabelle): Anträge seit 0.4, Katalog seit 2.0
        for table, added in _ADDED:
            try:
                existing = {c["name"] for c in inspect(engine).get_columns(table.name, schema=DATABASE_SCHEMA)}
            except Exception as e:
                log.warning("self-service: Spalten nicht lesbar: %s", e)
                return
            qname = f'"{DATABASE_SCHEMA}"."{table.name}"' if DATABASE_SCHEMA else f'"{table.name}"'
            for col, ddl in added.items():
                if col in existing:
                    continue
                try:
                    with engine.begin() as conn:
                        conn.execute(text(f'ALTER TABLE {qname} ADD COLUMN "{col}" {ddl}'))
                    log.info("self-service: Spalte %s.%s ergänzt", table.name, col)
                except Exception as e:  # parallel von anderer Replica angelegt
                    log.info("self-service: Spalte %s nicht ergänzt: %s", col, e)
        # Ab 0.7: partielle Unique-Indizes (bestehende Duplikate verhindern das Anlegen -> Warnung)
        try:
            have = {i["name"] for i in inspect(engine).get_indexes(T.name, schema=DATABASE_SCHEMA)}
        except Exception:
            have = set()
        ok = True
        for idx in UNIQUE_INDEXES:
            if idx.name in have:
                continue
            try:
                idx.create(engine)
                log.info("self-service: Index %s angelegt", idx.name)
            except Exception as e:
                ok = False
                log.warning("self-service: Index %s nicht angelegt (Duplikate offener Anträge?): %s", idx.name, e)
        _STATE["unique_indexes"] = ok

    await asyncio.to_thread(_create if auto_migrate else _verify)
    _STATE["table_ready"] = _STATE["schema_error"] is None


def _row(r) -> Optional[dict]:
    if r is None:
        return None
    d = dict(r._mapping)
    d["kind"] = d.get("kind") or "knowledge"
    return d


async def _get(req_id: str) -> Optional[dict]:
    async with get_async_db_context() as db:
        return _row((await db.execute(select(T).where(T.c.id == req_id))).first())


async def _list(*where, limit: int = 200, offset: int = 0) -> list[dict]:
    async with get_async_db_context() as db:
        q = select(T).where(*where).order_by(T.c.created_at.desc()).limit(limit).offset(offset)
        return [_row(r) for r in (await db.execute(q)).all()]


# Kleine Payload-Felder, die Listen brauchen. Code, Dateien und Snapshots bleiben in der Datenbank (S34).
LIST_PAYLOAD_KEYS = ("analysis", "sha256", "drift", "mode", "published_id", "version", "purged_at", "recert",
                     "missing", "source_skill_id", "personal", "type", "interrupted",
                     "catalog_id", "object_id", "provider_group_id")  # ab 2.0: Zuständigkeit für Katalog-Anträge


async def _list_light(*where, limit: int = 200, offset: int = 0) -> list[dict]:
    """Wie _list, aber die Payload nur mit LIST_PAYLOAD_KEYS, direkt in SQL ausgelesen."""
    cols = [c for c in T.c if c.name != "payload"] + [T.c.payload[k].label(f"payload__{k}") for k in LIST_PAYLOAD_KEYS]
    async with get_async_db_context() as db:
        q = select(*cols).where(*where).order_by(T.c.created_at.desc()).limit(limit).offset(offset)
        out = []
        for r in (await db.execute(q)).all():
            d = dict(r._mapping)
            light = {k: d.pop(f"payload__{k}") for k in LIST_PAYLOAD_KEYS}
            d["payload"] = {k: x for k, x in light.items() if x is not None}
            d["kind"] = d.get("kind") or "knowledge"
            out.append(d)
        return out


async def _count(*where) -> int:
    async with get_async_db_context() as db:
        return int((await db.execute(select(func.count()).select_from(T).where(*where))).scalar() or 0)


async def _insert_checked(values: dict, limit: int, conflicts: list) -> None:
    """Limit, Eindeutigkeit und Einfügen in einer Transaktion (S06).

    PostgreSQL: pg_advisory_xact_lock serialisiert Anträge derselben Person über alle Replicas.
    Gleichzeitige Anträge verschiedener Personen auf dieselbe ID fangen die Unique-Indizes ab.
    """
    from open_webui.internal.db import engine

    async with get_async_db_context() as db:
        if engine.dialect.name == "postgresql":
            await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"wss:{values['user_id']}"})
        open_count = (await db.execute(
            select(func.count()).select_from(T).where(T.c.user_id == values["user_id"], T.c.status.in_(LIMIT_STATES))
        )).scalar() or 0
        if open_count >= limit:
            await db.rollback()
            raise HTTPException(status_code=429, detail="Zu viele offene Anträge. Bitte Entscheidung abwarten.")
        for where, detail in conflicts:
            if (await db.execute(select(func.count()).select_from(T).where(*where))).scalar():
                await db.rollback()
                raise HTTPException(status_code=409, detail=detail)
        try:
            await db.execute(insert(T).values(**values))
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(status_code=409, detail=conflicts[0][1] if conflicts else "Antrag existiert bereits.")


async def _state_claim(key: str, interval: int) -> bool:
    """True, wenn seit dem letzten Claim mindestens `interval` Sekunden vergangen sind (genau eine Replica)."""
    now = _now()
    async with get_async_db_context() as db:
        row = (await db.execute(select(T_STATE.c.updated_at).where(T_STATE.c.key == key))).first()
        if row is None:
            try:
                await db.execute(insert(T_STATE).values(key=key, value=None, updated_at=now))
                await db.commit()
                return True
            except IntegrityError:
                await db.rollback()
                return False
        if now - (row[0] or 0) < interval:
            return False
        res = await db.execute(update(T_STATE).where(T_STATE.c.key == key, T_STATE.c.updated_at == row[0])
                               .values(updated_at=now))
        await db.commit()
        return bool(res.rowcount)


async def _set_values(req_id: str, values: dict) -> None:
    async with get_async_db_context() as db:
        await db.execute(update(T).where(T.c.id == req_id).values(**values))
        await db.commit()


async def _state_swap(key: str, value) -> bool:
    """Setzt einen Zustand nur, wenn er sich ändert. True = dieser Aufruf hat geändert (genau eine Replica)."""
    now = _now()
    async with get_async_db_context() as db:
        row = (await db.execute(select(T_STATE.c.value, T_STATE.c.updated_at).where(T_STATE.c.key == key))).first()
        if row is None:
            try:
                await db.execute(insert(T_STATE).values(key=key, value=value, updated_at=now))
                await db.commit()
                return True
            except IntegrityError:
                await db.rollback()
                return False
        if row[0] == value:
            return False
        # Compare-and-Set über updated_at (JSON-Spalten sind in PostgreSQL nicht vergleichbar)
        res = await db.execute(
            update(T_STATE).where(T_STATE.c.key == key, T_STATE.c.updated_at == row[1])
            .values(value=value, updated_at=max(now, (row[1] or 0) + 1))
        )
        await db.commit()
        return bool(res.rowcount)


async def _transition(req_id: str, from_states: tuple, values: dict) -> Optional[dict]:
    """Atomarer Statuswechsel (Compare-and-Set). Gewinnt genau ein Aufrufer, auch über Replicas."""
    async with get_async_db_context() as db:
        res = await db.execute(
            update(T).where(T.c.id == req_id, T.c.status.in_(from_states)).values(**values).returning(*T.c)
        )
        row = _row(res.first())
        await db.commit()
        return row
