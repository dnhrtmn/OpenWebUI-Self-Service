"""
title: Workspace Self-Service – Anträge & Freigaben
author: dnhrtmn
version: 2.1.1
required_open_webui_version: 0.14.3
description: Self-Service-Portal mit Freigabeschritt für Wissensdatenbanken, das Teilen eigener Modelle, die Einreichung von Tools und Skills mit Prüfung durch Admins, einen Konnektor-Katalog mit Zugriffsanträgen und ab 2.0 einen Katalog geprüfter Inhalte („Plugins“) mit Eintrag in der Seitenleiste und Karten im Chat (mit Filter und Tool). Event-Function nach dem Prune-Muster (Classic298), nur Open WebUI, keine externen Dienste.
"""

# ---------------------------------------------------------------------------
# Diese Datei wird gebaut. Quellen: src/wss/ und ui/ im Repository OpenWebUI-Self-Service,
# Build: python tools/build.py. Bitte dort ändern, nicht hier (docs/entwicklung.md).
# Eine Bundle-Zeile aus einem Traceback ordnet python tools/build.py --where <zeile> zu.
#
# Antragsarten
#   knowledge  Neue Wissensdatenbank. Anlage nach Freigabe, Owner = Antragsteller:in.
#              Guard auf POST /api/v1/knowledge/create.
#   share      Eigenes Modell mit Gruppen/Teams teilen (Objekttypen per Valve
#              share_types, Standard nur Modelle).
#              Voraussetzung: sharing.models für Nutzer:innen aus.
#   tool       Tool-Code einreichen. Nur Admins prüfen und nehmen an; ab 1.0 wird
#              nichts installiert, das AI-Team setzt das Tool selbst um.
#   skill      Skill einreichen (eigener Skill oder SKILL.md). Nur Admins prüfen
#              und geben frei, Owner wird die freigebende Admin-Person. Skills werden in
#              Chats automatisch angeboten und können Ausführungswerkzeuge anleiten.
#   connector  Zugriff auf einen bestehenden Konnektor (MCP- oder OpenAPI-Tool-Server)
#              beantragen, für sich oder eigene Gruppen. Freigabe ergänzt die
#              access_grants der Verbindung in tool_server.connections.
#   access     Ab 2.0: Lesezugriff auf einen Katalogeintrag (Modell, Skill, Prompt-Vorlage,
#              Wissensdatenbank, Tool), für sich oder eigene Gruppen und Teams. Entscheidet
#              die Anbietergruppe des Eintrags. Konnektoren laufen weiter als connector.
#
# Dazu ein Konnektor-Katalog: alle Verbindungen mit Status je Person, Modellen, in
# denen sie hinterlegt sind, und Katalogangaben der Admins (eigene Tabelle).
#
# Härtung ab 0.7 (docs/sicherheit.md): Guard fail-closed, Health-Endpunkt, Prüfung zum
# Freigabezeitpunkt, atomare Anträge, Grants einzeln, Recovery, Drift-Erkennung für
# geteilte Modelle und Konnektoren, Compliance-Check der Open-WebUI-Rechte.
#
# Ab 0.8 (Phase 2): versionierte Modellfreigaben (veröffentlichte Kopie), Zuständigkeiten
# je Zielgruppe und Konnektor, Rezertifizierung von Konnektor-Zugriffen, Aufbewahrungsfristen,
# trennbare Datenbankmigrationen (sql/).
#
# Ab 2.0: Katalog „Plugins“ (eigene Tabelle) mit Suche, Details und Hinzufügen, gepflegt
# von Admins und der Anbietergruppe; Eintrag in der Seitenleiste über static/loader.js.
# Ab 2.0.0-phase1.2: Konnektor-Hinweis im Chat. Filter und Action liegen als eigene Functions unter
# functions/ (connector_hint_filter.py, connector_request_action.py) und nutzen app.state.wss_chat.
# Ab 2.1.0: Plugin Discovery. Das Tool workspace_tools/plugin_discovery.py zeigt Katalog, eigene Konnektoren
# und Anträge als Karte; der Filter schlägt passende Katalogeinträge vor.
#
# Aufbau (src/wss/, Reihenfolge im Bundle)
#   core.py         Konstanten, Labels, Zustand je Replica
#   db.py           Tabellen, Migration, atomare Zustandswechsel
#   settings.py     Valves, Präfix, Antragsarten an/aus
#   sidebar.py      Block in static/loader.js: Seitenleiste und Links aus Karten (ab 2.0)
#   access.py       Rollen, Zuständigkeiten, Zielgruppen, Grants
#   security.py     Herkunftsprüfung, Audit, Hashes, Rate-Limit
#   items.py        eigene Modelle und Skills
#   connectors.py   Konnektoren und Katalog
#   catalog.py      Katalog „Plugins“: Einträge, Sichtbarkeit, Pflegerechte (ab 2.0)
#   analysis/       statische Prüfung von Tools und Skills (ohne Ausführung)
#   notify.py       Open-WebUI-Inbox
#   submit.py       Anträge anlegen
#   rich_ui.py      Karten im Chat: eine Gestaltung für Hinweis, Discovery, Konnektoren, Anträge (ab 2.1.0)
#   chat.py         Self-Service im Chat: Schnittstelle app.state.wss_chat für Filter, Tool und Action
#   fingerprint.py  Fingerabdruck für die Drift-Erkennung
#   kinds/          Fachlogik je Antragsart
#   approval.py     Freigeben und Ablehnen
#   recert.py       Rezertifizierung von Konnektor-Zugriffen
#   ops/            Recovery, Drift, Compliance, archivierte Konten, Aufbewahrung, Hintergrund-Task, Health
#   web/            Seite, JSON-API, Guard, Einhängen der Routen
#   event.py        Event-Function
#   ui/             Portal-Seite (index.html, style.css, app.js), Seitenleiste (loader.js)
#
# Mit Integrationstests gegen Open WebUI 0.14.3 geprüft (tests/integration/), Mindestversion ab 2.1.1.
# Dokumentation: docs/ im Repository OpenWebUI-Self-Service.
# ---------------------------------------------------------------------------


# ===========================================================================
# src/wss/core.py
# ===========================================================================
# Gemeinsame Konstanten, Labels und der Zustand je Replica.
#
# _STATE und _RATE gelten je Replica und Prozess. Was über Replicas hinweg gelten muss, liegt in
# der Datenbank (db.py) oder in Redis (security._rate_limit).

import logging
import re
import time

log = logging.getLogger("workspace_self_service")
log.setLevel(logging.INFO)

SOURCE = "workspace_self_service"
ROUTE_MARK = "_kbss_route"  # unverändert seit 0.1, damit Updates alte Routen sicher entfernen
LEGACY_PREFIX = "/kb-antrag"
CACHE_TTL = 15  # Sekunden; Valves/Aktiv-Status werden pro Replica aus der DB gelesen
RESERVED_PREFIXES = {"api", "static", "ws", "oauth", "cache", "assets", "_app", "workspace", "admin", "c", "s"}
VERSION = "2.1.1"
OPEN_STATES = ("pending", "failed")  # freigeben, ablehnen, zurückziehen möglich
LIMIT_STATES = ("pending", "failed", "approving")  # zählen fürs Limit und für Eindeutigkeit
FINAL_STATES = ("approved", "rejected", "withdrawn", "revoked")
RELEASE_SUFFIX = "-freigabe"  # ID der veröffentlichten Modellkopie: <Original-ID>-freigabe
PURGE_KEEP = ("sha256", "snapshot_sha256", "mode", "published_id", "version", "granted", "added", "baseline", "baseline_at",
              "baseline_source", "drift", "missing", "personal", "type", "source_skill_id", "source_version_id", "recert",
              "catalog_id", "object_id", "provider_group_id")  # Bezug der Entscheidung bleibt, Inhalte nicht
RECOVERY_AFTER = 600  # Sekunden in "approving", danach gilt eine Freigabe als unterbrochen
MAINT_INTERVAL = 600  # Abgleich hängender Freigaben
MAINT_HOURLY = 3600  # Drift-Erkennung und Compliance-Check
SIDEBAR_INTERVAL = 60  # Sekunden: Block in static/loader.js je Replica prüfen
MAINT_START_DELAY = 30
MAINTENANCE_ENABLED = True  # Tests schalten den Hintergrund-Task ab
ANALYZE_TIMEOUT = 10
PREFIX_RE = re.compile(r"^/[a-z0-9][a-z0-9-]{0,39}$")
VERIFIED_ROLES = ("user", "admin")  # = VERIFIED_USER_ROLES in Open WebUI 0.14.3
KINDS = ("knowledge", "share", "tool", "skill", "connector", "access")
ADMIN_KINDS = ("tool", "skill")  # Inhalt kann Code ausführen bzw. anleiten -> nur Admins
CONFIRM_KINDS = ("skill",)  # Freigabe macht den Inhalt sofort wirksam -> ausdrückliche Bestätigung (S02)
KIND_LABEL = {"knowledge": "Wissensdatenbank", "share": "Freigabe", "tool": "Tool", "skill": "Skill",
              "connector": "Konnektor-Zugriff", "access": "Zugriff aus dem Katalog"}
# Katalog (ab 2.0): Inhaltstypen, ihre Bezeichnung und was Hinzufügen bewirkt
ITEM_TYPES = ("model", "skill", "prompt", "knowledge", "tool", "connector")
ITEM_LABEL = {"model": "Modell", "skill": "Skill", "prompt": "Prompt-Vorlage", "knowledge": "Wissensdatenbank",
              "tool": "Tool", "connector": "Konnektor"}
ITEM_EFFECT = {"model": "erscheint in der Modellauswahl", "skill": "wird im Chat angeboten",
               "prompt": "steht im Chat als /-Befehl bereit", "knowledge": "ist im Chat mit # nutzbar",
               "tool": "ist im Chat über + nutzbar", "connector": "ist im Chat als Tool-Server nutzbar"}
AUTH_LABEL = {
    "none": "keine",
    "bearer": "API-Key (gemeinsam)",
    "session": "Open-WebUI-Sitzung",
    "system_oauth": "Open-WebUI-Anmeldung (OAuth)",
    "oauth_2.1": "eigene Anmeldung (OAuth 2.1)",
    "oauth_2.1_static": "eigene Anmeldung (OAuth 2.1)",
    "oauth_2.1_cimd": "eigene Anmeldung (OAuth 2.1)",
}
PERSONAL_AUTH = ("oauth_2.1", "oauth_2.1_static", "oauth_2.1_cimd")  # jede Person meldet sich selbst beim Dienst an
ROUTE_LABEL = {"direct": "direkt", "litellm": "über LiteLLM", "other": "sonstige"}
TARGET_LABEL = {"model": "Modell", "skill": "Skill"}

_STATE: dict = {"function_id": None, "mounted": False, "prefix": None, "cache": {}, "table_ready": False,
                "valves_error": None, "prefix_error": None, "core_handler": None, "code_sha256": None,
                "names": {}, "policy": None, "unique_indexes": None, "schema_error": None, "resp": {},
                "maintenance": None, "sidebar": None, "chat": None, "chat_index": None}
_RATE: dict = {}  # Rate-Limit ohne Redis: {(bucket, user, minute): count} je Replica
_FALLBACK_ID = re.sub(r"^function_(.+?)(_[0-9a-f]{32})?$", r"\1", __name__)


def _csv(value: str) -> list[str]:
    return [x.strip() for x in (value or "").split(",") if x.strip()]


def _now() -> int:
    return int(time.time())


# ===========================================================================
# src/wss/db.py
# ===========================================================================
# Persistenz: Tabellen, Migration und atomare Zustandswechsel.
#
# Die Antragstabelle heißt aus Kompatibilität kb_selfservice_request. Ab 0.7 sichern partielle
# Unique-Indizes die Eindeutigkeit offener Anträge über Replicas ab, Statuswechsel laufen als
# Compare-and-Swap (_transition). sql/generate_schema.py erzeugt aus diesen Tabellen das SQL-Skript
# für Umgebungen ohne DDL-Rechte (auto_migrate aus).

import asyncio
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import (
    JSON, BigInteger, Column, Index, MetaData, Table, Text, UniqueConstraint, and_, func, insert, select, text, update,
)
from sqlalchemy.exc import IntegrityError

from open_webui.env import DATABASE_SCHEMA
from open_webui.internal.db import get_async_db_context

# from .core import LIMIT_STATES, _STATE, log, _now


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


# ===========================================================================
# src/wss/settings.py
# ===========================================================================
# Valves lesen (mit Cache je Replica), Routen-Präfix prüfen, Antragsarten an oder aus.

import hashlib
# import time

from open_webui.models.functions import Functions

# from .core import CACHE_TTL, _FALLBACK_ID, PREFIX_RE, RESERVED_PREFIXES, _STATE, log
# from .event import Event


def _clean_prefix(p: str) -> str:
    # Nur /[a-z0-9-] (S14): der Prefix landet in HTML, JavaScript und Inbox-Texten.
    raw = "/" + (p or "").strip().strip("/")
    if not PREFIX_RE.fullmatch(raw) or raw.split("/")[1] in RESERVED_PREFIXES:
        _STATE["prefix_error"] = f"route_prefix {raw[:60]!r} ungültig oder reserviert, verwende /self-service"
        log.error("self-service: %s", _STATE["prefix_error"])
        return "/self-service"
    _STATE["prefix_error"] = None
    return raw


async def _settings() -> tuple[dict, bool]:
    """Valves + Aktiv-Status aus der DB (function.valves_updated feuert nur auf einer Replica)."""
    c = _STATE["cache"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["valves"], c["active"]
    fid = _STATE["function_id"] or _FALLBACK_ID
    fn = await Functions.get_function_by_id(fid)
    raw = await Functions.get_function_valves_by_id(fid) if fn else None
    try:
        valves = Event.Valves(**(raw or {})).model_dump()
        _STATE["valves_error"] = None
    except Exception as e:
        # Kein stiller Rückfall (S14, S21): Fehler melden, Health auf "error", Portal aus, Guard sperrt.
        if _STATE["valves_error"] is None:
            log.error("self-service: Valves ungültig, Portal aus, Guard sperrt: %s", e)
        _STATE["valves_error"] = str(e)[:500]
        valves = Event.Valves().model_dump()
        valves.update(guard_native_create=True, guard_mode="block", portal_enabled=False)
    if fn is not None and getattr(fn, "content", None):
        _STATE["code_sha256"] = hashlib.sha256(fn.content.encode()).hexdigest()
    active = bool(fn and fn.is_active)
    _STATE["cache"] = {"at": time.monotonic(), "valves": valves, "active": active}
    return valves, active


def _kind_enabled(kind: str, v: dict) -> bool:
    return bool(v.get(f"enable_{kind}", True))


# ===========================================================================
# src/wss/sidebar.py
# ===========================================================================
# Eintrag „Plugins“ in der Seitenleiste von Open WebUI (ab 2.0).
#
# Open WebUI lädt auf jeder Seite /static/loader.js, eine Datei für Anpassungen, die es bei jedem
# Start neu aus dem Frontend kopiert. Die Function hängt dort einen markierten Block an, den
# tools/build.py aus ui/loader.js erzeugt. Das Skript zeigt den Eintrag, wenn /api/sidebar
# ihn meldet (Portal an, Person angemeldet, sidebar_enabled), und öffnet das Portal als Overlay.
#
# Jede Replica hat ihr eigenes Static-Verzeichnis. Geschrieben wird beim Start (das Event kommt auf
# jeder Replica), bei Änderungen an der Function und im Wartungs-Task, entfernt beim Deaktivieren.


# import hashlib
import json
import os
from pathlib import Path
# from typing import Optional

# from .core import _STATE, log
# from .settings import _clean_prefix

SIDEBAR_BEGIN = "/* openwebui-self-service:begin */"
SIDEBAR_END = "/* openwebui-self-service:end */"
SIDEBAR_LABEL_MAX = 40


def _static_dir() -> Optional[Path]:
    try:
        from open_webui.config import STATIC_DIR

        return Path(STATIC_DIR)
    except Exception:
        return None


def _strip_sidebar(text: str) -> str:
    """Alle eigenen Blöcke entfernen, alles andere in loader.js bleibt, wie es ist."""
    while SIDEBAR_BEGIN in text and SIDEBAR_END in text[text.index(SIDEBAR_BEGIN):]:
        a = text.index(SIDEBAR_BEGIN)
        b = text.index(SIDEBAR_END, a) + len(SIDEBAR_END)
        head, tail = text[:a].rstrip("\n"), text[b:].lstrip("\n")
        text = head + ("\n" if head and tail else "") + tail
    return text + ("\n" if text and not text.endswith("\n") else "")


def _sidebar_label(v: dict) -> str:
    label = " ".join(str(v.get("sidebar_label") or "").split())[:SIDEBAR_LABEL_MAX]
    return label or "Plugins"


def _sidebar_block(prefix: str, label: str) -> str:
    # Nur Präfix und Beschriftung, JSON-escaped (ensure_ascii, kein "</"), sonst steht der Code fest im Bundle.
    cfg = json.dumps({"prefix": prefix, "label": label}).replace("</", "<\\/")
    return f"{SIDEBAR_BEGIN}\n{_LOADER_JS.replace('__WSS_CONFIG__', cfg)}{SIDEBAR_END}\n"  # noqa: F821, _LOADER_JS baut tools/build.py


def _write_atomic(path: Path, text: str) -> None:
    """Erst eine Nachbardatei schreiben, dann umbenennen: Browser lesen nie eine halbe Datei."""
    tmp = path.with_name(f".{path.name}.wss-{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _sidebar_sync(v: dict, active: bool) -> dict:
    """Block schreiben oder entfernen, je nach Valves und Aktiv-Status. Ergebnis steht in _STATE["sidebar"]."""
    # Block für den Eintrag in der Seitenleiste oder (ab 2.0.0-phase1.2) für Links aus Karten im Chat.
    # Ob der Eintrag erscheint, entscheidet /api/sidebar (sidebar_enabled), nicht der Block.
    want = bool(active and v.get("portal_enabled", True) and (v.get("sidebar_enabled") or v.get("chat_links")))
    static = _static_dir()
    status = {"enabled": want, "installed": False, "static_dir": str(static) if static else None, "error": None,
              "sha256": None, "entry": bool(v.get("sidebar_enabled")), "chat_links": bool(v.get("chat_links"))}
    try:
        loader = static / "loader.js" if static is not None and static.is_dir() else None
        if loader is None:
            if want:
                raise FileNotFoundError("Static-Verzeichnis von Open WebUI nicht gefunden")
        else:
            current = loader.read_text(encoding="utf-8") if loader.exists() else ""
            new = _strip_sidebar(current)
            if want:
                block = _sidebar_block(_STATE.get("prefix") or _clean_prefix(v.get("route_prefix")), _sidebar_label(v))
                new = (new.rstrip("\n") + "\n\n" if new.strip() else "") + block
                status["sha256"] = hashlib.sha256(block.encode()).hexdigest()
            if new != current:
                _write_atomic(loader, new)
            status["installed"] = want
    except Exception as e:  # z. B. schreibgeschütztes Static-Verzeichnis: Portal läuft weiter, Health warnt
        status["error"] = f"{type(e).__name__}: {e}"[:300]
        if (_STATE.get("sidebar") or {}).get("error") != status["error"]:
            log.warning("self-service: Seitenleiste nicht aktualisiert: %s", status["error"])
    _STATE["sidebar"] = status
    return status


# ===========================================================================
# src/wss/access.py
# ===========================================================================
# Rollen, Zuständigkeiten und Zielgruppen.
#
# Wer beantragen und wer entscheiden darf: zentrale Approver, Admins, ab 0.8 Fachbereiche je
# Zielgruppe (S15) und Datenverantwortliche je Konnektor (K5). Dazu Hilfen für access_grants.

# import time
# from typing import Optional

from pydantic import BaseModel
from sqlalchemy import select

# from open_webui.internal.db import get_async_db_context
from open_webui.models.groups import Groups
from open_webui.models.teams import Teams
from open_webui.models.users import Users

# from .core import ADMIN_KINDS, CACHE_TTL, _STATE, _csv, log
# from .db import T_RESP


async def _is_approver(user, v: dict) -> bool:
    """Approver für Wissensdatenbanken und Freigaben (Teilen)."""
    if user.role == "admin" and v["admins_can_approve"]:
        return True
    ids = set(_csv(v["approver_group_ids"]))
    if not ids:
        return False
    groups = await Groups.get_groups_by_member_id(user.id, include_inherited=True)
    return any(g.id in ids for g in groups)


def _is_admin_reviewer(user) -> bool:
    # Tools laufen im Open-WebUI-Prozess, Skills leiten Ausführungswerkzeuge an -> ausschließlich Admins.
    return user.role == "admin"


def _admin_kinds(v: dict) -> tuple:
    # Konnektor-Zugriffe entscheiden standardmäßig Admins (Valve connector_reviewers).
    return ADMIN_KINDS + (("connector",) if v.get("connector_reviewers", "admins") == "admins" else ())


async def _responsibilities() -> dict[tuple, str]:
    c = _STATE["resp"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["map"]
    async with get_async_db_context() as db:
        rows = (await db.execute(select(T_RESP))).all()
    m = {(r._mapping["scope_type"], r._mapping["scope_id"]): r._mapping["approver_group_id"] for r in rows}
    _STATE["resp"] = {"at": time.monotonic(), "map": m}
    return m


async def _member_ids(user) -> set[str]:
    return {g.id for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)}


async def _decide_ctx(user, v: dict) -> dict:
    """Was eine Person entscheiden darf, einmal je Aufruf berechnet."""
    member = await _member_ids(user)
    return {"admin": user.role == "admin", "central": await _is_approver(user, v),
            "member": member, "resp": await _responsibilities(),
            "providers": set(_csv(v.get("catalog_provider_group_ids", ""))) & member}


def _can_decide_ctx(ctx: dict, rec: dict, v: dict) -> bool:
    kind = rec["kind"]
    if kind in ADMIN_KINDS:
        return ctx["admin"]
    if kind == "access":
        # Katalog (ab 2.0): die Anbietergruppe des Eintrags, nur solange sie in catalog_provider_group_ids
        # steht (S05); ohne gültige Zuordnung die zentrale Freigabe. Die Aufrufer setzen vorher die aktuelle
        # Gruppe des Eintrags ein (catalog._with_current_provider, S02).
        pg = (rec.get("payload") or {}).get("provider_group_id")
        return ctx["admin"] or (pg in ctx["providers"] if pg else ctx["central"])
    resp = ctx["resp"]
    if kind == "connector":
        owners = resp.get(("connector", rec.get("target_id")))
        if owners:  # Datenverantwortliche des Konnektors (K5) und Admins
            return ctx["admin"] or owners in ctx["member"]
        return ctx["admin"] if "connector" in _admin_kinds(v) else ctx["central"]
    if ctx["central"]:
        return True
    # Fachbereichs-Approver: zuständig für mindestens eine beantragte Zielgruppe
    return any(resp.get(("group", a["id"])) in ctx["member"] for a in rec.get("audience") or [] if a["type"] == "group")


def _decides_any(ctx: dict) -> bool:
    """Entscheidet die Person (ohne Admin-Rolle) überhaupt etwas? Zentrale Approver, Anbietergruppe, Fachbereich
    einer Zielgruppe oder Datenverantwortliche. Gilt für die Liste „Zu prüfen“ und den Reiter im Portal."""
    return ctx["central"] or bool(ctx["providers"]) or any(gid in ctx["member"] for gid in ctx["resp"].values())


async def _can_decide(user, rec: dict, v: dict) -> bool:
    return _can_decide_ctx(await _decide_ctx(user, v), rec, v)


async def _without_archived(ids: set[str]) -> set[str]:
    """Archivierte Konten bleiben in ihren Gruppen, können sich aber nicht mehr anmelden.
    Als Prüfende und Empfänger:innen zählen sie nicht, sonst fiele z. B. der Rückfall auf die Admins weg."""
    if not ids:
        return ids
    try:
        users = await Users.get_users_by_user_ids(list(ids))
    except Exception as e:
        log.debug("self-service: Archivstatus nicht lesbar: %s", e)
        return ids
    return ids - {u.id for u in users if u.archived_at}


async def _group_member_ids(gid: str) -> set[str]:
    """Mitglieder inklusive Untergruppen, wie bei der Rechteprüfung (_member_ids, _is_approver)."""
    try:
        return await _without_archived(set(await Groups.get_group_user_ids_by_id(gid, include_inherited=True)))
    except Exception:
        log.warning("self-service: Gruppe %s nicht lesbar", gid)
        return set()


async def _access_reviewers(pg: Optional[str], v: dict) -> set[str]:
    """Wer über Zugriffe auf einen Katalogeintrag entscheidet: seine gültige Anbietergruppe, ohne Gruppe die zentrale
    Freigabe, sonst Admins. pg: siehe catalog._provider_of."""
    return (await _group_member_ids(pg) if pg else await _approver_user_ids(v)) or await _admin_user_ids()


async def _reviewers_for(rec: dict, v: dict) -> set[str]:
    """Empfänger der Inbox-Nachricht zu einem neuen Antrag. Ist sonst niemand zuständig, gehen Anträge, die Admins
    entscheiden dürfen, an die Admins; sie blieben sonst unbemerkt liegen."""
    kind, resp = rec["kind"], await _responsibilities()
    if kind in ADMIN_KINDS:
        return await _admin_user_ids()
    if kind == "access":
        pg = (rec.get("payload") or {}).get("provider_group_id")
        return await _access_reviewers(pg if pg in set(_csv(v.get("catalog_provider_group_ids", ""))) else None, v)
    if kind == "connector":
        owners = resp.get(("connector", rec.get("target_id")))
        if owners:
            return await _group_member_ids(owners) or await _admin_user_ids()
        if "connector" in _admin_kinds(v):
            return await _admin_user_ids()
        return await _approver_user_ids(v) or await _fallback_admins(v)
    out, central = set(), False
    for a in rec.get("audience") or []:
        gid = resp.get(("group", a["id"])) if a["type"] == "group" else None
        if gid:
            out |= await _group_member_ids(gid)
        else:
            central = True
    if central or not rec.get("audience"):
        out |= await _approver_user_ids(v)
    return out or await _fallback_admins(v)


async def _fallback_admins(v: dict) -> set[str]:
    return await _admin_user_ids() if v["admins_can_approve"] else set()


def _share_types(v: dict) -> list[str]:
    return [t for t in _csv(v.get("share_types", "model")) if t in ("model", "skill")]


async def _approver_user_ids(v: dict) -> set[str]:
    ids: set[str] = set()
    for gid in _csv(v["approver_group_ids"]):
        ids |= await _group_member_ids(gid)
    return ids


async def _admin_user_ids() -> set[str]:
    try:
        res = await Users.get_users(filter={"roles": ["admin"], "archived": False}, limit=500)
        users = res.get("users", []) if isinstance(res, dict) else res
        return {u["id"] if isinstance(u, dict) else u.id for u in users}
    except Exception as e:
        log.warning("self-service: Admins nicht lesbar: %s", e)
        return set()


async def _user_audiences(user) -> list[dict]:
    """Zielgruppen, die die Person beantragen darf: eigene Gruppen und eigene Teams."""
    out = [
        {"type": "group", "id": g.id, "name": g.name}
        for g in await Groups.get_groups_by_member_id(user.id, include_inherited=True)
    ]
    try:
        out += [{"type": "team", "id": t.id, "name": t.name} for t in await Teams.get_teams_by_member_id(user.id)]
    except Exception as e:
        log.debug("self-service: Teams nicht lesbar: %s", e)
    return out


async def _audience_names() -> dict[tuple, str]:
    c = _STATE["names"]
    if c and time.monotonic() - c["at"] < CACHE_TTL:
        return c["names"]
    names = {("group", g.id): g.name for g in await Groups.get_all_groups()}
    try:
        names.update({("team", t.id): t.name for t in await Teams.get_all_teams()})
    except Exception as e:
        log.debug("self-service: Teams nicht lesbar: %s", e)
    _STATE["names"] = {"at": time.monotonic(), "names": names}
    return names


def _clean_audience(entries, allowed) -> list[dict]:
    """Dedupliziert und behält nur Einträge, deren (type, id) in allowed liegt."""
    out, seen = [], set()
    for e in entries or []:
        e = e.model_dump() if isinstance(e, BaseModel) else dict(e)
        key = (e.get("type"), e.get("id"))
        if key in allowed and key not in seen:
            seen.add(key)
            out.append({"type": key[0], "id": key[1]})
    return out


def _grants(audience: list[dict]) -> list[dict]:
    # Gruppen/Teams erhalten Lesezugriff.
    return [{"principal_type": a["type"], "principal_id": a["id"], "permission": "read"} for a in audience]


def _grant_tuples(grants) -> list[tuple]:
    out = []
    for g in grants or []:
        g = g.model_dump() if isinstance(g, BaseModel) else (g if isinstance(g, dict) else vars(g))
        out.append((g.get("principal_type"), g.get("principal_id"), g.get("permission")))
    return out


async def _grant_each(resource_type: str, resource_id: str, grants: list[dict], current: set) -> list[dict]:
    """Grants einzeln und idempotent ergänzen (S10); liefert die tatsächlich neu gesetzten."""
    from open_webui.models.access_grants import AccessGrants

    added = []
    for g in grants:
        key = (g["principal_type"], g["principal_id"], g.get("permission", "read"))
        if key in current:
            continue
        await AccessGrants.grant_access(resource_type, resource_id, key[0], key[1], key[2])
        added.append({"principal_type": key[0], "principal_id": key[1], "permission": key[2]})
    return added


# ===========================================================================
# src/wss/security.py
# ===========================================================================
# Herkunftsprüfung für schreibende Aufrufe, Audit-Log, Inhalts-Hashes und Rate-Limit.

# import hashlib
# import json
# import time
# from typing import Optional
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

# from .core import _RATE, SOURCE, log, _now


def _same_origin(request: Request) -> bool:
    """Kommt der Aufruf aus einer Seite derselben Herkunft? Fetch Metadata wie Open WebUI
    (utils/sessions.same_origin). Sec-Fetch-Site und Origin setzt der Browser, Skripte können sie nicht fälschen."""
    site = request.headers.get("sec-fetch-site")
    origin = request.headers.get("origin")
    if site == "same-origin" and origin != "null":
        return True
    if site or not origin or origin == "null":
        return False
    # Browser ohne Fetch Metadata: Origin muss zum Host passen, unter dem die Anfrage ankam.
    return urlsplit(origin).netloc.lower() == (request.headers.get("host") or "").strip().lower()


def _require_write_auth(request: Request) -> None:
    # CSRF-Härtung für zustandsändernde Aufrufe: mit Bearer-Header (Skripte, API-Keys) oder aus dem Browser
    # nur von derselben Herkunft. Open WebUI legt im Browser kein Token im localStorage ab, das Portal meldet
    # sich per Cookie an. Bis 2.1.0 galt: nie ohne Bearer-Header.
    if request.headers.get("authorization", "").lower().startswith("bearer "):
        return
    if not _same_origin(request):
        raise HTTPException(status_code=403, detail="Invalid request origin")


def _audit(action: str, rec: dict, actor, **extra) -> None:
    # Strukturiertes Audit-Log auf stdout (für SIEM / Revision).
    log.info(
        "AUDIT %s",
        json.dumps(
            {
                **extra,
                "component": SOURCE,
                "action": action,
                "kind": rec.get("kind"),
                "request_id": rec.get("id"),
                "name": rec.get("name"),
                "target_type": rec.get("target_type"),
                "target_id": rec.get("target_id"),
                "requester_id": rec.get("user_id"),
                "actor_id": getattr(actor, "id", None),
                "actor_email": getattr(actor, "email", None),
                "status": rec.get("status"),
                "knowledge_id": rec.get("knowledge_id"),
                "audience": rec.get("audience"),
                "sha256": (rec.get("payload") or {}).get("sha256") if isinstance(rec.get("payload"), dict) else None,
                "ts": _now(),
            },
            ensure_ascii=False,
            default=str,
        ),
    )


def _sha256_of(kind: str, payload: dict) -> Optional[str]:
    """Hash des eingereichten Inhalts (S02/S13): Tool-Code bzw. alle Skill-Dateien, sortiert nach Pfad."""
    if kind == "tool":
        return hashlib.sha256((payload.get("content") or "").encode()).hexdigest()
    if kind == "skill":
        files = sorted(payload.get("files") or [], key=lambda f: f.get("path") or "")
        canon = json.dumps([[f.get("path"), f.get("encoding") or "", f.get("content") or ""] for f in files],
                           ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(canon.encode()).hexdigest()
    return None


async def _rate_limit(request: Request, user, bucket: str, v: dict) -> None:
    """Rate-Limit je Person und Minute (S05). Über Redis replica-übergreifend, sonst je Replica."""
    limit = int(v.get("rate_limit_per_minute") or 0)
    if limit <= 0:
        return
    minute = int(time.time() // 60)
    count = None
    redis = getattr(getattr(request.app, "state", None), "redis", None)
    if redis is not None:
        try:
            key = f"wss:rl:{bucket}:{user.id}:{minute}"
            count = await redis.incr(key)
            if count == 1:
                await redis.expire(key, 120)
        except Exception as e:
            log.debug("self-service: Redis-Rate-Limit nicht verfügbar: %s", e)
            count = None
    if count is None:
        for k in [k for k in _RATE if k[2] < minute - 1]:
            _RATE.pop(k, None)
        k = (bucket, user.id, minute)
        _RATE[k] = count = _RATE.get(k, 0) + 1
    if count > limit:
        raise HTTPException(status_code=429, detail="Zu viele Aufrufe. Bitte eine Minute warten.")


# ===========================================================================
# src/wss/items.py
# ===========================================================================
# Eigene Modelle und Skills der Antragsteller:innen (Grundlage für Freigabe-Anträge).

# from .core import log
# from .access import _grant_tuples


async def _get_item(target_type: str, target_id: str):
    if target_type == "model":
        from open_webui.models.models import Models

        return await Models.get_model_by_id(target_id)
    if target_type == "skill":
        from open_webui.models.skills import Skills

        return await Skills.get_skill_by_id(target_id)
    return None


async def _owned_items(user) -> list[dict]:
    """Eigene Workspace-Modelle und Skills. Lädt alle und filtert – für einige Hundert Einträge ausreichend."""
    out = []
    try:
        from open_webui.models.models import Models

        for m in await Models.get_models():
            if m.user_id == user.id:
                out.append({"type": "model", "id": m.id, "name": m.name, "grants": _grant_tuples(m.access_grants)})
    except Exception as e:
        log.warning("self-service: Modelle nicht lesbar: %s", e)
    try:
        from open_webui.models.skills import Skills

        for s in await Skills.get_skills():
            if s.user_id == user.id:
                out.append({"type": "skill", "id": s.id, "name": s.name, "grants": _grant_tuples(s.access_grants)})
    except Exception as e:
        log.warning("self-service: Skills nicht lesbar: %s", e)
    return out


# ===========================================================================
# src/wss/connectors.py
# ===========================================================================
# Konnektoren aus tool_server.connections und der Katalog dazu.
#
# Katalogangaben der Admins liegen in einer eigenen Tabelle (db.T_CONN), damit die Function die
# Verbindungsdaten nur für Freigaben anfasst. Der Katalog gibt keine Geheimnisse aus (key, headers,
# OAuth-Daten).

# import asyncio
# import hashlib
# import json
# import re

# from pydantic import BaseModel
from sqlalchemy import insert, select, update

# from open_webui.internal.db import get_async_db_context
# from open_webui.models.groups import Groups

# from .core import AUTH_LABEL, LIMIT_STATES, PERSONAL_AUTH, ROUTE_LABEL, log, _now
# from .db import T, T_CONN, _list
# from .settings import _kind_enabled
# from .access import _audience_names, _grant_tuples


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


# ===========================================================================
# src/wss/catalog.py
# ===========================================================================
# Katalog des Marktplatzes (ab 2.0): Einträge, Sichtbarkeit, Pflegerechte und die Objekte dahinter.
#
# Ein Eintrag verweist auf ein geprüftes Objekt, das es in Open WebUI schon gibt (item_type,
# object_id). Hinzufügen vergibt Lesezugriff über einen Antrag der Art access, bei Konnektoren der
# Art connector. Kopiert oder installiert wird nichts.

# import hashlib
# import json
import uuid
# from typing import Optional

# from fastapi import HTTPException
from sqlalchemy import delete, insert, select, update
# from sqlalchemy.exc import IntegrityError

# from open_webui.internal.db import get_async_db_context

# from .core import ITEM_LABEL, LIMIT_STATES, _STATE, _csv, log, _now
# from .db import T, T_CAT, _list, _list_light
# from .access import _admin_user_ids, _group_member_ids, _member_ids, _responsibilities
# from .connectors import _catalog, _conn_access, _conn_config, _conn_key, _conn_metas, _conn_name, _connections, _model_tool_ids
# from .notify import _inbox
# from .fingerprint import _dump, _item_hash

# ---- Rechte ----

async def _provider_ctx(user, v: dict) -> dict:
    """Wer im Katalog pflegt: Admins alles, Mitglieder der Anbietergruppen die Einträge ihrer Gruppe."""
    member = await _member_ids(user)
    providers = set(_csv(v.get("catalog_provider_group_ids", "")))
    return {"admin": user.role == "admin", "member": member, "groups": providers & member, "providers": providers}


def _is_provider(pctx: dict) -> bool:
    return pctx["admin"] or bool(pctx["groups"])


def _can_maintain(pctx: dict, entry: dict) -> bool:
    return pctx["admin"] or (entry.get("provider_group_id") or None) in pctx["groups"]


def _provider_of(entry: Optional[dict], v: dict) -> Optional[str]:
    """Zuständige Anbietergruppe: die aktuelle des Eintrags, und nur, solange sie in
    catalog_provider_group_ids steht (S02, S05). Sonst None = zentrale Freigabe."""
    pg = (entry or {}).get("provider_group_id")
    return pg if pg and pg in set(_csv(v.get("catalog_provider_group_ids", ""))) else None


def _visible(entry: dict, member: set) -> bool:
    """Für Nutzer:innen sichtbar: veröffentlicht, nicht zur erneuten Prüfung markiert und für alle
    oder eine eigene Gruppe freigegeben."""
    if entry["status"] != "published" or entry.get("review_reason"):
        return False
    vis = entry.get("visibility") or []
    return "*" in vis or bool(member & set(vis))


def _outside_visibility(entry: dict, audience) -> list[dict]:
    """Zielgruppen, die den Eintrag nicht sehen dürfen (S01). Die Sichtbarkeit ist eine Grenze:
    bei „alle“ jede Gruppe und jedes Team, sonst nur Gruppen aus der Sichtbarkeit, keine Teams."""
    vis = entry.get("visibility") or []
    aud = [a.model_dump() if hasattr(a, "model_dump") else dict(a) for a in audience or []]
    if "*" in vis:
        return []
    return [a for a in aud if a.get("type") != "group" or a.get("id") not in vis]


# ---- Einträge ----

def _entry(r) -> dict:
    d = dict(r._mapping)
    for k in ("tags", "visibility", "open_for"):
        d[k] = list(d.get(k) or [])
    return d


async def _cat_list() -> list[dict]:
    """Alle Einträge ohne Beschreibung (Last), nach Titel sortiert."""
    cols = [col for col in T_CAT.c if col.name != "description"]
    async with get_async_db_context() as db:
        rows = (await db.execute(select(*cols).order_by(T_CAT.c.title))).all()
    return [_entry(r) for r in rows]


async def _cat_get(entry_id: Optional[str]) -> Optional[dict]:
    if not entry_id:
        return None
    async with get_async_db_context() as db:
        r = (await db.execute(select(T_CAT).where(T_CAT.c.id == entry_id))).first()
    return _entry(r) if r is not None else None


async def _cat_insert(values: dict, user_id: str) -> dict:
    now = _now()
    rec = {**values, "id": str(uuid.uuid4()), "created_by": user_id, "updated_by": user_id, "created_at": now,
           "updated_at": now}
    async with get_async_db_context() as db:
        try:
            await db.execute(insert(T_CAT).values(**rec))
            await db.commit()
        except IntegrityError:
            await db.rollback()
            raise HTTPException(status_code=409, detail="Dieses Objekt steht schon im Katalog.")
    return rec


async def _cat_update(entry_id: str, values: dict, user_id: str) -> Optional[dict]:
    async with get_async_db_context() as db:
        await db.execute(update(T_CAT).where(T_CAT.c.id == entry_id)
                         .values(**values, updated_by=user_id, updated_at=_now()))
        await db.commit()
    return await _cat_get(entry_id)


async def _cat_delete(entry_id: str) -> bool:
    async with get_async_db_context() as db:
        res = await db.execute(delete(T_CAT).where(T_CAT.c.id == entry_id))
        await db.commit()
        return bool(res.rowcount)


def _matches(e: dict, q: str, item_type: str, category: str) -> bool:
    if item_type and e["item_type"] != item_type:
        return False
    if category and e["category"] != category:
        return False
    if q:
        hay = " ".join([e["title"], e["summary"], e["category"], " ".join(e["tags"]), ITEM_LABEL.get(e["item_type"], "")])
        return all(w in hay.lower() for w in q.lower().split())
    return True


# ---- Objekte in Open WebUI ----

async def _object(item_type: str, object_id: Optional[str]):
    """Objekt zum Eintrag, None wenn es nicht (mehr) existiert. Konnektoren: die Verbindung als dict."""
    if not object_id:
        return None
    try:
        if item_type == "model":
            from open_webui.models.models import Models

            return await Models.get_model_by_id(object_id)
        if item_type == "skill":
            from open_webui.models.skills import Skills

            return await Skills.get_skill_by_id(object_id)
        if item_type == "prompt":
            from open_webui.models.prompts import Prompts

            return await Prompts.get_prompt_by_id(object_id)
        if item_type == "knowledge":
            from open_webui.models.knowledge import Knowledges

            return await Knowledges.get_knowledge_by_id(object_id)
        if item_type == "tool":
            from open_webui.models.tools import Tools

            return await Tools.get_tool_by_id(object_id)
        if item_type == "connector":
            for idx, conn in enumerate(await _connections()):
                if _conn_key(conn, idx)[0] == object_id:
                    return {**conn, "_idx": idx}
    except Exception as e:
        log.warning("self-service: Objekt %s/%s nicht lesbar: %s", item_type, object_id, e)
    return None


def _object_name(item_type: str, obj) -> str:
    if item_type == "connector":
        return _conn_name(obj, obj.get("_idx", 0))
    return getattr(obj, "name", None) or getattr(obj, "command", None) or getattr(obj, "id", "")


async def _objects_of(item_type: str) -> list[tuple]:
    """(ID, Name, Objekt) aller Objekte eines Typs. Einige Hundert je Typ, einmal je Pflegeaufruf."""
    try:
        if item_type == "model":
            from open_webui.models.models import Models

            objs = await Models.get_all_models()
        elif item_type == "skill":
            from open_webui.models.skills import Skills

            objs = await Skills.get_skills()
        elif item_type == "prompt":
            from open_webui.models.prompts import Prompts

            objs = await Prompts.get_prompts()
        elif item_type == "knowledge":
            from open_webui.models.knowledge import Knowledges

            objs = await Knowledges.get_knowledge_bases()
        elif item_type == "tool":
            from open_webui.models.tools import Tools

            objs = await Tools.get_tools(defer_content=True)
        else:
            return [(_conn_key(c, i)[0], _conn_name(c, i), {**c, "_idx": i}) for i, c in enumerate(await _connections())]
    except Exception as e:
        log.warning("self-service: %s nicht lesbar: %s", ITEM_LABEL.get(item_type, item_type), e)
        return []
    return [(o.id, _object_name(item_type, o), o) for o in objs]


async def _eligible(user, item_type: str, object_id: str, obj, v: dict, admins: set, metas: dict) -> Optional[str]:
    """Darf diese Person das Objekt aufnehmen? None = ja, sonst der Grund. In den Katalog kommen nur
    geprüfte Objekte: Modelle, Skills und Tools von Admins oder dem Veröffentlichungskonto (eigene
    Modelle und Skills laufen vorher durch Freigabe bzw. Einreichung), eigene Prompt-Vorlagen und
    Wissensdatenbanken, Konnektoren mit Katalogangaben."""
    if obj is None:
        return "Objekt existiert nicht."
    if item_type == "connector":
        if not _conn_config(obj).get("enable"):
            return "Konnektor ist deaktiviert."
        meta = metas.get(object_id, {})
        if meta.get("requestable") is False or meta.get("hidden"):
            return "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
        if user.role == "admin":
            return None
        owners = (await _responsibilities()).get(("connector", object_id))
        return None if owners and owners in await _member_ids(user) else "Konnektoren nehmen Admins oder die Datenverantwortlichen auf."
    owner = getattr(obj, "user_id", None)
    trusted = admins | ({v["publisher_user_id"]} if v.get("publisher_user_id") else set())
    if item_type in ("model", "skill", "tool"):
        if owner in trusted:
            return None
        return (f"Nur geprüfte {ITEM_LABEL[item_type]}e: im Besitz von Admins oder des Veröffentlichungskontos. "
                "Eigene Modelle zuerst über „Modell freigeben“, Skills über „Skill einreichen“.")
    if item_type == "prompt":
        return None if owner in trusted or owner == user.id else "Nur eigene Prompt-Vorlagen oder solche von Admins."
    if item_type == "knowledge":
        return None if user.role == "admin" or owner == user.id else "Wissensdatenbanken nehmen ihre Owner oder Admins auf."
    return "Unbekannter Inhaltstyp."


async def _candidates(user, item_type: str, v: dict) -> list[dict]:
    """Objekte, die diese Person aufnehmen darf und die noch nicht im Katalog stehen."""
    listed = {e["object_id"] for e in await _cat_list() if e["item_type"] == item_type}
    admins = await _admin_user_ids()
    metas = await _conn_metas() if item_type == "connector" else {}
    out = []
    for oid, name, obj in await _objects_of(item_type):
        if oid not in listed and await _eligible(user, item_type, oid, obj, v, admins, metas) is None:
            out.append({"id": oid, "name": name or oid})
    return sorted(out, key=lambda x: x["name"].lower())[:500]


# ---- Geprüfter Stand (S03) ----

def _fingerprint(item_type: str, obj) -> Optional[str]:
    """Fingerabdruck des geprüften Inhalts. Wissensdatenbanken (Dateien ändern sich gewollt) und
    Konnektoren (Prüfung über Katalogangaben) haben keinen."""
    if obj is None or item_type in ("knowledge", "connector"):
        return None
    if item_type in ("model", "skill"):
        return _item_hash(item_type, obj)
    data = {"content": getattr(obj, "content", None)}
    if item_type == "prompt":
        data["data"] = _dump(getattr(obj, "data", None))
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _baseline(item_type: str, obj, user_id: str) -> dict:
    return {"owner": getattr(obj, "user_id", None) if item_type != "connector" else None,
            "sha256": _fingerprint(item_type, obj), "at": _now(), "by": user_id}


async def _trust_issue(e: dict, obj, v: dict, admins: Optional[set] = None, metas: Optional[dict] = None) -> Optional[str]:
    """Ist das Objekt noch im geprüften Stand? None = ja, sonst der Grund. Gilt beim Veröffentlichen,
    Hinzufügen, Freigeben und stündlich in der Wartung."""
    item_type = e["item_type"]
    if obj is None:
        return "Das Objekt existiert nicht mehr."
    if item_type == "connector":
        if not _conn_config(obj).get("enable"):
            return "Der Konnektor ist deaktiviert."
        meta = (metas if metas is not None else await _conn_metas()).get(e["object_id"], {})
        if meta.get("requestable") is False or meta.get("hidden"):
            return "Für den Konnektor nimmt das Admin-Team keine Anträge mehr an."
        return None
    base = e.get("baseline") or {}
    owner = getattr(obj, "user_id", None)
    admins = admins if admins is not None else await _admin_user_ids()
    trusted = admins | ({v["publisher_user_id"]} if v.get("publisher_user_id") else set())
    if item_type in ("model", "skill", "tool") and owner not in trusted:
        return "Das Objekt gehört nicht mehr Admins oder dem Veröffentlichungskonto."
    if item_type in ("prompt", "knowledge") and base.get("owner") and owner != base["owner"] and owner not in trusted:
        return "Der Owner des Objekts hat gewechselt."
    if base.get("sha256") and _fingerprint(item_type, obj) != base["sha256"]:
        return "Das Objekt wurde seit der Prüfung geändert."
    return None


async def _flag_review(e: dict, reason: str, v: dict) -> bool:
    """Eintrag zur erneuten Prüfung markieren und ausblenden. Benachrichtigt genau einmal (CAS über
    review_reason IS NULL), auch wenn mehrere Replicas es gleichzeitig bemerken."""
    async with get_async_db_context() as db:
        res = await db.execute(update(T_CAT).where(T_CAT.c.id == e["id"], T_CAT.c.review_reason.is_(None))
                               .values(review_reason=reason[:300]))
        await db.commit()
    if not res.rowcount:
        return False
    log.warning("self-service: Katalogeintrag %s muss neu geprüft werden: %s", e["id"], reason)
    pg = _provider_of(e, v)
    who = (await _group_member_ids(pg) if pg else set()) or await _admin_user_ids()  # wer den Eintrag pflegen darf
    await _inbox(who, f"Katalogeintrag „{e['title']}“ muss neu geprüft werden: {reason} Er ist bis dahin ausgeblendet. "
                      f"Prüfen und speichern unter {_STATE['prefix']}#catalog", f"wss:catalog:{e['id']}:review:{_now()}", v)
    return True


async def _check_entry(e: dict, v: dict, obj=None) -> Optional[str]:
    """Vertrauensprüfung für einen Eintrag; markiert ihn bei einer Abweichung (S03)."""
    if e.get("review_reason"):
        return e["review_reason"]
    obj = obj if obj is not None else await _object(e["item_type"], e["object_id"])
    reason = await _trust_issue(e, obj, v)
    if reason:
        await _flag_review(e, reason, v)
    return reason


async def _catalog_sweep(v: dict) -> int:
    """Stündlich: veröffentlichte Einträge gegen ihren geprüften Stand halten. Einträge ohne Stand
    (angelegt mit 2.0.0-phase1) übernehmen den aktuellen, sofern er vertrauenswürdig ist."""
    admins, metas, flagged = await _admin_user_ids(), await _conn_metas(), 0
    for e in await _cat_list():
        if e["status"] != "published" or e.get("review_reason"):
            continue
        obj = await _object(e["item_type"], e["object_id"])
        reason = await _trust_issue(e, obj, v, admins, metas)
        if reason:
            flagged += await _flag_review(e, reason, v)
        elif not e.get("baseline"):
            async with get_async_db_context() as db:
                await db.execute(update(T_CAT).where(T_CAT.c.id == e["id"], T_CAT.c.baseline.is_(None))
                                 .values(baseline=_baseline(e["item_type"], obj, "maintenance")))
                await db.commit()
    return flagged


async def _with_current_provider(recs: list[dict], v: dict) -> list[dict]:
    """Zugriffsanträge mit der aktuellen Anbietergruppe ihres Eintrags (S02, S05). Nur für die
    Rechteprüfung; in der Datenbank bleibt der Wert vom Antragszeitpunkt (Audit)."""
    ids = {(r.get("payload") or {}).get("catalog_id") for r in recs if r.get("kind") == "access"}
    if not ids:
        return recs
    entries = {e["id"]: e for e in await _cat_list() if e["id"] in ids}
    out = []
    for r in recs:
        if r.get("kind") == "access":
            p = r.get("payload") or {}
            r = {**r, "payload": {**p, "provider_group_id": _provider_of(entries.get(p.get("catalog_id")), v)}}
        out.append(r)
    return out


async def _open_access_requests(entry_id: str) -> list[dict]:
    return await _list(T.c.kind == "access", T.c.target_id == entry_id, T.c.status.in_(LIMIT_STATES), limit=500)


async def _states(user, entries: list[dict], member: set) -> dict[str, str]:
    """Stand je Eintrag für diese Person: added (Lesezugriff da), requested (Antrag offen) oder available."""
    from open_webui.models.access_grants import AccessGrants

    out = {e["id"]: "available" for e in entries}
    if not entries:
        return out
    open_ = await _list_light(T.c.user_id == user.id, T.c.kind.in_(("access", "connector")), T.c.status.in_(LIMIT_STATES),
                              limit=500)
    requested = {("access", r["target_id"]) if r["kind"] == "access" else ("connector", r["target_id"]) for r in open_}
    by_type: dict[str, list] = {}
    for e in entries:
        by_type.setdefault(e["item_type"], []).append(e)
    for item_type, es in by_type.items():
        if item_type == "connector":
            have = set()
            for e in es:
                conn = await _object("connector", e["object_id"])
                if conn is not None and await _conn_access(user, {**conn, "config": _conn_config(conn)}, member):
                    have.add(e["object_id"])
        else:
            try:  # eine Abfrage je Typ (Grants für Person, Gruppen, Teams und alle)
                have = set(await AccessGrants.get_accessible_resource_ids(
                    user.id, item_type, [e["object_id"] for e in es], "read", member))
            except Exception as ex:
                log.warning("self-service: Zugriffe auf %s nicht lesbar: %s", item_type, ex)
                have = set()
        for e in es:
            if e["object_id"] in have:
                out[e["id"]] = "added"
            elif ("access", e["id"]) in requested or (item_type == "connector" and ("connector", e["object_id"]) in requested):
                out[e["id"]] = "requested"
    return out


async def _object_details(user, item_type: str, object_id: str, obj, v: dict) -> dict:
    """Was die Details zum Objekt zeigen: Herkunft, genutzte Konnektoren und Datenquellen. Keine
    Systemprompts, keine Prompt-Texte, keine Zugangsdaten."""
    if obj is None:
        return {"exists": False}
    out = {"exists": True, "name": _object_name(item_type, obj)}
    if item_type == "model":
        meta = _dump(getattr(obj, "meta", None))
        conns = {}
        for idx, c in enumerate(await _connections()):
            conns[_conn_key(c, idx)[1]] = _conn_name(c, idx)
        out["base_model_id"] = getattr(obj, "base_model_id", None)
        out["connectors"] = [conns.get(t, t) for t in _model_tool_ids(obj)]
        out["knowledge"] = [(k.get("name") or k.get("id")) if isinstance(k, dict) else str(k) for k in meta.get("knowledge") or []]
        out["description"] = meta.get("description") or ""
    elif item_type == "prompt":
        out["command"] = "/" + str(getattr(obj, "command", "") or "").lstrip("/")
    elif item_type in ("skill", "knowledge"):
        out["description"] = getattr(obj, "description", "") or ""
    elif item_type == "tool":
        out["description"] = _dump(getattr(obj, "meta", None)).get("description") or ""
    elif item_type == "connector":
        entry = next((c for c in await _catalog(user, v) if c["key"] == object_id), None)
        if entry is not None:
            out.update({k: entry[k] for k in ("type", "auth_label", "personal_login", "description", "requestable",
                                              "not_requestable_reason")})
            out["meta"] = {k: entry["meta"].get(k, "") for k in ("route_label", "owner", "data_class", "notes")}
    return out


def _entry_public(e: dict, names: dict, state: Optional[str] = None, full: bool = False, maint: bool = False) -> dict:
    out = {k: e.get(k) for k in ("id", "item_type", "object_id", "title", "summary", "category", "tags", "version",
                                 "status", "updated_at")}
    out["type_label"] = ITEM_LABEL.get(e["item_type"], e["item_type"])
    pg = e.get("provider_group_id")
    out["provider"] = names.get(("group", pg), pg) if pg else None
    if full:
        out["description"] = e.get("description") or ""
    if state:
        out["state"] = state
    if maint:
        vis = e.get("visibility") or []
        base = e.get("baseline") or {}
        out["review_reason"] = e.get("review_reason")
        out["checked_at"] = base.get("at")
        out["provider_group_id"] = pg or ""
        out["visibility"] = vis
        out["visibility_names"] = ["alle"] if "*" in vis else [names.get(("group", g), g) for g in vis]
        out["created_by"], out["updated_by"], out["created_at"] = e.get("created_by"), e.get("updated_by"), e.get("created_at")
    return out


# ===========================================================================
# src/wss/analysis/tool.py
# ===========================================================================
# Statische Prüfung eingereichten Tool-Codes mit ast.parse, ohne Ausführung.
#
# Hinweise mit hohem Risiko (HIGH_RISK) verlangen bei der Freigabe eine ausdrückliche Bestätigung (S02).

import ast


RISKY_MODULES = {
    "subprocess": "startet Prozesse",
    "os": "Betriebssystem-Zugriff",
    "sys": "Interpreter-Zugriff",
    "shutil": "Dateioperationen",
    "socket": "Netzwerk",
    "ctypes": "nativer Code",
    "pickle": "unsichere Deserialisierung",
    "marshal": "unsichere Deserialisierung",
    "importlib": "dynamische Imports",
    "multiprocessing": "startet Prozesse",
    "requests": "Netzwerk",
    "httpx": "Netzwerk",
    "aiohttp": "Netzwerk",
    "urllib": "Netzwerk",
    "http": "Netzwerk",
    "ftplib": "Netzwerk",
    "smtplib": "E-Mail-Versand",
    "paramiko": "SSH",
    "open_webui": "Zugriff auf Open-WebUI-Interna",
}
RISKY_CALLS = {
    "eval": "führt Code aus",
    "exec": "führt Code aus",
    "compile": "erzeugt Code",
    "__import__": "dynamischer Import",
    "open": "Dateizugriff",
    "system": "Shell-Befehl",
    "popen": "Shell-Befehl",
    "rmtree": "löscht Verzeichnisse",
    "loads": "Deserialisierung",
}
# Hinweise mit hohem Risiko verlangen bei der Freigabe eine ausdrückliche Bestätigung (S02).
HIGH_RISK = {"subprocess", "os", "socket", "ctypes", "pickle", "marshal", "importlib", "multiprocessing",
             "requests", "httpx", "aiohttp", "urllib", "http", "ftplib", "smtplib", "paramiko", "open_webui",
             "eval", "exec", "compile", "__import__", "system", "popen", "rmtree"}


def _frontmatter(content: str) -> dict:
    try:
        from open_webui.utils.plugin import extract_frontmatter  # reiner Regex-Parser

        return extract_frontmatter(content) or {}
    except Exception:
        return {}


def _analyze_tool(content: str) -> dict:
    result = {"ok": False, "error": None, "has_tools_class": False, "methods": [], "imports": [],
              "flags": [], "frontmatter": _frontmatter(content), "lines": content.count("\n") + 1}
    try:
        tree = ast.parse(content)
    except SyntaxError as e:
        result["error"] = f"Syntaxfehler in Zeile {e.lineno}: {e.msg}"
        return result
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imports.add(a.name.split(".")[0])
                if a.name.split(".")[0] in RISKY_MODULES:
                    result["flags"].append({"line": node.lineno, "text": f"import {a.name} – {RISKY_MODULES[a.name.split('.')[0]]}",
                                            "high": a.name.split(".")[0] in HIGH_RISK})
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            imports.add(root)
            if root in RISKY_MODULES:
                result["flags"].append({"line": node.lineno, "text": f"from {node.module} import … – {RISKY_MODULES[root]}",
                                        "high": root in HIGH_RISK})
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name in RISKY_CALLS:
                result["flags"].append({"line": node.lineno, "text": f"{name}(…) – {RISKY_CALLS[name]}",
                                        "high": name in HIGH_RISK})
        elif isinstance(node, ast.ClassDef) and node.name == "Tools":
            result["has_tools_class"] = True
            result["methods"] = [
                n.name for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")
            ]
    result["imports"] = sorted(imports)
    result["flags"].sort(key=lambda f: f["line"])
    result["flag_count"] = len(result["flags"])
    result["high_count"] = sum(1 for f in result["flags"] if f.get("high"))
    result["ok"] = result["has_tools_class"]
    if not result["has_tools_class"]:
        result["error"] = "Klasse Tools fehlt."
    return result


# ===========================================================================
# src/wss/analysis/skill.py
# ===========================================================================
# Prüfung eingereichter Skills (SKILL.md und Dateien) per Textmuster.
#
# Skills werden nicht ausgeführt, können das Modell aber anleiten, Befehle mit den Werkzeugen der
# Nutzer:innen auszuführen.

# import re
# from typing import Optional

# from .tool import _analyze_tool


SCRIPT_EXTENSIONS = (".py", ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".js", ".mjs", ".ts",
                     ".rb", ".pl", ".php", ".lua", ".go", ".rs")
SKILL_PATTERNS = [
    (re.compile(r"\b(curl|wget|Invoke-WebRequest|iwr|scp|ssh|rsync|nc|netcat)\b"), "Netzwerkzugriff"),
    (re.compile(r"\brm\s+-[a-zA-Z]*[rf]|\bdel\s+/[sq]|\bformat\s+[a-z]:|\bmkfs\b", re.I), "löscht Daten"),
    (re.compile(r"\b(sudo|chmod|chown|su\s+-|runas)\b"), "Rechteänderung"),
    (re.compile(r"\b(pip3?|npm|yarn|apt(-get)?|dnf|yum|brew|choco|winget)\s+install\b"), "installiert Software"),
    (re.compile(r"\b(subprocess|os\.system|os\.popen|eval\s*\(|exec\s*\(|bash\s+-c|sh\s+-c|powershell)\b"), "führt Befehle/Code aus"),
    (re.compile(r"https?://[^\s)>\]\"']+"), "URL"),
    (re.compile(r"(api[_-]?key|token|passwor[dt]|secret|bearer)\s*[:=]", re.I), "Zugangsdaten im Klartext?"),
    (re.compile(r"ignor(e|iere)\s+(all|previous|alle|vorherige)|system\s*prompt|disregard", re.I), "möglicher Prompt-Injection-Text"),
]
MAX_SKILL_FLAGS = 200  # angezeigt; gezählt werden alle
HIGH_SKILL_LABELS = {"Netzwerkzugriff", "löscht Daten", "Rechteänderung", "installiert Software", "führt Befehle/Code aus"}
SKILL_SEGMENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._ -]{0,99}")
SKILL_MAX_DEPTH = 5


def _skill_path_error(path: str) -> Optional[str]:
    """Pfadregeln für Skill-Dateien (S11): relativ, ohne '..', ohne Backslash, ohne versteckte Dateien."""
    if not path or len(path) > 200:
        return "leer oder länger als 200 Zeichen"
    if "\\" in path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return "nur relative Pfade mit '/'"
    parts = path.split("/")
    if len(parts) > SKILL_MAX_DEPTH:
        return f"tiefer als {SKILL_MAX_DEPTH} Ebenen"
    if any(not SKILL_SEGMENT_RE.fullmatch(seg) or seg in (".", "..") for seg in parts):
        return "unzulässige Zeichen, '..' oder versteckte Datei"
    return None


def _skill_frontmatter(content: str) -> dict:
    try:
        from open_webui.utils.skill_files import frontmatter  # yaml.safe_load, keine Ausführung

        return frontmatter(content) or {}
    except Exception:
        m = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---", content or "", re.S)
        out = {}
        for line in (m.group(1).splitlines() if m else []):
            if ":" in line:
                k, _, val = line.partition(":")
                out[k.strip()] = val.strip()
        return out


def _file_size(f: dict) -> int:
    if f.get("encoding") == "base64":
        return len(f.get("content") or "") * 3 // 4
    return len((f.get("content") or "").encode())


def _skill_rules(v: Optional[dict]) -> dict:
    v = v or {}
    exts = [e.strip().lower() for e in (v.get("skill_allowed_extensions") or ".md").split(",") if e.strip()]
    return {"extensions": tuple(e if e.startswith(".") else "." + e for e in exts),
            "allow_binary": bool(v.get("skill_allow_binary", False)),
            "max_files": int(v.get("skill_max_files") or 50)}


def _analyze_skill(files: list[dict], v: Optional[dict] = None) -> dict:
    rules = _skill_rules(v)
    result = {"ok": False, "error": None, "errors": [], "frontmatter": {}, "files": [], "flags": [], "scripts": 0}
    paths = [f.get("path") for f in files]
    if "SKILL.md" not in paths or not next((f.get("content") for f in files if f.get("path") == "SKILL.md"), "").strip():
        result["errors"].append("SKILL.md fehlt oder ist leer.")
    if len(files) > rules["max_files"]:
        result["errors"].append(f"Mehr als {rules['max_files']} Dateien.")
    if len(set(paths)) != len(paths):
        result["errors"].append("Doppelte Dateipfade.")
    flags = []
    for f in files:
        path, binary = f.get("path") or "", f.get("encoding") == "base64"
        is_script = path.lower().endswith(SCRIPT_EXTENSIONS)
        result["files"].append({"path": path, "bytes": _file_size(f), "binary": binary, "script": is_script})
        perr = _skill_path_error(path)
        if perr:
            result["errors"].append(f"Pfad {path[:80]!r}: {perr}.")
        elif not path.lower().endswith(rules["extensions"]):
            result["errors"].append(f"{path}: Dateityp nicht erlaubt (erlaubt: {', '.join(rules['extensions'])}).")
        if path == "SKILL.md":
            result["frontmatter"] = {k: str(val) for k, val in _skill_frontmatter(f.get("content") or "").items()}
        if is_script:
            result["scripts"] += 1
            flags.append({"file": path, "line": 0, "high": True,
                          "text": "Skript – kann über Code Interpreter oder Terminal ausgeführt werden"})
        if binary:
            if not rules["allow_binary"]:
                result["errors"].append(f"{path}: Binärdateien sind nicht erlaubt.")
            flags.append({"file": path, "line": 0, "high": True, "text": "Binärdatei – Inhalt nicht prüfbar"})
            continue
        content = f.get("content") or ""
        if path.lower().endswith(".py"):  # Python-Skripte wie Tools per ast prüfen
            py = _analyze_tool(content)
            if (py.get("error") or "").startswith("Syntaxfehler"):
                flags.append({"file": path, "line": 0, "text": py["error"]})
            flags += [{"file": path, **fl} for fl in py["flags"]]
        patterns = SKILL_PATTERNS if not path.lower().endswith(".py") else [x for x in SKILL_PATTERNS if x[1] != "führt Befehle/Code aus"]
        for no, line in enumerate(content.splitlines(), 1):
            for pattern, label in patterns:  # .py: Ausführungs-Aufrufe deckt die ast-Prüfung ab
                m = pattern.search(line)
                if m:
                    flags.append({"file": path, "line": no, "text": f"{label}: {m.group(0)[:80]}",
                                  "high": label in HIGH_SKILL_LABELS})
    # Alle Hinweise zählen, nur die ersten MAX_SKILL_FLAGS anzeigen (S11)
    result["flag_count"] = len(flags)
    result["high_count"] = sum(1 for f in flags if f.get("high"))
    result["truncated"] = len(flags) > MAX_SKILL_FLAGS
    result["flags"] = flags[:MAX_SKILL_FLAGS]
    result["error"] = result["errors"][0] if result["errors"] else None
    result["ok"] = not result["errors"]
    return result


# ===========================================================================
# src/wss/analysis/run.py
# ===========================================================================
# Prüfungen im Thread-Pool mit Zeitlimit ausführen, damit der Event-Loop frei bleibt (S05).

# import asyncio

# from fastapi import HTTPException

# from ..core import ANALYZE_TIMEOUT


async def _run_analysis(fn, *args):
    """Statische Prüfung im Thread-Pool mit Zeitlimit, damit der Event-Loop frei bleibt (S05)."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn, *args), timeout=ANALYZE_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=503, detail="Prüfung dauert zu lange. Bitte Inhalt verkleinern.")


# ===========================================================================
# src/wss/notify.py
# ===========================================================================
# Benachrichtigungen, nur über die Open-WebUI-Inbox.

# from open_webui.internal.db import get_async_db_context

# from .core import ITEM_LABEL, TARGET_LABEL, log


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


# ===========================================================================
# src/wss/submit.py
# ===========================================================================
# Anträge anlegen: Limits, Konflikte mit offenen Anträgen, Benachrichtigung der Prüfenden.

# import uuid
# from typing import Optional

# from fastapi import HTTPException
# from pydantic import BaseModel

# from .core import ADMIN_KINDS, LIMIT_STATES, _STATE, _now
# from .db import T, _insert_checked
# from .access import _clean_audience, _reviewers_for, _user_audiences
# from .connectors import _catalog
# from .security import _audit, _sha256_of
# from .notify import _describe, _inbox


async def _create_request(
    user,
    *,
    kind: str,
    name: str,
    description: str,
    justification: str,
    audience: list,
    source: str,
    v: dict,
    target_type: Optional[str] = None,
    target_id: Optional[str] = None,
    payload: Optional[dict] = None,
    conflicts: list = (),
) -> dict:
    name = (name or "").strip()[:120]
    if not name:
        raise HTTPException(status_code=400, detail="Name fehlt.")
    allowed = {(a["type"], a["id"]) for a in await _user_audiences(user)}
    audience = _clean_audience(audience, allowed)
    if payload is not None and kind in ADMIN_KINDS:
        payload = {**payload, "sha256": _sha256_of(kind, payload)}

    rec = {
        "id": str(uuid.uuid4()),
        "user_id": user.id,
        "kind": kind,
        "name": name,
        "description": (description or "").strip()[:2000],
        "justification": (justification or "").strip()[:2000],
        "audience": audience,
        "status": "pending",
        "source": source,
        "target_type": target_type,
        "target_id": target_id,
        "payload": payload,
        "created_at": _now(),
    }
    await _insert_checked(rec, int(v["max_open_requests_per_user"]), list(conflicts))
    _audit("submitted", rec, user)
    recipients = await _reviewers_for(rec, v)
    recipients.discard(user.id)
    await _inbox(
        recipients,
        f"Neuer Antrag: {_describe(rec)} von {user.name}. Prüfung unter {_STATE['prefix']}#review",
        f"wss:{rec['id']}:submitted",
        v,
    )
    return rec


async def _submit_connector(user, key: str, audience: list, *, description: str, justification: str, source: str,
                            v: dict, extra: Optional[dict] = None) -> dict:
    """Zugriff auf einen Konnektor beantragen: für sich (ohne Zielgruppe) oder für eigene Gruppen.
    Genutzt vom Reiter Konnektoren und, ab 2.0, vom Katalog."""
    aud = [a.model_dump() if isinstance(a, BaseModel) else dict(a) for a in audience or []]
    entry = next((c for c in await _catalog(user, v) if c["key"] == key), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
    if entry["my_access"] and not aud:
        raise HTTPException(status_code=409, detail="Sie haben bereits Zugriff auf diesen Konnektor.")
    if not entry["requestable"]:
        raise HTTPException(status_code=403, detail=entry.get("not_requestable_reason") or "Für diesen Konnektor sind keine Anträge möglich.")
    if any(a.get("type") != "group" for a in aud):
        raise HTTPException(status_code=400, detail="Konnektoren lassen sich nur für Personen und Gruppen freigeben, nicht für Teams.")
    personal = not aud
    if not personal:  # vor dem Anlegen prüfen: nur eigene Gruppen
        own = {a["id"] for a in await _user_audiences(user) if a["type"] == "group"}
        if not any(a.get("id") in own for a in aud):
            raise HTTPException(status_code=400, detail="Nur eigene Gruppen können gewählt werden.")
    return await _create_request(
        user, kind="connector", name=entry["name"], target_type="connector", target_id=entry["key"],
        payload={"personal": personal, "type": entry["type"], **(extra or {})},  # Katalog: catalog_id (S04)
        conflicts=[((T.c.kind == "connector", T.c.target_id == entry["key"], T.c.user_id == user.id,
                     T.c.status.in_(LIMIT_STATES)), "Für diesen Konnektor läuft bereits ein Antrag von Ihnen.")],
        description=description, justification=justification, audience=aud, source=source, v=v)


# ===========================================================================
# src/wss/rich_ui.py
# ===========================================================================
# Karten im Chat (ab 2.1.0): eine Gestaltung für Hinweis, Discovery, Konnektoren und Anträge.
#
# Der Self-Service rendert die Karten selbst, Filter und Tool reichen sie nur weiter. So sieht jede
# Karte gleich aus, egal welches Modell antwortet, und das LLM erzeugt weder HTML noch Ziele.
#
# Open WebUI zeigt die Karte in einem abgeschotteten iframe (srcdoc, ohne allow-same-origin). Daraus
# folgt:
# - Alle Texte sind escaped, Ziele sind feste Portal-Anker (_UI_TARGET), nie URLs aus Daten.
# - Ein Klick bittet per postMessage das Skript in der Seite (static/loader.js) um das Portal-Overlay;
#   ein normaler Link landete in einem Tab ohne Anmeldung. Ohne Skript erklärt die Karte Strg-Klick.
# - Auf "wss-ping" antwortet das Skript mit Farbschema und Schrift von Open WebUI, damit die Karte
#   dazu passt. Ohne Antwort gelten Betriebssystem-Schema und Systemschrift.
# - Der Stand ist eine Momentaufnahme; die Karte zeigt die Zeit, das Portal prüft beim Klick neu.

import html
# import re
# import time
# from typing import Optional
from urllib.parse import quote

# from .core import ITEM_LABEL, KIND_LABEL


_UI_TARGET = re.compile(r"^#(connectors|mine|plugins)(/[A-Za-z0-9:._~%-]{1,200})?$")

# Kleine Symbole (24er Raster, Strich), eigene Zeichnungen
_UI_ICON = {
    "connector": "M9 2v5M15 2v5M6 7h12v4a6 6 0 0 1-12 0V7zM12 17v5",
    "skill": "M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9zM18.5 15.5l.8 1.7 1.7.8-1.7.8-.8 1.7-.8-1.7-1.7-.8 1.7-.8z",
    "knowledge": "M5 4.5A1.5 1.5 0 0 1 6.5 3H19v15H6.5A1.5 1.5 0 0 0 5 19.5zM5 19.5A1.5 1.5 0 0 0 6.5 21H19M9 7h6",
    "model": "M12 3l8 4.5v9L12 21l-8-4.5v-9zM4 7.5l8 4.5 8-4.5M12 12v9",
    "tool": "M14.5 5.5a4 4 0 0 0-5 5L4 16l4 4 5.5-5.5a4 4 0 0 0 5-5l-2.5 2.5-3-1-1-3z",
    "prompt": "M5 7l5 5-5 5M12 18h7",
    "requests": "M9 3.5h6v3H9zM8 5H5.5v16h13V5H16M9 11h6M9 15h4",
    "search": "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM20 20l-4.6-4.6",
    "lock": "M7 11V8a5 5 0 0 1 10 0v3M5.5 11h13v10h-13zM12 15v2",
}

# Stand -> (Text, Farbe)
_UI_STATE = {
    "ready": ("Nutzbar", "ok"),
    "added": ("Hinzugefügt", "ok"),
    "pending": ("Antrag läuft", "warn"),
    "requested": ("Antrag läuft", "warn"),
    "available": ("Verfügbar", "neutral"),
    "requestable": ("Nicht freigeschaltet", "neutral"),
    "blocked": ("Nicht beantragbar", "muted"),
}
_UI_REQ_STATE = {
    "pending": ("Offen", "warn"), "approving": ("In Bearbeitung", "warn"), "approved": ("Freigegeben", "ok"),
    "rejected": ("Abgelehnt", "bad"), "failed": ("Fehler", "bad"), "withdrawn": ("Zurückgezogen", "muted"),
    "revoked": ("Entzogen", "muted"), "revoking": ("Wird entzogen", "warn"),
    "accepted": ("Angenommen", "ok"),  # Tools: approved heißt angenommen, nicht installiert (ab 1.0)
}

_UI_CSS = """
:root{--fg:#1f2328;--mut:#6b7280;--bd:rgba(0,0,0,.08);--bg:#fff;--hov:rgba(0,0,0,.025);--chip:#f4f4f5;
--btn:#18181b;--btnfg:#fff;--ok:#15803d;--okbg:rgba(22,163,74,.10);--warn:#b45309;--warnbg:rgba(245,158,11,.13);
--bad:#b91c1c;--badbg:rgba(239,68,68,.10);--neu:#3f3f46;--neubg:rgba(113,113,122,.10)}
:root.dark{--fg:#ececec;--mut:#9b9ba4;--bd:rgba(255,255,255,.09);--bg:#1d1d1f;--hov:rgba(255,255,255,.03);--chip:#2a2a2d;
--btn:#f4f4f5;--btnfg:#18181b;--ok:#4ade80;--okbg:rgba(74,222,128,.12);--warn:#fbbf24;--warnbg:rgba(251,191,36,.12);
--bad:#f87171;--badbg:rgba(248,113,113,.12);--neu:#d4d4d8;--neubg:rgba(212,212,216,.09)}
@media (prefers-color-scheme:dark){:root:not(.themed){--fg:#ececec;--mut:#9b9ba4;--bd:rgba(255,255,255,.09);--bg:#1d1d1f;
--hov:rgba(255,255,255,.03);--chip:#2a2a2d;--btn:#f4f4f5;--btnfg:#18181b;--ok:#4ade80;--okbg:rgba(74,222,128,.12);
--warn:#fbbf24;--warnbg:rgba(251,191,36,.12);--bad:#f87171;--badbg:rgba(248,113,113,.12);--neu:#d4d4d8;--neubg:rgba(212,212,216,.09)}}
*{box-sizing:border-box}
html,body{margin:0;background:transparent}
body{font:14px/1.45 var(--font,-apple-system,BlinkMacSystemFont,"Inter","Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif);
color:var(--fg);-webkit-font-smoothing:antialiased;padding:1px}
.card{border:1px solid var(--bd);background:var(--bg);border-radius:16px;overflow:hidden;max-width:720px}
.hd{display:flex;align-items:center;gap:10px;padding:12px 14px 10px}
.hd .ic{background:var(--chip)}
.hd .t{font-weight:600;font-size:14px}
.hd .s{font-size:12px;color:var(--mut)}
.ic{flex:none;width:30px;height:30px;border-radius:9px;display:grid;place-items:center;background:var(--chip);color:var(--fg)}
.ic svg{width:16px;height:16px}
.grp{padding:8px 14px 2px;font-size:11px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--mut)}
.row{display:flex;align-items:center;gap:10px;padding:9px 14px;border-top:1px solid var(--bd)}
.grp+.row{border-top:0}
.row:hover{background:var(--hov)}
.main{min-width:0;flex:1}
.name{font-weight:500;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.meta{font-size:12px;color:var(--mut);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.desc{font-size:12.5px;color:var(--mut);display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.side{display:flex;align-items:center;gap:8px;flex:none}
.pill{font-size:11.5px;font-weight:500;padding:2px 8px;border-radius:999px;white-space:nowrap}
.pill.ok{color:var(--ok);background:var(--okbg)}.pill.warn{color:var(--warn);background:var(--warnbg)}
.pill.bad{color:var(--bad);background:var(--badbg)}.pill.neutral{color:var(--neu);background:var(--neubg)}
.pill.muted{color:var(--mut);background:transparent;border:1px solid var(--bd)}
a.btn{font-size:12.5px;font-weight:500;text-decoration:none;white-space:nowrap;padding:5px 12px;border-radius:999px;
background:var(--btn);color:var(--btnfg);transition:opacity .15s}
a.btn:hover{opacity:.85}
a.btn.sec{background:transparent;color:var(--fg);border:1px solid var(--bd)}
a.btn.sec:hover{background:var(--hov);opacity:1}
.ft{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:9px 14px;border-top:1px solid var(--bd);
font-size:11.5px;color:var(--mut)}
.ft a{color:var(--fg);text-decoration:none;font-weight:500}
.ft a:hover{text-decoration:underline}
.empty{padding:6px 14px 14px;font-size:13px;color:var(--mut)}
#note{margin:0;padding:8px 14px;font-size:12px;color:var(--mut);border-top:1px solid var(--bd)}
@media (max-width:460px){.row.act{flex-wrap:wrap}.row.act .side{width:100%;padding-left:40px}.desc{-webkit-line-clamp:3}}
"""

_UI_JS = """
(()=>{const root=document.documentElement;let linked=false;
const fit=()=>parent.postMessage({type:"iframe:height",height:Math.ceil(root.getBoundingClientRect().height)},"*");
const ts=document.querySelector("[data-ts]");
if(ts){try{ts.textContent=new Date(+ts.dataset.ts).toLocaleString("de-DE",{dateStyle:"short",timeStyle:"short"})}catch(e){}}
addEventListener("message",e=>{const d=e.data;if(e.source!==parent||!d||d.type!=="wss-pong")return;
linked=true;root.classList.add("themed");root.classList.toggle("dark",!!d.dark);
if(typeof d.font==="string"&&d.font.length<300)root.style.setProperty("--font",d.font);fit();});
parent.postMessage({type:"wss-ping"},"*");
document.addEventListener("click",e=>{const a=e.target.closest&&e.target.closest("a[data-hash]");
if(!a||e.button!==0||e.ctrlKey||e.metaKey||e.shiftKey)return;e.preventDefault();
if(linked)parent.postMessage({type:"wss-open",hash:a.dataset.hash},"*");
else{const n=document.getElementById("note");if(n){n.hidden=false;fit();}}});
addEventListener("load",fit);fit();if(window.ResizeObserver)new ResizeObserver(fit).observe(document.body);})();
"""


def _ui_e(value, limit: int = 200) -> str:
    """Einzeilig, gekürzt, escaped."""
    return html.escape(" ".join(str(value or "").split())[:limit], quote=True)


def _ui_icon(kind: str) -> str:
    d = _UI_ICON.get(kind, _UI_ICON["search"])
    return (f'<span class="ic"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="{d}"/></svg></span>')


def _ui_pill(state: str, table: Optional[dict] = None) -> str:
    text, tone = (table or _UI_STATE).get(state, (state, "neutral"))
    return f'<span class="pill {tone}">{html.escape(text)}</span>'


def _ui_button(label: str, target: str, base: str, secondary: bool = False) -> str:
    if not _UI_TARGET.match(target or ""):
        return ""
    cls = "btn sec" if secondary else "btn"
    return (f'<a class="{cls}" href="{html.escape(base + target, quote=True)}" data-hash="{html.escape(target, quote=True)}" '
            f'target="_blank" rel="noopener">{html.escape(label)}</a>')


def _ui_row(item: dict, base: str) -> str:
    """item: kind, name, meta, desc, state, action (Text), target, secondary, pill.
    Der Stand steht als Pille rechts, außer ein Hauptbutton sagt schon, was zu tun ist (pill=None),
    oder die Gruppe nennt ihn (pill=False)."""
    button = _ui_button(item["action"], item["target"], base, item.get("secondary", False)) \
        if item.get("action") and item.get("target") else ""
    pill = item.get("pill")
    if pill is None:
        pill = not button or item.get("secondary", False)
    side = (_ui_pill(item["state"], item.get("state_table")) if pill else "") + button
    meta = f'<div class="meta">{_ui_e(item["meta"], 120)}</div>' if item.get("meta") else ""
    desc = f'<div class="desc">{_ui_e(item["desc"], 240)}</div>' if item.get("desc") else ""
    row = "row act" if button else "row"
    return (f'<div class="{row}">{_ui_icon(item.get("kind", ""))}<div class="main"><div class="name">{_ui_e(item["name"], 90)}</div>'
            f'{meta}{desc}</div><div class="side">{side}</div></div>')


def _ui_page(icon: str, title: str, subtitle: str, body: str, base: str, footer_label: str = "",
             footer_target: str = "") -> str:
    """Ganze Seite für das iframe: Kopf, Inhalt, Fuß mit Zeitpunkt und Link ins Portal."""
    link = ""
    if footer_label and _UI_TARGET.match(footer_target or ""):
        link = (f'<a href="{html.escape(base + footer_target, quote=True)}" data-hash="{html.escape(footer_target, quote=True)}" '
                f'target="_blank" rel="noopener">{html.escape(footer_label)} →</a>')
    now = int(time.time() * 1000)
    return ('<!doctype html><html lang="de"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<style>{_UI_CSS}</style></head><body><div class="card">'
            f'<div class="hd">{_ui_icon(icon)}<div><div class="t">{html.escape(title)}</div>'
            f'<div class="s">{html.escape(subtitle)}</div></div></div>{body}'
            f'<div class="ft"><span>Self-Service · Stand <span data-ts="{now}"></span></span>{link}</div>'
            '<p id="note" hidden>Von hier öffnet sich der Link nur mit Strg- bzw. ⌘-Klick in einem neuen Tab. '
            'Oder im Self-Service im Menü links.</p>'
            f'</div><script>{_UI_JS}</script></body></html>')


def _ui_target_entry(entry_id: str) -> str:
    return "#plugins/" + re.sub(r"[^A-Za-z0-9._~-]", "", str(entry_id))[:100]


def _ui_target_connector(key: str) -> str:
    return "#connectors/" + quote(str(key), safe=":._-~")[:180]


# ---- Karten ----

def _ui_hint_card(connectors: list[dict], suggestions: list[dict], base: str) -> str:
    """Hinweis zur Nachricht: Konnektoren ohne Zugriff und passende Katalogeinträge."""
    rows = []
    for h in connectors:
        item = {"kind": "connector", "name": h["name"], "desc": h.get("description") or "", "meta": "Konnektor"}
        if h["state"] == "requestable":
            item.update(state="requestable", action="Zugriff beantragen", target=h["target"])
        elif h["state"] == "pending":
            item.update(state="pending", action="Meine Anträge", target="#mine", secondary=True)
        else:
            item.update(state="blocked", desc=h.get("blocked_reason") or item["desc"])
        rows.append(_ui_row(item, base))
    for s in suggestions:
        rows.append(_ui_row(_ui_entry_item(s), base))
    n_conn, n_sugg = len(connectors), len(suggestions)
    if n_conn and not n_sugg:
        title = "Konnektor nicht freigeschaltet" if n_conn == 1 else f"{n_conn} Konnektoren nicht freigeschaltet"
        sub = "Für diese Anfrage fehlt Ihnen der Zugriff."
        icon = "lock"
    elif n_sugg and not n_conn:
        title = "Passt zu Ihrer Anfrage"
        sub = "Aus dem Katalog"
        icon = "search"
    else:
        title = "Für diese Anfrage"
        sub = "Nicht freigeschaltet oder aus dem Katalog"
        icon = "search"
    return _ui_page(icon, title, sub, "".join(rows), base)


def _ui_entry_item(r: dict) -> dict:
    """Katalogeintrag bzw. Konnektor aus der Discovery als Zeile."""
    kind = r["item_type"]
    meta = " · ".join(x for x in (r.get("type_label") or ITEM_LABEL.get(kind, kind), r.get("category") or "") if x)
    item = {"kind": kind, "name": r["title"], "meta": meta, "desc": r.get("summary") or ""}
    state = r["state"]
    if state in ("added", "ready"):
        item.update(state=state, action="Details", target=r["target"], secondary=True)
    elif state in ("requested", "pending"):
        item.update(state=state, action="Meine Anträge", target="#mine", secondary=True)
    elif state == "blocked":
        item.update(state="blocked")
    else:
        label = "Zugriff beantragen" if kind == "connector" else "Hinzufügen"
        item.update(state="available" if kind != "connector" else "requestable", action=label, target=r["target"])
    return item


def _ui_discovery_card(query: str, results: list[dict], base: str) -> str:
    rows = "".join(_ui_row(_ui_entry_item(r), base) for r in results)
    if not rows:
        rows = '<div class="empty">Nichts Passendes im Katalog gefunden. Im Self-Service können Sie selbst suchen.</div>'
    title = f"Im Katalog: „{' '.join(query.split())[:60]}“" if query.strip() else "Im Katalog"
    sub = f"{len(results)} Treffer" if results else "Keine Treffer"
    return _ui_page("search", title, sub, rows, base, "Alle Plugins", "#plugins")


def _ui_connectors_card(items: list[dict], base: str, limit_per_group: int = 6) -> str:
    groups = [("ready", "Nutzbar"), ("pending", "Antrag läuft"), ("requestable", "Beantragbar"), ("blocked", "Nicht beantragbar")]
    body = []
    for state, label in groups:
        part = [i for i in items if i["state"] == state]
        if not part:
            continue
        body.append(f'<div class="grp">{html.escape(label)} · {len(part)}</div>')
        for i in part[:limit_per_group]:
            item = {"kind": "connector", "name": i["name"], "desc": i.get("description") or "", "state": state,
                    "meta": i.get("meta") or "", "pill": state in ("ready", "blocked")}  # sonst nennt die Gruppe den Stand
            if state == "requestable":
                item.update(action="Beantragen", target=i["target"])
            elif state == "pending":
                item.update(action="Meine Anträge", target="#mine", secondary=True)
            elif state == "blocked":
                item["desc"] = i.get("blocked_reason") or item["desc"]
            body.append(_ui_row(item, base))
        if len(part) > limit_per_group:
            body.append(f'<div class="empty">+ {len(part) - limit_per_group} weitere im Self-Service</div>')
    if not body:
        body.append('<div class="empty">Für Sie sind keine Konnektoren eingerichtet.</div>')
    ready = sum(1 for i in items if i["state"] == "ready")
    return _ui_page("connector", "Ihre Konnektoren", f"{ready} von {len(items)} nutzbar", "".join(body), base,
                    "Alle Konnektoren", "#connectors")


def _ui_requests_card(items: list[dict], base: str) -> str:
    rows = []
    for r in items:
        meta = " · ".join(x for x in (KIND_LABEL.get(r["kind"], r["kind"]), r.get("date") or "") if x)
        icon = {"connector": "connector", "knowledge": "knowledge", "tool": "tool", "skill": "skill"}.get(
            r["kind"], r.get("target_type") if r.get("target_type") in _UI_ICON else "requests")
        rows.append(_ui_row({"kind": icon, "name": r["name"], "meta": meta, "desc": r.get("note") or "",
                             "state": "accepted" if r["kind"] == "tool" and r["status"] == "approved" else r["status"],
                             "state_table": _UI_REQ_STATE}, base))
    if not rows:
        rows.append('<div class="empty">Sie haben noch keine Anträge gestellt.</div>')
    open_ = sum(1 for r in items if r["status"] in ("pending", "approving", "revoking"))
    sub = (f"Die letzten {len(items)}, davon {open_} offen" if open_ else f"Die letzten {len(items)}") if items else "Keine Anträge"
    return _ui_page("requests", "Ihre Anträge", sub, "".join(rows), base, "Alle Anträge", "#mine")


# ===========================================================================
# src/wss/chat.py
# ===========================================================================
# Self-Service im Chat (ab 2.0.0-phase1.2, erweitert in 2.1.0): Schnittstelle für den Filter
# „Konnektor-Hinweis“, das Tool „Plugin Discovery“ und die optionale Action „Konnektor freischalten“.
#
# Alle drei liegen als eigene Dateien außerhalb des Bundles (functions/, workspace_tools/) und laufen
# im selben Prozess wie diese Event-Function. _init legt auf jeder Replica ein Objekt unter
# app.state.wss_chat ab, die Plugins erreichen es über __request__.app.state. Kein HTTP, kein Token,
# keine zweite Datenhaltung: Erkennung, Rechte, Anträge und die Karten (rich_ui.py) bleiben hier.
#
# Erkannt wird
# - ein Konnektor ohne Zugriff an der Nachricht: Name, ID, Suchbegriffe der Admins, Titel und
#   Schlagworte eines sichtbaren Katalogeintrags als ganze Wörter, optional Wörter aus der
#   Beschreibung. Begriffe, die viele Konnektoren teilen, zählen nicht (ab 2.1.1);
# - ein Konnektor ohne Zugriff am Modell (meta.toolIds; Open WebUI überspringt ihn sonst ohne
#   Hinweis). Ohne Bezug zur Nachricht steht er nur im Hinweis an das Modell, nie auf der Karte;
# - ab 2.1.0 ein Katalogeintrag (Skill, Modell, Wissensdatenbank, Tool, Prompt-Vorlage), den die
#   Person sehen, aber noch nicht nutzen kann: Titel als ganze Wörter. Themen (Schlagworte,
#   Kategorien) sucht das Tool „Plugin Discovery“ auf Nachfrage des Modells.
#
# Die Identität kommt immer aus __user__ von Open WebUI, nie vom Modell. Nie genannt werden
# deaktivierte und verborgene Konnektoren, Einträge außerhalb der Sichtbarkeit oder zur Prüfung
# markierte. Heraus gehen nur Name, Beschreibung, Hinweise für Nutzende und der eigene Stand, keine
# Zugangsdaten, URLs oder Gruppen. Texte aus Katalogeinträgen pflegen Anbietergruppen; sie gehen in
# Karten und Tool-Ergebnisse, aber nicht als Anweisung in den Systemprompt (Name und Beschreibung im
# Hinweis stammen von den Admins).

# import re
# import time
import unicodedata
from collections import Counter
# from typing import Optional

# from fastapi import HTTPException

# from open_webui.models.users import Users

# from .core import AUTH_LABEL, ITEM_LABEL, PERSONAL_AUTH, VERIFIED_ROLES, VERSION, _STATE, log
# from .db import T, _list
# from .settings import _kind_enabled, _settings
# from .access import _member_ids, _user_audiences
# from .security import _rate_limit
# from .connectors import (
#     _conn_access, _conn_config, _conn_key, _conn_metas, _conn_name, _connections, _pending_connectors,
#     _persistent_connections,
# )
# from .catalog import _cat_list, _states, _visible
# from .submit import _submit_connector
# from .rich_ui import (
#     _ui_connectors_card, _ui_discovery_card, _ui_hint_card, _ui_target_connector, _ui_target_entry, _ui_requests_card,
# )


# 1: Hinweis, Formular, Antrag; 2 (ab 2.1.0): Discovery, Konnektoren, Anträge, Karten; 3 (ab 2.1.1): Grund "model" heißt
# nur noch „am Modell hinterlegt, ohne Bezug zur Nachricht“. Filter, Tool und Action verlangen dieselbe Nummer (MIN_API).
CHAT_API = 3
CHAT_STATE_ATTR = "wss_chat"  # app.state.wss_chat
CHAT_INDEX_TTL = 60  # Sekunden; Verbindungen, Katalogangaben und Katalog je Replica
CHAT_MIN_PHRASE = 3  # kürzere Namen und IDs erkennt der Hinweis nicht als Wort
CHAT_MIN_WORD = 5  # Wörter aus Beschreibungen
CHAT_STEM = 6  # Wörter ab dieser Länge vergleicht der Hinweis über ihren Anfang (Kundendaten ~ Kundendatenbank)
CHAT_COMMON = 2  # Suchbegriffe und Beschreibungswörter an mehr Konnektoren unterscheiden nichts und zählen nicht
CHAT_MIN_SCORE = 25  # Discovery: Mindestpunkte für einen Treffer
CHAT_SCORE_SHARE = 0.5  # Discovery: Treffer unter diesem Anteil des besten fallen weg
# Discovery: Punkte je Fundstelle (ganze Wörter bzw. Wortanfänge)
CHAT_WEIGHT = {"alias": 100, "title": 80, "tag": 60, "category": 40, "title_word": 30, "tag_word": 20, "summary_word": 15}
_CHAT_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_CHAT_NONWORD = re.compile(r"[^0-9a-z]+")
_CHAT_SPLIT = re.compile(r"[,;\n]+")
# Häufige Wörter, die allein nichts über einen Konnektor sagen (gefaltet: ä -> ae usw.)
_CHAT_STOP = frozenset("""
aber alle allen alles also andere anderen auch auf aus bei beim bitte brauche brauchen dafuer damit dann
darauf darueber dass dein deine deinen dem den der des dich die dies diese diesem diesen dieser dieses dir
doch dort durch einem einen einer eines etwas euch fuer geben gerade gestern gibt habe haben hast hat heute
hier ihnen ihr ihre ihren ihrer immer infos informationen jetzt kann kannst keine keinen koennen koenntest
konnektor konnektoren mach mache machen mehr mein meine meinen meiner meines mich mir mit morgen muss nach
neue neuen nicht noch nutzen oder ohne schon sehr sein seine sich sind soll sollte suche suchen ueber und
uns unser unsere unseren unter viel vom von vor wann warum was weil welche welcher welches wenn wer werden
wie wieder wird wir wo wurde zeig zeige zeigen zum zur zwischen
abrufen daten datei dateien finden erstelle erstellen lesen liest schreibe schreiben verwenden zugriff
server tool tools dienst system anwendung anwendungen plugin plugins
about after also and any are can could does for from have how into just make more need please show that
the their them there these this those use what when where which will with would your
""".split())


# ---- Normalisieren ----

def _chat_norm(text: str) -> str:
    """Kleinbuchstaben, Umlaute gefaltet, Akzente entfernt, nur a-z und 0-9, mit Leerzeichen
    am Rand, damit " wort " ganze Wörter findet."""
    t = (text or "").lower().translate(_CHAT_FOLD)
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()
    return " " + _CHAT_NONWORD.sub(" ", t).strip() + " "


def _chat_split(value) -> list[str]:
    """Suchbegriffe der Admins: Liste oder Text mit Komma, Semikolon oder Zeilenumbruch."""
    if isinstance(value, (list, tuple)):
        return [str(x) for x in value]
    return [x for x in _CHAT_SPLIT.split(value or "") if x.strip()]


def _chat_phrases(values) -> set[str]:
    out = set()
    for raw in values:
        p = _chat_norm(raw).strip()
        if len(p) < CHAT_MIN_PHRASE or p.isdigit() or (" " not in p and p in _CHAT_STOP):
            continue
        out.add(p)
    return out


def _chat_stems(text: str) -> set[str]:
    """Wortstämme für den Vergleich mit Beschreibungen: Wörter ab CHAT_MIN_WORD Zeichen, ohne
    Füllwörter, gekürzt auf CHAT_STEM Zeichen."""
    return {w[:CHAT_STEM] for w in _chat_norm(text).split() if len(w) >= CHAT_MIN_WORD and w not in _CHAT_STOP}


def _chat_has(text: str, phrases) -> Optional[str]:
    """Längste Phrase, die als ganze Wörter im (normalisierten) Text steht."""
    for p in sorted(phrases, key=len, reverse=True):
        if f" {p} " in text:
            return p
    return None


# ---- Index je Replica ----

async def _chat_load() -> dict:
    """Verbindungen und Katalog mit allem, was die Erkennung braucht. Keine Geheimnisse: von der
    Verbindung bleibt nur config.access_grants für has_connection_access."""
    c = _STATE["chat_index"]
    if c and time.monotonic() - c["at"] < CHAT_INDEX_TTL:
        return c
    metas = await _conn_metas()
    try:  # Katalog (ab 2.0)
        catalog = await _cat_list()
    except Exception as e:
        log.warning("self-service: Katalog für den Chat nicht lesbar: %s", e)
        catalog = []
    by_conn = {e["object_id"]: e for e in catalog if e["item_type"] == "connector"}
    items = []
    for idx, raw in enumerate(await _connections()):
        key, tool_id = _conn_key(raw, idx)
        config = _conn_config(raw)
        info = raw.get("info") or {}
        meta = metas.get(key, {})
        entry = by_conn.get(key)
        name = _conn_name(raw, idx)
        items.append({
            "key": key,
            "tool_id": tool_id,
            "name": name,
            "description": (info.get("description") or "")[:300],
            "conn": {"config": {"access_grants": config.get("access_grants") or []}},
            "enabled": bool(config.get("enable")),
            "hidden": bool(meta.get("hidden")),
            "chat": meta.get("chat_hint", True) is not False,
            "requestable": meta.get("requestable", True) is not False,
            "notes": (meta.get("notes") or "")[:300],
            "auth_type": raw.get("auth_type") or "bearer",
            "own": _chat_phrases([name, info.get("id") or ""]),
            "keywords": _chat_phrases(_chat_split(meta.get("keywords"))),
            "stems": _chat_stems(info.get("description") or ""),
            "entry": entry,
            "cat_title": _chat_phrases([entry["title"]]) if entry else set(),
            "cat_tags": _chat_phrases(entry["tags"]) if entry else set(),
            "cat_stems": _chat_stems(entry.get("summary") or "") if entry else set(),
        })
    _chat_distinct(items)
    aliases = {i["key"]: i["phrases"] for i in items}
    entries = []
    for e in catalog:
        if e["status"] != "published" or e.get("review_reason"):
            continue
        entries.append({
            "e": e,
            "title": _chat_phrases([e["title"]]),
            "tags": _chat_phrases(e["tags"]),
            "category": _chat_phrases([e["category"]]) if e.get("category") else set(),
            "aliases": aliases.get(e["object_id"], set()) if e["item_type"] == "connector" else set(),
            "title_stems": _chat_stems(e["title"]),
            "tag_stems": _chat_stems(" ".join(e["tags"])),
            "summary_stems": _chat_stems(e.get("summary") or ""),
        })
    c = {"at": time.monotonic(), "items": items, "entries": entries}
    _STATE["chat_index"] = c
    return c


def _chat_distinct(items: list[dict]) -> None:
    """Nur unterscheidende Begriffe behalten. „Projekte“ oder „Dokumente“ in fast jeder Beschreibung und
    ein Schlagwort wie „Intranet“ an allen Konnektoren träfen sonst jede Nachricht. Eigener Name, ID und
    Katalogtitel gelten immer, Schlagworte nur an einem einzigen Konnektor (Themen sucht die Discovery)."""
    def rare(fields: tuple, most: int) -> set:
        n = Counter(w for i in items if i["enabled"] for w in set().union(*(i[f] for f in fields)))
        return {w for w, k in n.items() if k <= most}
    keywords, tags = rare(("keywords",), CHAT_COMMON), rare(("cat_tags",), 1)
    stems = rare(("stems", "cat_stems"), CHAT_COMMON)
    for i in items:
        i["phrases"] = i["own"] | (i["keywords"] & keywords)
        i["cat_phrases"] = i["cat_title"] | (i["cat_tags"] & tags)
        i["stems"], i["cat_stems"] = i["stems"] & stems, i["cat_stems"] & stems


async def _chat_index() -> list[dict]:
    return (await _chat_load())["items"]


def _chat_reset() -> None:
    """Index verwerfen, z. B. nach geänderten Katalogangaben oder Verbindungen."""
    _STATE["chat_index"] = None


# ---- Erkennung ----

def _chat_match(item: dict, text: str, stems: set, catalog_ok: bool, use_description: bool,
                min_hits: int) -> Optional[tuple[str, str]]:
    """(Grund, Fundstelle) oder None. Längere Begriffe zuerst, damit „Git-Server“ vor „git“ greift."""
    found = _chat_has(text, item["phrases"] | (item["cat_phrases"] if catalog_ok else set()))
    if found:
        return ("name" if found in item["phrases"] else "catalog"), found
    if use_description:
        hits = stems & (item["stems"] | (item["cat_stems"] if catalog_ok else set()))
        if len(hits) >= max(1, min_hits):
            return "description", ", ".join(sorted(hits))
    return None


def _chat_model_tool_ids(model) -> tuple[set, str]:
    if not isinstance(model, dict):
        return set(), ""
    meta = (model.get("info") or {}).get("meta") or {}
    tool_ids = meta.get("toolIds") if isinstance(meta, dict) else None
    return set(tool_ids or []), str(model.get("name") or model.get("id") or "")


async def _chat_user(user_id: str):
    user = await Users.get_user_by_id(user_id) if user_id else None
    return user if user is not None and getattr(user, "role", None) in VERIFIED_ROLES else None


async def _chat_settings(kind: str = "connector") -> tuple[Optional[dict], Optional[str]]:
    v, active = await _settings()
    if not active or not v.get("portal_enabled", True):
        return None, "Der Self-Service ist nicht aktiv."
    if kind and not _kind_enabled(kind, v):
        return None, "Konnektor-Anträge sind deaktiviert." if kind == "connector" else "Der Katalog ist deaktiviert."
    return v, None


def _chat_portal() -> str:
    return _STATE["prefix"] or "/self-service"


def _chat_blocked(item: dict) -> Optional[str]:
    if not item["requestable"]:
        return "Für diesen Konnektor nimmt das Admin-Team keine Anträge an."
    if not _persistent_connections():
        return "Konnektoren werden nicht in der Datenbank gespeichert."
    return None


async def _chat_suggestions(user, member: set, norm: str, limit: int) -> list[dict]:
    """Katalogeinträge (ohne Konnektoren) zur Nachricht: Titel als ganze Wörter, sichtbar, noch nicht
    nutzbar. Schlagworte und Kategorien („Einkauf“) sind Themen, nicht Namen; sie bleiben dem Tool
    „Plugin Discovery“ überlassen, sonst zeigten Filter und Tool dieselben Einträge zweimal."""
    load = await _chat_load()
    found = []
    for x in load["entries"]:
        e = x["e"]
        if e["item_type"] == "connector" or not _visible(e, member):
            continue
        if _chat_has(norm, x["title"]):
            found.append(e)
    if not found:
        return []
    entries = sorted(found, key=lambda e: e["title"].lower())[: limit * 2]
    states = await _states(user, entries, member)
    out = []
    for e in entries:
        if states[e["id"]] == "added":
            continue
        out.append(_chat_entry_public(e, states[e["id"]]))
    return out[:limit]


def _chat_entry_public(e: dict, state: str) -> dict:
    return {"catalog_id": e["id"], "item_type": e["item_type"], "type_label": ITEM_LABEL.get(e["item_type"], e["item_type"]),
            "title": e["title"], "summary": e.get("summary") or "", "category": e.get("category") or "",
            "state": state, "target": _ui_target_entry(e["id"])}


async def _chat_hints(user_id: str, text: str = "", model: Optional[dict] = None, *, use_description: bool = True,
                      min_description_hits: int = 2, check_model: bool = True, limit: int = 3,
                      include_catalog: bool = False, max_suggestions: int = 3, render: bool = False) -> dict:
    """Konnektoren zur Nachricht bzw. zum Modell, auf die die Person keinen Zugriff hat; ab 2.1.0
    optional passende Katalogeinträge (include_catalog) und die fertige Karte (render)."""
    v, off = await _chat_settings("")
    catalog_on = bool(v) and include_catalog and _kind_enabled("access", v)
    if v is not None and not catalog_on:  # Vorschläge brauchen nur den Katalog, alles andere die Konnektor-Anträge
        v, off = await _chat_settings()
    if v is None:
        return {"enabled": False, "reason": off, "hints": [], "suggestions": []}
    portal = f"{_chat_portal()}#connectors"
    norm, stems = _chat_norm(text), _chat_stems(text)
    model_tools, model_name = _chat_model_tool_ids(model) if check_model else (set(), "")
    index = [i for i in await _chat_index() if i["enabled"] and i["chat"]] if _kind_enabled("connector", v) else []
    # Erster Durchlauf ohne Person: Die meisten Nachrichten treffen nichts und kosten keine Abfrage.
    rough = [i for i in index if i["tool_id"] in model_tools
             or _chat_match(i, norm, stems, True, use_description, min_description_hits)]
    rough_cat = catalog_on and any(_chat_has(norm, x["title"]) for x in (await _chat_load())["entries"]
                                   if x["e"]["item_type"] != "connector")
    if not rough and not rough_cat:
        return {"enabled": True, "portal": portal, "hints": [], "suggestions": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "hints": [], "suggestions": []}
    member = await _member_ids(user)
    pending = await _pending_connectors(user) if rough else set()
    hints = []
    for i in rough:
        if await _conn_access(user, i["conn"], member) or i["hidden"]:
            continue  # nutzbar, oder verborgen: Verborgene sieht nur, wer Zugriff hat
        catalog_ok = bool(i["entry"]) and _visible(i["entry"], member)
        # Bezug zur Nachricht geht vor: "model" heißt nur am Modell hinterlegt, ohne Bezug
        on_model = i["tool_id"] in model_tools
        found = _chat_match(i, norm, stems, catalog_ok, use_description, min_description_hits)
        if found is None and not on_model:  # traf nur über einen Katalogeintrag, den die Person nicht sieht
            continue
        reason, matched = found or ("model", model_name)
        blocked = _chat_blocked(i)
        hints.append({
            "key": i["key"],
            "name": i["name"],  # von den Admins (Verbindung), geht in den Systemprompt
            "description": i["description"],
            "display_name": i["entry"]["title"] if catalog_ok else i["name"],  # für die Karte
            "display_description": (i["entry"].get("summary") or i["description"]) if catalog_ok else i["description"],
            "notes": i["notes"],
            "reason": reason,
            "matched": matched,
            "model": model_name if on_model else "",
            "state": "pending" if i["key"] in pending else ("blocked" if blocked else "requestable"),
            "blocked_reason": blocked,
            "auth_label": AUTH_LABEL.get(i["auth_type"], i["auth_type"]),
            "personal_login": i["auth_type"] in PERSONAL_AUTH,
            "target": _ui_target_connector(i["key"]),
        })
    if any(h["reason"] in ("name", "catalog") for h in hints):  # beim Namen genannt: Wortähnlichkeit zählt nicht
        hints = [h for h in hints if h["reason"] != "description" or h["model"]]
        for h in hints:
            if h["reason"] == "description":
                h["reason"], h["matched"] = "model", h["model"]
    order = {"name": 0, "catalog": 1, "description": 2, "model": 3}
    hints.sort(key=lambda h: order[h["reason"]])
    hints = hints[:max(1, limit)]
    suggestions = await _chat_suggestions(user, member, norm, max(1, max_suggestions)) if rough_cat else []
    out = {"enabled": True, "portal": portal, "hints": hints, "suggestions": suggestions}
    if render and (suggestions or any(h["reason"] != "model" for h in hints)):
        out["html"] = _chat_hint_html(hints, suggestions)
    return out


def _chat_hint_html(hints: list[dict], suggestions: list[dict], only: Optional[list] = None) -> str:
    """Karte zum Hinweis, nur Konnektoren mit Bezug zur Nachricht; only = Teilmenge davon."""
    shown = [h for h in (hints if only is None else only) if h["reason"] != "model"]
    rows = [{**h, "name": h["display_name"], "description": h["display_description"]} for h in shown]
    return _ui_hint_card(rows, suggestions, _chat_portal())


async def _chat_form(user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
    """Auswahl für den Button: erkannte Konnektoren, sonst alle beantragbaren ohne Zugriff."""
    found = await _chat_hints(user_id, text, model, **{**opts, "limit": 10})
    if not found["enabled"]:
        return {**found, "options": [], "groups": [], "pending": [], "blocked": [], "detected": False}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "hints": [], "options": [],
                "groups": [], "pending": [], "blocked": [], "detected": False}
    hints = [h for h in found["hints"] if h["reason"] != "model"] or found["hints"]
    options = [{"key": h["key"], "name": h["name"], "description": h["description"]}
               for h in hints if h["state"] == "requestable"]
    detected = bool(options)
    if not options and _persistent_connections():
        member = await _member_ids(user)
        pending = await _pending_connectors(user)
        for i in await _chat_index():
            if (i["enabled"] and not i["hidden"] and i["requestable"] and i["key"] not in pending
                    and not await _conn_access(user, i["conn"], member)):
                options.append({"key": i["key"], "name": i["name"], "description": i["description"]})
        options.sort(key=lambda o: o["name"].lower())
    groups = [{"id": a["id"], "name": a["name"]} for a in await _user_audiences(user) if a["type"] == "group"]
    return {"enabled": True, "portal": found["portal"], "detected": detected, "options": options, "groups": groups,
            "pending": [h["name"] for h in hints if h["state"] == "pending"],
            "blocked": [{"name": h["name"], "reason": h["blocked_reason"]} for h in hints if h["state"] == "blocked"]}


async def _chat_request(user_id: str, key: str, *, scope: str = "me", justification: str = "", request=None) -> dict:
    """Antrag aus dem Chat, gleiche Regeln wie im Reiter Konnektoren (Art connector, source chat)."""
    v, off = await _chat_settings()
    if v is None:
        return {"ok": False, "error": off}
    user = await _chat_user(user_id)
    if user is None:
        return {"ok": False, "error": "Person unbekannt oder gesperrt."}
    if scope == "me":
        audience = []
    elif (scope or "").startswith("group:") and scope[6:]:
        audience = [{"type": "group", "id": scope[6:]}]
    else:
        return {"ok": False, "error": "Ungültige Auswahl."}
    if not (justification or "").strip():
        return {"ok": False, "error": "Begründung fehlt."}
    try:
        if request is not None:
            await _rate_limit(request, user, "write", v)
        rec = await _submit_connector(user, key, audience, description="", justification=justification,
                                      source="chat", v=v)
    except HTTPException as e:
        return {"ok": False, "status": e.status_code, "error": str(e.detail)}
    return {"ok": True, "id": rec["id"], "name": rec["name"], "personal": not audience,
            "portal": f"{_chat_portal()}#mine"}


# ---- Discovery (ab 2.1.0): nur lesend, Aktionen laufen im Portal ----

def _chat_score(x: dict, norm: str, stems: set) -> tuple[int, str]:
    """Punkte für einen Katalogeintrag (bzw. Konnektor) zur Suche des Modells, mit Fundstelle."""
    score, why = 0, []
    for key, phrases in (("alias", x["aliases"]), ("title", x["title"]), ("tag", x["tags"]), ("category", x["category"])):
        for p in phrases:
            if f" {p} " in norm:
                score += CHAT_WEIGHT[key]
                why.append(p)
    for key, have in (("title_word", x["title_stems"]), ("tag_word", x["tag_stems"]), ("summary_word", x["summary_stems"])):
        hits = len(have & stems)
        score += CHAT_WEIGHT[key] * min(hits, 2)
    return score, ", ".join(why)


async def _chat_discover(user_id: str, query: str = "", item_type: str = "", limit: int = 5,
                         render: bool = True) -> dict:
    """Katalog (und Konnektoren ohne Eintrag) für eine Suche des Modells, nur sichtbare Einträge,
    mit eigenem Stand. Leere Suche: die ersten Einträge nach Titel."""
    v, off = await _chat_settings("access")
    if v is None:
        return {"enabled": False, "reason": off, "results": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "results": []}
    query = " ".join(str(query or "").split())[:200]
    item_type = item_type if item_type in ITEM_LABEL else ""
    limit = min(max(1, int(limit or 5)), 10)
    member = await _member_ids(user)
    load = await _chat_load()
    norm, stems = _chat_norm(query), _chat_stems(query)
    scored = []
    for x in load["entries"]:
        e = x["e"]
        if (item_type and e["item_type"] != item_type) or not _visible(e, member):
            continue
        score, why = _chat_score(x, norm, stems) if query else (1, "")
        if score >= (CHAT_MIN_SCORE if query else 1):
            scored.append((score, e, why))
    # Konnektoren ohne Katalogeintrag (Reiter „Konnektoren“), gleiche Sichtbarkeitsregeln wie dort
    # (ein Konnektor, dessen Katalogeintrag die Person nicht sieht, erscheint wie im Reiter „Konnektoren“)
    listed = {x["e"]["object_id"] for x in load["entries"] if x["e"]["item_type"] == "connector" and _visible(x["e"], member)}
    conns = []
    if item_type in ("", "connector") and _kind_enabled("connector", v):
        for i in load["items"]:
            if i["key"] in listed or not i["enabled"]:
                continue
            x = {"aliases": i["phrases"], "title": set(), "tags": set(), "category": set(),
                 "title_stems": set(), "tag_stems": set(), "summary_stems": i["stems"]}
            score, why = _chat_score(x, norm, stems) if query else (1, "")
            if score >= (CHAT_MIN_SCORE if query else 1):
                access = await _conn_access(user, i["conn"], member)
                if access or not i["hidden"]:  # verborgene zählen auch nicht als bester Treffer
                    conns.append((score, i, why, access))
    if query:  # nur, was dem besten Treffer nahekommt: „Jira Tickets“ soll nicht jeden Konnektor mit „Tickets“ zeigen
        floor = CHAT_SCORE_SHARE * max([s[0] for s in scored + conns], default=0)
        scored, conns = [s for s in scored if s[0] >= floor], [s for s in conns if s[0] >= floor]
    scored.sort(key=lambda s: (-s[0], s[1]["title"].lower()))
    conns.sort(key=lambda s: (-s[0], s[1]["name"].lower()))
    entries = [s[1] for s in scored[:limit]]
    states = await _states(user, entries, member) if entries else {}
    by_key, results = {i["key"]: i for i in load["items"]}, []
    for s, e, why in scored[:limit]:
        r = {**_chat_entry_public(e, states[e["id"]]), "score": s, "matched": why}
        i = by_key.get(e["object_id"]) if e["item_type"] == "connector" else None
        if i is not None and r["state"] == "available" and _chat_blocked(i):  # Stand wie im Reiter Konnektoren
            r["state"] = "blocked"
        results.append(r)
    if conns and len(results) < limit:
        pending = await _pending_connectors(user)
        for s, i, why, access in conns[:limit - len(results)]:
            state = ("ready" if access else "pending" if i["key"] in pending
                     else "blocked" if _chat_blocked(i) else "requestable")
            results.append({"catalog_id": None, "item_type": "connector", "type_label": ITEM_LABEL["connector"],
                            "title": i["name"], "summary": i["description"], "category": "", "state": state,
                            "target": _ui_target_connector(i["key"]), "score": s, "matched": why})
        results.sort(key=lambda r: -r["score"])
    out = {"enabled": True, "query": query, "results": results, "portal": f"{_chat_portal()}#plugins"}
    if render:
        out["html"] = _ui_discovery_card(query, results, _chat_portal())
    return out


async def _chat_connectors(user_id: str, render: bool = True) -> dict:
    """Eigene Konnektorübersicht: nutzbar, Antrag läuft, beantragbar, nicht beantragbar."""
    v, off = await _chat_settings()
    if v is None:
        return {"enabled": False, "reason": off, "items": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "items": []}
    member = await _member_ids(user)
    pending = await _pending_connectors(user)
    items = []
    for i in await _chat_index():
        if not i["enabled"]:
            continue
        access = await _conn_access(user, i["conn"], member)
        if i["hidden"] and not access:
            continue
        state = ("ready" if access else "pending" if i["key"] in pending
                 else "blocked" if _chat_blocked(i) else "requestable")
        personal = i["auth_type"] in PERSONAL_AUTH
        items.append({"key": i["key"], "name": i["name"], "description": i["description"], "state": state,
                      "blocked_reason": _chat_blocked(i) if state == "blocked" else None,
                      "meta": "Persönliche Anmeldung beim ersten Aufruf" if personal else "",
                      "personal_login": personal, "target": _ui_target_connector(i["key"])})
    rank = {"ready": 0, "pending": 1, "requestable": 2, "blocked": 3}
    items.sort(key=lambda i: (rank[i["state"]], i["name"].lower()))
    out = {"enabled": True, "items": items, "portal": f"{_chat_portal()}#connectors"}
    if render:
        out["html"] = _ui_connectors_card(items, _chat_portal())
    return out


async def _chat_requests(user_id: str, limit: int = 8, render: bool = True) -> dict:
    """Eigene Anträge, neueste zuerst, ohne Inhalte (Code, Dateien) und ohne fremde Namen."""
    v, off = await _chat_settings("")
    if v is None:
        return {"enabled": False, "reason": off, "items": []}
    user = await _chat_user(user_id)
    if user is None:
        return {"enabled": False, "reason": "Person unbekannt oder gesperrt.", "items": []}
    limit = min(max(1, int(limit or 8)), 20)
    items = []
    for r in await _list(T.c.user_id == user.id, limit=limit):
        when = r.get("decided_at") or r.get("created_at")
        items.append({"id": r["id"], "kind": r.get("kind") or "knowledge", "target_type": r.get("target_type") or "",
                      "name": r["name"], "status": r["status"],
                      "date": time.strftime("%d.%m.%Y", time.localtime(when)) if when else "",
                      "note": (r.get("decision_comment") or "")[:200]})
    out = {"enabled": True, "items": items, "portal": f"{_chat_portal()}#mine"}
    if render:
        out["html"] = _ui_requests_card(items, _chat_portal())
    return out


class _ChatBridge:
    """Liegt unter app.state.wss_chat. Plugins prüfen api, alles Weitere hier."""
    api = CHAT_API
    version = VERSION

    async def connector_hints(self, user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
        return await _chat_hints(user_id, text, model, **opts)

    async def connector_form(self, user_id: str, text: str = "", model: Optional[dict] = None, **opts) -> dict:
        return await _chat_form(user_id, text, model, **opts)

    async def request_connector(self, user_id: str, key: str, *, scope: str = "me", justification: str = "",
                                request=None) -> dict:
        return await _chat_request(user_id, key, scope=scope, justification=justification, request=request)

    def hint_card(self, hints: list[dict], suggestions: list[dict], only: Optional[list] = None) -> str:
        return _chat_hint_html(hints, suggestions, only)

    async def discover(self, user_id: str, query: str = "", item_type: str = "", limit: int = 5,
                       render: bool = True) -> dict:
        return await _chat_discover(user_id, query, item_type, limit, render)

    async def my_connectors(self, user_id: str, render: bool = True) -> dict:
        return await _chat_connectors(user_id, render)

    async def my_requests(self, user_id: str, limit: int = 8, render: bool = True) -> dict:
        return await _chat_requests(user_id, limit, render)


def _chat_register(app) -> None:
    """Auf jeder Replica beim Start und nach Code-Updates; ersetzt ein älteres Objekt."""
    try:
        setattr(app.state, CHAT_STATE_ATTR, _ChatBridge())
        _STATE["chat"] = True
    except Exception as e:
        _STATE["chat"] = False
        log.warning("self-service: Chat-Schnittstelle nicht registriert: %s", e)


# ===========================================================================
# src/wss/fingerprint.py
# ===========================================================================
# Fingerabdruck freigegebener Objekte für die Drift-Erkennung (S03).

# import hashlib
# import json

# from pydantic import BaseModel


DRIFT_IGNORE_META = {"profile_image_url", "description", "tags"}


def _dump(x) -> dict:
    if isinstance(x, BaseModel):
        return x.model_dump()
    return dict(x) if isinstance(x, dict) else {}


def _item_hash(target_type: str, item) -> str:
    if target_type == "model":
        data = {
            "base_model_id": getattr(item, "base_model_id", None),
            "params": _dump(getattr(item, "params", None)),
            "meta": {k: val for k, val in _dump(getattr(item, "meta", None)).items() if k not in DRIFT_IGNORE_META},
        }
    else:  # skill
        data = {"content": getattr(item, "content", None), "files": (getattr(item, "data", None) or {}).get("files")}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


# ===========================================================================
# src/wss/kinds/knowledge.py
# ===========================================================================
# Wissensdatenbank anlegen, Owner ist die antragstellende Person.

from fastapi import Request

from open_webui.events import EVENTS, publish_event
# from open_webui.models.groups import Groups
from open_webui.models.knowledge import KnowledgeForm, Knowledges

# from ..core import SOURCE, log
# from ..db import _set_values
# from ..access import _grants


async def _do_knowledge(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.routers.knowledge import embed_knowledge_base_metadata

    kb = await Knowledges.get_knowledge_by_id(rec["knowledge_id"]) if rec.get("knowledge_id") else None
    if kb is None:
        kb = await Knowledges.insert_new_knowledge(
            rec["user_id"],  # Antragsteller:in wird Eigentümer:in
            KnowledgeForm(name=rec["name"], description=rec["description"], access_grants=_grants(audience)),
        )
        if kb is None:
            raise RuntimeError("insert_new_knowledge lieferte None")
        # Idempotenz (S09): ID sofort sichern, eine erneute Freigabe legt dann nichts doppelt an.
        await _set_values(rec["id"], {"knowledge_id": kb.id})
        try:  # Seiteneffekte wie im nativen Endpunkt, best effort
            await embed_knowledge_base_metadata(request, kb.id, kb.name, kb.description)
        except Exception as e:
            log.warning("self-service: KB-Metadaten-Embedding fehlgeschlagen: %s", e)
        try:
            await publish_event(request, EVENTS.KNOWLEDGE_CREATED, actor=approver, subject_id=kb.id, source=SOURCE,
                                data={"name": kb.name, "owner_id": rec["user_id"], "request_id": rec["id"]})
        except Exception as e:
            log.warning("self-service: knowledge.created nicht publiziert: %s", e)
    if v["maintainer_group_id"]:
        try:  # Pflege in der nativen UI braucht workspace.knowledge
            await Groups.add_users_to_group(v["maintainer_group_id"], [rec["user_id"]])
        except Exception as e:
            log.warning("self-service: Aufnahme in Pflege-Gruppe fehlgeschlagen: %s", e)
    return {
        "values": {"knowledge_id": kb.id},
        "message": f"Ihre Wissensdatenbank „{kb.name}“ wurde freigegeben und angelegt: /workspace/knowledge/{kb.id}",
    }


# ===========================================================================
# src/wss/kinds/share.py
# ===========================================================================
# Eigene Modelle und Skills mit Gruppen oder Teams teilen.
#
# share_mode copy (Standard ab 0.8): versionierte, geprüfte Kopie mit der ID <Original-ID>-freigabe,
# das Original bleibt privat. share_mode grant: das Original selbst freigeben (Verhalten bis 0.7).

import difflib
# import hashlib
# import json
# from typing import Optional

# from fastapi import Request

# from open_webui.events import EVENTS, publish_event

# from ..core import RELEASE_SUFFIX, SOURCE, TARGET_LABEL, log, _now
# from ..db import T, _list, _set_values
# from ..settings import _settings
# from ..access import _grant_each, _grant_tuples, _grants
# from ..items import _get_item
# from ..notify import _describe
# from ..fingerprint import _dump, _item_hash


def _snapshot(item) -> dict:
    """Stand des Originals beim Einreichen. Veröffentlicht wird genau dieser Stand."""
    meta = {k: val for k, val in _dump(getattr(item, "meta", None)).items() if k != "self_service"}
    return {"name": item.name, "base_model_id": getattr(item, "base_model_id", None),
            "params": _dump(getattr(item, "params", None)), "meta": meta}


def _snapshot_sha(snap: dict) -> str:
    return hashlib.sha256(json.dumps(snap, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()


def _release_id(model_id: str) -> str:
    return f"{model_id}{RELEASE_SUFFIX}"


def _release_meta(model) -> dict:
    return (_dump(getattr(model, "meta", None)) or {}).get("self_service") or {}


async def _release_of(model_id: str):
    """Veröffentlichte Kopie zu einem Original, None wenn es keine gibt.

    LookupError, wenn die ID fremd belegt ist oder die Kopie nicht dem Veröffentlichungskonto gehört
    (S29). Zulässige Owner: publisher_user_id oder wer eine Freigabe dieser Kopie entschieden hat
    (Rückfall ohne Service-Konto). Wer das Modell <ID>-freigabe vorab selbst anlegt, behielte sonst
    Schreibrechte an der geprüften Fassung.
    """
    from open_webui.models.models import Models

    pub = await Models.get_model_by_id(_release_id(model_id))
    if pub is None:
        return None
    if _release_meta(pub).get("source_model_id") != model_id:
        raise LookupError(f"Die ID {_release_id(model_id)} ist von einem anderen Modell belegt.")
    owner = getattr(pub, "user_id", None)
    v, _ = await _settings()
    if owner and owner == v.get("publisher_user_id"):
        return pub
    deciders = {r.get("decided_by") for r in await _list(
        T.c.kind == "share", T.c.target_id == model_id, T.c.status.in_(("approving", "approved", "failed", "revoked")),
        limit=1000) if (r.get("payload") or {}).get("published_id") == pub.id}
    if owner not in deciders - {None}:
        raise LookupError(f"Die Kopie {pub.id} gehört nicht dem Veröffentlichungskonto. Bitte das Admin-Team prüfen lassen.")
    return pub


def _changes(before: Optional[dict], after: dict) -> list[dict]:
    """Unterschiede zwischen veröffentlichtem Stand und neuem Stand, je Feld, für die Prüfung."""
    def flat(snap: Optional[dict]) -> dict:
        if not snap:
            return {}
        out = {"Name": snap.get("name"), "Basismodell": snap.get("base_model_id")}
        for k, val in (snap.get("params") or {}).items():
            out["Systemprompt" if k == "system" else f"Parameter {k}"] = val
        for k, val in (snap.get("meta") or {}).items():
            if k not in ("profile_image_url", "self_service"):
                out[f"meta.{k}"] = val
        return out

    def show(val) -> str:
        return val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, sort_keys=True, indent=1, default=str)

    def entry(k: str) -> dict:
        old, new = None if k not in b else show(b[k]), None if k not in a else show(a[k])
        out = {"field": k, "before": old, "after": new}
        # Lange oder mehrzeilige Werte vollständig als Zeilen-Diff (S17): nichts wird abgeschnitten,
        # auch Änderungen weit hinten im Systemprompt sind sichtbar.
        if old is not None and new is not None and (len(old) > 300 or len(new) > 300 or "\n" in old or "\n" in new):
            out["diff"] = "\n".join(difflib.unified_diff(old.splitlines(), new.splitlines(), "bisher", "neu",
                                                         n=2, lineterm=""))
        return out

    b, a = flat(before), flat(after)
    return [entry(k) for k in sorted(set(b) | set(a)) if b.get(k) != a.get(k)]


async def _publish_copy(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.models import ModelForm, Models

    p = rec.get("payload") or {}
    snap = p["snapshot"]
    pid = p["published_id"]
    existing = await _release_of(rec["target_id"])
    version = int(_release_meta(existing).get("version") or 0) + 1 if existing else 1
    meta = dict(snap["meta"])
    meta["self_service"] = {"source_model_id": rec["target_id"], "request_id": rec["id"], "version": version,
                            "released_at": _now()}
    message = f"Self-Service: Version {version}, Antrag {rec['id']}"
    if existing is None:
        owner = v.get("publisher_user_id") or approver.id
        form = ModelForm(id=pid, base_model_id=snap["base_model_id"], name=snap["name"], meta=meta, params=snap["params"],
                         access_grants=_grants(audience), commit_message=message)
        model = await Models.insert_new_model(form, owner)
        added = _grants(audience)
        event = EVENTS.MODEL_CREATED
    else:
        form = ModelForm(id=pid, base_model_id=snap["base_model_id"], name=snap["name"], meta=meta, params=snap["params"],
                         commit_message=message)
        model = await Models.update_model_by_id(pid, form)  # Owner bleibt; Open WebUI legt einen Historien-Eintrag an
        added = await _grant_each("model", pid, _grants(audience), set(_grant_tuples(existing.access_grants)))
        event = EVENTS.MODEL_ACCESS_UPDATED
    if model is None:
        raise RuntimeError("Modellkopie konnte nicht geschrieben werden")
    baseline = _item_hash("model", model)
    # Frühere Freigaben derselben Kopie gelten jetzt für den neuen, geprüften Stand.
    for old in await _list(T.c.kind == "share", T.c.status == "approved", T.c.target_id == rec["target_id"], limit=1000):
        op = dict(old.get("payload") or {})
        if op.get("published_id") == pid:
            op.update(baseline=baseline, baseline_at=_now(), version=version)
            await _set_values(old["id"], {"payload": op})
    try:
        await publish_event(request, event, actor=approver, subject_id=pid, source=SOURCE,
                            data={"name": snap["name"], "request_id": rec["id"], "version": version})
    except Exception as e:
        log.warning("self-service: Event nicht publiziert: %s", e)
    payload = {**p, "granted": added, "baseline": baseline, "baseline_at": _now(), "version": version}
    return {
        "values": {"payload": payload},
        "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. Veröffentlicht ist Version {version} als eigenes "
                   f"Modell; Ihr Original bleibt privat. Änderungen veröffentlichen Sie mit einem neuen Antrag.",
    }


async def _do_share(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    if (rec.get("payload") or {}).get("mode") == "copy":
        item = await _get_item("model", rec["target_id"])
        if item is None:
            raise LookupError("Modell existiert nicht mehr.")
        if item.user_id != rec["user_id"]:
            raise PermissionError("Antragsteller:in ist nicht mehr Owner.")
        return await _publish_copy(request, approver, rec, audience, v)
    item = await _get_item(rec["target_type"], rec["target_id"])
    if item is None:
        raise LookupError(f"{TARGET_LABEL.get(rec['target_type'], 'Objekt')} existiert nicht mehr.")
    if item.user_id != rec["user_id"]:
        raise PermissionError("Antragsteller:in ist nicht mehr Owner.")
    # Nur ergänzen, nie die Liste zurückschreiben: parallel entzogene Rechte bleiben entzogen.
    added = await _grant_each(rec["target_type"], rec["target_id"], _grants(audience), set(_grant_tuples(item.access_grants)))
    if rec["target_type"] == "model":
        try:
            from open_webui.models.models import Models

            await Models.update_model_updated_at_by_id(rec["target_id"])
        except Exception as e:
            log.warning("self-service: updated_at nicht gesetzt: %s", e)
    try:
        await publish_event(request, EVENTS.MODEL_ACCESS_UPDATED if rec["target_type"] == "model" else EVENTS.SKILL_UPDATED,
                            actor=approver, subject_id=rec["target_id"], source=SOURCE,
                            data={"name": rec["name"], "request_id": rec["id"]})
    except Exception as e:
        log.warning("self-service: Event nicht publiziert: %s", e)
    payload = {**(rec.get("payload") or {}), "granted": added, "baseline": _item_hash(rec["target_type"], item),
               "baseline_at": _now()}
    return {
        "values": {"payload": payload},
        "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. Die gewählten Gruppen/Teams haben jetzt Lesezugriff. "
                   "Ändern Sie das Objekt, braucht es eine neue Freigabe.",
    }


# ===========================================================================
# src/wss/kinds/tool.py
# ===========================================================================
# Tool-Einreichungen annehmen (ab 1.0 ohne Installation).
#
# Die Function legt kein Tool an und lädt keinen Code. Annehmen heißt: Das AI-Team übernimmt die
# Einreichung und entscheidet selbst über die Umsetzung, z. B. als MCP-Server. Den Code und die
# Prüfhinweise zeigt die Prüfkarte, die Function wird damit keine Plattform zur Ausführung von Code.


# from fastapi import Request

# from ..notify import _describe


async def _do_tool(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    return {
        "values": {},
        "message": f"Ihr {_describe(rec)} wurde angenommen. Das AI-Team setzt es um und meldet sich, sobald es "
                   "verfügbar ist.",
    }


# ===========================================================================
# src/wss/kinds/skill.py
# ===========================================================================
# Eingereichten Skill anlegen. Owner wird die freigebende Admin-Person.

# from fastapi import Request

# from ..access import _grant_each, _grant_tuples, _grants
# from ..notify import _describe


def _skill_files_key(files) -> list:
    return sorted((f.get("path"), f.get("encoding") or None, f.get("content")) for f in files or [] if isinstance(f, dict))


def _skill_matches(skill, files: list) -> bool:
    """Vorhandener Skill entspricht genau den eingereichten Dateien, nicht nur der SKILL.md (S30)."""
    data = getattr(skill, "data", None)
    stored = data.get("files") if isinstance(data, dict) else None
    if stored is None:  # Fassung ohne Dateiliste: nur SKILL.md vergleichbar
        return getattr(skill, "content", None) == next((f.get("content") for f in files if f.get("path") == "SKILL.md"), None)
    return _skill_files_key(stored) == _skill_files_key(files)


async def _do_skill(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    from open_webui.models.skills import SkillForm, Skills
    from open_webui.routers import skills as core_skills

    files = (rec.get("payload") or {}).get("files") or []
    content = next((f.get("content") for f in files if f.get("path") == "SKILL.md"), "")
    grants = [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}] + _grants(audience)
    existing = await Skills.get_skill_by_id(rec["target_id"])
    if existing is not None:
        if not _skill_matches(existing, files):
            raise LookupError("Die Skill-ID ist inzwischen mit anderem Inhalt belegt.")
        await _grant_each("skill", existing.id, grants, set(_grant_tuples(getattr(existing, "access_grants", []))))
        skill = existing
    else:
        form = SkillForm(id=rec["target_id"], name=rec["name"], description=rec["description"] or None, content=content,
                         files=files, commit_message=f"Freigegeben über Self-Service (Antrag {rec['id']})",
                         access_grants=grants)
        # Wie das Chat-Built-in create_skill: Original-Handler mit db=None. Owner = freigebende Admin-Person.
        skill = await core_skills.create_new_skill(request, form, approver, None)
    return {
        "values": {"target_id": getattr(skill, "id", rec["target_id"])},
        "message": f"Ihr {_describe(rec)} wurde geprüft und freigegeben. Er steht im Chat zur Verfügung.",
    }


# ===========================================================================
# src/wss/kinds/connector.py
# ===========================================================================
# Zugriff auf einen Konnektor: ergänzt die access_grants der Verbindung in
# tool_server.connections.

# from typing import Optional

# from fastapi import Request

# from open_webui.events import EVENTS, publish_event

# from ..core import SOURCE, log
# from ..access import _grants
# from ..security import _audit
# from ..connectors import (
#     CONNECTIONS_KEY, _conn_config, _conn_key, _conn_metas, _connections, _edit_connection, _persistent_connections,
# )
# from ..notify import _describe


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
    if not _persistent_connections():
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
    try:
        await publish_event(request, EVENTS.CONFIG_TOOL_SERVERS_UPDATED, actor=approver, subject_id=CONNECTIONS_KEY,
                            subject_type="config", source=SOURCE,
                            data={"connector": rec["target_id"], "request_id": rec["id"]})
    except Exception as e:
        log.warning("self-service: Event nicht publiziert: %s", e)
    who = "Sie" if personal else "Die gewählten Gruppen"
    return {"values": {"payload": {**(rec.get("payload") or {}), "granted": wanted}},
            "message": f"Ihr Antrag auf {_describe(rec)} wurde freigegeben. {who} können ihn jetzt im Chat nutzen."}


# ===========================================================================
# src/wss/kinds/access.py
# ===========================================================================
# Zugriff auf einen Katalogeintrag (ab 2.0): Lesezugriff auf das Objekt in Open WebUI für die
# antragstellende Person oder eigene Gruppen und Teams. Nur ergänzen, nie die Liste zurückschreiben.

# from fastapi import Request

# from open_webui.events import EVENTS, publish_event

# from ..core import ITEM_EFFECT, SOURCE, log
# from ..access import _grant_each, _grant_tuples, _grants
# from ..catalog import _object


def _access_wanted(rec: dict, audience: list) -> list[dict]:
    if (rec.get("payload") or {}).get("personal"):
        return [{"principal_type": "user", "principal_id": rec["user_id"], "permission": "read"}]
    return _grants(audience)


async def _do_access(request: Request, approver, rec: dict, audience: list, v: dict) -> dict:
    p = rec.get("payload") or {}
    item_type, object_id = rec["target_type"], p.get("object_id")
    obj = await _object(item_type, object_id)
    if obj is None:
        raise LookupError("Das Objekt zum Katalogeintrag existiert nicht mehr.")
    wanted = _access_wanted(rec, audience)
    if not wanted:
        raise LookupError("Keine gültige Zielgruppe.")
    added = await _grant_each(item_type, object_id, wanted, set(_grant_tuples(getattr(obj, "access_grants", None))))
    if item_type == "model":
        try:  # Modelllisten der Replicas neu laden lassen
            from open_webui.models.models import Models

            await Models.update_model_updated_at_by_id(object_id)
        except Exception as e:
            log.warning("self-service: updated_at nicht gesetzt: %s", e)
    name = item_type.upper()
    try:  # für Skills kennt Open WebUI kein eigenes ACCESS_UPDATED
        event = getattr(EVENTS, "SKILL_UPDATED" if item_type == "skill" else f"{name}_ACCESS_UPDATED")
        await publish_event(request, event, actor=approver, subject_id=object_id, source=SOURCE,
                            data={"name": rec["name"], "request_id": rec["id"], "catalog_id": p.get("catalog_id")})
    except Exception as e:
        log.warning("self-service: Event nicht publiziert: %s", e)
    who = "Sie" if p.get("personal") else "Die gewählten Gruppen und Teams"
    return {"values": {"payload": {**p, "granted": wanted, "added": added}},
            "message": f"Ihr Antrag auf „{rec['name']}“ wurde freigegeben. {who} haben jetzt Lesezugriff, "
                       f"„{rec['name']}“ {ITEM_EFFECT.get(item_type, 'ist nutzbar')}."}


# ===========================================================================
# src/wss/approval.py
# ===========================================================================
# Freigeben und Ablehnen.
#
# Prüfung zum Freigabezeitpunkt (_precheck), atomarer Wechsel nach approving, Ausführung über
# HANDLERS, bei Fehlern Status failed (erneut freigebbar).

# from typing import Optional

# from fastapi import HTTPException, Request

# from open_webui.models.users import Users

# from .core import ADMIN_KINDS, CONFIRM_KINDS, OPEN_STATES, VERIFIED_ROLES, log, _now
# from .db import _get, _transition
# from .settings import _kind_enabled
# from .access import _audience_names, _clean_audience, _decide_ctx, _grant_tuples, _member_ids, _share_types, _user_audiences
# from .security import _audit, _sha256_of
# from .analysis.skill import _analyze_skill
# from .analysis.run import _run_analysis
# from .notify import _describe, _inbox
# from .kinds.knowledge import _do_knowledge
# from .kinds.share import _do_share, _release_of, _snapshot_sha
# from .kinds.tool import _do_tool
# from .kinds.skill import _do_skill
# from .kinds.connector import _connector_status, _do_connector
# from .kinds.access import _do_access
# from .catalog import _cat_get, _check_entry, _object, _outside_visibility, _provider_of, _visible


async def _fail(req_id: str, claimed: dict, approver, detail: str, status_code: int = 500):
    payload = {k: x for k, x in (claimed.get("payload") or {}).items() if k != "interrupted"}
    failed = await _transition(req_id, ("approving",), {"status": "failed", "payload": payload})
    _audit("failed", failed or claimed, approver, detail=detail)
    raise HTTPException(status_code=status_code, detail=f"{detail} Der Antrag steht auf „Fehler“ und kann erneut freigegeben werden.")


async def _cross_departments(rec: dict, final: list, resp: dict, names: dict) -> list[str]:
    """Zuständige, wenn die Kopie nach dieser Freigabe mehr als einen Fachbereich erreicht, sonst [] (S28).

    Gezählt werden die neue Zielgruppe und alle, die die veröffentlichte Kopie schon nutzen. Gruppen
    ohne Zuordnung, Teams und einzelne Personen zählen als zentrale Zuständigkeit.
    """
    try:
        pub = await _release_of(rec["target_id"])
    except LookupError as e:
        raise HTTPException(status_code=409, detail=str(e))
    reach = {(a["type"], a["id"]) for a in final}
    if pub is not None:
        reach |= {(t, i) for t, i, _ in _grant_tuples(getattr(pub, "access_grants", None) or [])}
    owners = {resp.get(("group", i)) if t == "group" else None for t, i in reach}
    if len(owners) <= 1:
        return []
    return sorted(names.get(("group", o), o) if o else "zentral" for o in owners)


HANDLERS = {"knowledge": _do_knowledge, "share": _do_share, "tool": _do_tool, "skill": _do_skill,
            "connector": _do_connector, "access": _do_access}


async def _precheck(approver, rec: dict, audience: Optional[list], v: dict) -> list:
    """Alles, was beim Antrag galt, zum Freigabezeitpunkt erneut prüfen (S07, S08, S15).

    Liefert die endgültige Zielgruppe. Bei Abweichung 403/409, der Antrag bleibt unverändert offen.
    """
    kind = rec["kind"]
    if not _kind_enabled(kind, v):
        raise HTTPException(status_code=403, detail="Diese Antragsart ist deaktiviert. Freigabe nicht möglich.")
    if kind == "share" and rec.get("target_type") not in _share_types(v):
        raise HTTPException(status_code=403, detail="Dieser Freigabetyp ist deaktiviert (share_types).")
    requester = await Users.get_user_by_id(rec["user_id"])
    if requester is None or requester.role not in VERIFIED_ROLES:
        raise HTTPException(status_code=409, detail="Antragsteller:in existiert nicht mehr oder ist gesperrt. Bitte ablehnen.")

    names = await _audience_names()
    requested = [a for a in rec.get("audience") or []]
    requested_keys = {(a["type"], a["id"]) for a in requested}
    if audience is None:
        gone = [a["id"] for a in requested if (a["type"], a["id"]) not in names]
        if gone:
            raise HTTPException(status_code=409, detail=f"Zielgruppe existiert nicht mehr: {', '.join(gone)}. Bitte abwählen.")
        final = _clean_audience(requested, set(names))
    else:
        final = _clean_audience(audience, set(names))
        extra = [a for a in final if (a["type"], a["id"]) not in requested_keys]
        if extra and approver.role != "admin":
            raise HTTPException(status_code=403, detail="Approver dürfen Zielgruppen nur einschränken. Erweitern dürfen nur Admins.")
    # Mitgliedschaft der antragstellenden Person in den beantragten Zielgruppen (von Admins ergänzte ausgenommen)
    member = {(a["type"], a["id"]) for a in await _user_audiences(requester)}
    lost = [names.get((a["type"], a["id"]), a["id"]) for a in final
            if (a["type"], a["id"]) in requested_keys and (a["type"], a["id"]) not in member]
    if lost:
        raise HTTPException(status_code=409, detail=f"Antragsteller:in ist nicht mehr Mitglied in: {', '.join(lost)}. "
                                                     "Zielgruppe abwählen oder Antrag ablehnen.")

    payload = rec.get("payload") or {}
    if kind in ("knowledge", "share") and not (approver.role == "admin" and v["admins_can_approve"]):
        # Zuständigkeit je Zielgruppe (S15, ab 0.8): zugeordnete Gruppen entscheidet der Fachbereich,
        # alle anderen die zentralen Approver.
        ctx = await _decide_ctx(approver, v)
        foreign = []
        cross = await _cross_departments(rec, final, ctx["resp"], names) if kind == "share" and payload.get("mode") == "copy" else []
        if cross:
            # Die veröffentlichte Kopie erreicht mehrere Fachbereiche (S28): Eine neue Version änderte das
            # Modell auch für die anderen. Das entscheidet die zentrale Freigabe, nicht ein Fachbereich.
            if not ctx["central"]:
                raise HTTPException(status_code=403, detail=f"Das Modell erreicht mehrere Fachbereiche ({', '.join(cross)}). "
                                                             "Diese Freigabe entscheidet die zentrale Freigabe.")
        for a in final if not cross else []:
            owners = ctx["resp"].get(("group", a["id"])) if a["type"] == "group" else None
            if not (owners in ctx["member"] if owners else ctx["central"]):
                foreign.append(names.get((a["type"], a["id"]), a["id"]))
        if foreign:
            raise HTTPException(status_code=403, detail=f"Für {', '.join(foreign)} entscheidet ein anderer Fachbereich bzw. "
                                                         "die zentrale Freigabe. Zielgruppe abwählen.")
        if not final and not ctx["central"]:
            raise HTTPException(status_code=403, detail="Anträge ohne Zielgruppe entscheidet die zentrale Freigabe.")

    if kind == "share" and not final:
        raise HTTPException(status_code=400, detail="Mindestens eine Zielgruppe nötig.")
    if kind == "share" and payload.get("mode") == "copy":
        if payload.get("snapshot_sha256") != _snapshot_sha(payload.get("snapshot") or {}):
            raise HTTPException(status_code=409, detail="Stand wurde nach dem Einreichen verändert. Bitte ablehnen.")
        if v.get("publisher_user_id") and await Users.get_user_by_id(v["publisher_user_id"]) is None:
            raise HTTPException(status_code=409, detail="publisher_user_id verweist auf keine vorhandene Person.")
    if kind == "connector":
        _, reason = await _connector_status(rec["target_id"])
        if reason:
            raise HTTPException(status_code=409, detail=reason)
        if payload.get("catalog_id"):  # aus dem Katalog beantragt (S04): Katalogbedingungen gelten weiter
            await _precheck_catalog(rec, requester, final, payload, v, item_type="connector", object_id=rec["target_id"])
        if not payload.get("personal") and not [a for a in final if a["type"] == "group"]:
            raise HTTPException(status_code=400, detail="Mindestens eine Gruppe nötig.")
    if kind == "access":
        await _precheck_access(approver, rec, requester, final, payload, v)
    if kind in ADMIN_KINDS:
        if payload.get("sha256") and payload["sha256"] != _sha256_of(kind, payload):
            raise HTTPException(status_code=409, detail="Inhalt wurde nach dem Einreichen verändert. Bitte ablehnen.")
        if kind == "skill":
            check = await _run_analysis(_analyze_skill, payload.get("files") or [], v)
            if not check["ok"]:
                raise HTTPException(status_code=409, detail=f"Skill entspricht nicht mehr den Regeln: {check['error']}")
    return final


async def _precheck_catalog(rec: dict, requester, final: list, payload: dict, v: dict, *, item_type: str,
                            object_id: str) -> dict:
    """Katalog (ab 2.0), für access und für Konnektor-Anträge aus dem Katalog: Eintrag veröffentlicht,
    unverändert zugeordnet, im geprüften Stand (S03), für die Person sichtbar, Zielgruppen innerhalb der
    Sichtbarkeit (S01). Liefert den Eintrag."""
    entry = await _cat_get(payload.get("catalog_id"))
    if entry is None or entry["status"] != "published":
        raise HTTPException(status_code=409, detail="Der Katalogeintrag ist nicht mehr veröffentlicht. Bitte ablehnen.")
    if entry["item_type"] != item_type or entry["object_id"] != object_id:
        raise HTTPException(status_code=409, detail="Der Katalogeintrag verweist inzwischen auf ein anderes Objekt. Bitte ablehnen.")
    obj = await _object(entry["item_type"], entry["object_id"])
    if obj is None:
        raise HTTPException(status_code=409, detail="Das Objekt zum Katalogeintrag existiert nicht mehr. Bitte ablehnen.")
    reason = await _check_entry(entry, v, obj)
    if reason:
        raise HTTPException(status_code=409, detail=f"Der Katalogeintrag muss neu geprüft werden: {reason}")
    if not _visible(entry, await _member_ids(requester)):
        raise HTTPException(status_code=409, detail="Der Eintrag ist für die antragstellende Person nicht mehr sichtbar. Bitte ablehnen.")
    outside = _outside_visibility(entry, final)
    if outside:
        names = await _audience_names()
        raise HTTPException(status_code=409, detail="Diese Zielgruppen dürfen den Eintrag nicht sehen: "
                            + ", ".join(names.get((a["type"], a["id"]), a["id"]) for a in outside) + ". Abwählen oder ablehnen.")
    return entry


async def _precheck_access(approver, rec: dict, requester, final: list, payload: dict, v: dict) -> None:
    """Katalog (ab 2.0): Katalogbedingungen, dazu die Zuständigkeit der aktuellen Anbietergruppe (S02, S05)."""
    entry = await _precheck_catalog(rec, requester, final, payload, v, item_type=rec.get("target_type"),
                                    object_id=payload.get("object_id"))
    pg = _provider_of(entry, v)
    if approver.role != "admin":
        ctx = await _decide_ctx(approver, v)
        if not (pg in ctx["providers"] if pg else ctx["central"]):
            raise HTTPException(status_code=403, detail="Über diesen Eintrag entscheidet seine Anbietergruppe.")
    if not payload.get("personal") and not final:
        raise HTTPException(status_code=400, detail="Mindestens eine Gruppe oder ein Team nötig.")


async def _approve(request: Request, approver, rec: dict, comment: str, audience: Optional[list], v: dict,
                   confirm: bool = False):
    req_id = rec["id"]
    if rec["user_id"] == approver.id and not v["allow_self_approval"]:
        raise HTTPException(status_code=403, detail="Vier-Augen-Prinzip: eigener Antrag kann nicht freigegeben werden.")
    if rec["kind"] in CONFIRM_KINDS and not confirm:
        raise HTTPException(status_code=400, detail="Bitte bestätigen, dass Inhalt und alle Hinweise geprüft wurden.")
    final_audience = await _precheck(approver, rec, audience, v)

    claimed = await _transition(
        req_id, OPEN_STATES,
        {"status": "approving", "decided_by": approver.id, "decided_at": _now(),
         "decision_comment": (comment or "")[:2000], "audience": final_audience},
    )
    if claimed is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")

    try:
        result = await HANDLERS[claimed["kind"]](request, approver, claimed, final_audience, v)
    except HTTPException as e:  # z. B. Tool-ID vergeben, Modul lädt nicht
        log.warning("self-service: Freigabe %s fehlgeschlagen: %s", req_id, e.detail)
        await _fail(req_id, claimed, approver, f"Anlage fehlgeschlagen: {e.detail}.", status_code=400)
    except (LookupError, PermissionError) as e:
        await _fail(req_id, claimed, approver, str(e), status_code=409)
    except Exception as e:
        log.exception("self-service: Freigabe %s fehlgeschlagen: %s", req_id, e)
        await _fail(req_id, claimed, approver, "Anlage fehlgeschlagen.")

    done = await _transition(req_id, ("approving",), {"status": "approved", **result["values"]})
    if done is None:  # z. B. vom Abgleich nach sehr langer Laufzeit auf "failed" gesetzt; erneute Freigabe ist idempotent
        log.warning("self-service: Status von %s wurde während der Freigabe geändert", req_id)
        return await _get(req_id) or claimed
    changed = {(a["type"], a["id"]) for a in final_audience} != {(a["type"], a["id"]) for a in rec.get("audience") or []}
    _audit("approved", done, approver, **({"audience_requested": rec.get("audience")} if changed else {}))
    await _inbox({claimed["user_id"]}, result["message"], f"wss:{req_id}:approved", v)
    return done


async def _reject(approver, rec: dict, comment: str, v: dict):
    done = await _transition(
        rec["id"], OPEN_STATES,
        {"status": "rejected", "decided_by": approver.id, "decided_at": _now(), "decision_comment": (comment or "")[:2000]},
    )
    if done is None:
        raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
    _audit("rejected", done, approver)
    await _inbox(
        {done["user_id"]},
        f"Ihr Antrag auf {_describe(done)} wurde abgelehnt. {('Begründung: ' + comment) if comment else ''}",
        f"wss:{rec['id']}:rejected",
        v,
    )
    return done


# ===========================================================================
# src/wss/recert.py
# ===========================================================================
# Rezertifizierung von Konnektor-Zugriffen (K5, ab 0.8).
#
# Liste für Datenverantwortliche und Admins, Entziehen, Erinnerungen alle recertify_days.

# from typing import Optional

# from fastapi import HTTPException, Request

# from .core import RECOVERY_AFTER, _STATE, log, _now
# from .db import T, _list, _state_claim, _transition
# from .access import _admin_user_ids, _audience_names, _group_member_ids, _member_ids, _responsibilities
# from .security import _audit
# from .connectors import _edit_connection
# from .notify import _inbox
# from .kinds.connector import _connector_wanted
# from .web.common import _users_map


async def _recert_scope(user) -> Optional[set[str]]:
    """Katalog-Schlüssel, für die die Person Datenverantwortliche:r ist; None = alle (Admin)."""
    if user.role == "admin":
        return None
    member = await _member_ids(user)
    return {sid for (st, sid), gid in (await _responsibilities()).items() if st == "connector" and gid in member}


async def _recert_list(user) -> list[dict]:
    scope = await _recert_scope(user)
    if scope is not None and not scope:
        return []
    recs = [r for r in await _list(T.c.kind == "connector", T.c.status == "approved", limit=5000)
            if scope is None or r["target_id"] in scope]
    names = await _audience_names()
    users = await _users_map({r["user_id"] for r in recs} | {r.get("decided_by") for r in recs})
    by_key: dict[str, dict] = {}
    for r in recs:
        p = r.get("payload") or {}
        e = by_key.setdefault(r["target_id"], {"key": r["target_id"], "name": r["name"], "grants": []})
        e["grants"].append({
            "request_id": r["id"], "requester": users.get(r["user_id"]), "personal": bool(p.get("personal")),
            "audience": [{**a, "name": names.get((a["type"], a["id"]), a["id"])} for a in r.get("audience") or []],
            "approved_at": r.get("decided_at"), "decided_by": users.get(r.get("decided_by")),
        })
    return sorted(by_key.values(), key=lambda e: e["name"].lower())


async def _remove_grants(rec: dict, actor) -> list[dict]:
    """Die über diesen Antrag gesetzten Grants aus der Verbindung entfernen (idempotent).

    Grants, die ein anderer aktiver Antrag auf denselben Konnektor ebenfalls gesetzt hat, bleiben.
    Existiert die Verbindung nicht mehr, gibt es nichts zu entfernen.
    """
    p = rec.get("payload") or {}
    granted = p.get("granted") or _connector_wanted(rec, rec.get("audience") or [])
    keep = set()
    for other in await _list(T.c.kind == "connector", T.c.target_id == rec["target_id"], T.c.status == "approved",
                             T.c.id != rec["id"], limit=5000):
        op = other.get("payload") or {}
        for g in op.get("granted") or _connector_wanted(other, other.get("audience") or []):
            keep.add((g["principal_type"], g["principal_id"], g.get("permission", "read")))
    drop = {(g["principal_type"], g["principal_id"], g.get("permission", "read")) for g in granted} - keep

    def remove(config: dict) -> tuple[list, list]:
        before = [g for g in (config.get("access_grants") or []) if isinstance(g, dict)]
        config["access_grants"] = [g for g in before if (g.get("principal_type"), g.get("principal_id"),
                                                         g.get("permission")) not in drop]
        return before, [g for g in before if g not in config["access_grants"]]

    def audit(result, sha_before, sha_after) -> None:
        _audit("connector_write", rec, actor, grants_before=result[0], grants_removed=result[1],
               list_sha256_before=sha_before, list_sha256_after=sha_after)

    try:
        return (await _edit_connection(rec["target_id"], remove, audit))[1]
    except LookupError:
        return []


async def _finish_revoke(rec: dict, actor, v: dict, resumed: bool = False) -> Optional[dict]:
    done = await _transition(rec["id"], ("revoking",), {"status": "revoked"})
    if done is None:
        return None
    recert = (rec.get("payload") or {}).get("recert") or {}
    _audit("revoked_recert", done, actor, comment=recert.get("comment"), **({"resumed": True} if resumed else {}))
    await _inbox({rec["user_id"]}, f"Ihr Zugriff auf Konnektor „{rec['name']}“ wurde bei der Überprüfung entzogen."
                 + (f" Begründung: {recert['comment']}" if recert.get("comment") else ""), f"wss:{rec['id']}:recert", v)
    return done


async def _recert_revoke(request: Request, actor, rec: dict, comment: str, v: dict) -> dict:
    """Über den Self-Service gesetzten Konnektor-Zugriff entziehen (S16/S33).

    Drei Schritte: Status revoking (genau ein Aufruf gewinnt), Grants aus der Verbindung entfernen,
    Status revoked. Bricht die Replica nach dem ersten Schritt ab, setzt die Wartung den Entzug fort.
    """
    p = dict(rec.get("payload") or {})
    p["recert"] = {"at": _now(), "by": actor.id, "comment": (comment or "")[:500]}
    claimed = await _transition(rec["id"], ("approved",), {"status": "revoking", "payload": p})
    if claimed is None:
        raise HTTPException(status_code=409, detail="Zugriff ist nicht mehr aktiv.")
    try:
        await _remove_grants(claimed, actor)
    except Exception as e:  # Status zurücksetzen, damit Anzeige und Verbindung übereinstimmen
        await _transition(rec["id"], ("revoking",), {"status": "approved", "payload": rec.get("payload")})
        log.exception("self-service: Entzug %s fehlgeschlagen: %s", rec["id"], e)
        raise HTTPException(status_code=500, detail="Entzug fehlgeschlagen, Zugriff unverändert.")
    return await _finish_revoke(claimed, actor, v) or claimed


async def _resume_revocations(v: dict) -> int:
    """Entzüge fortsetzen, die länger als RECOVERY_AFTER auf revoking stehen (Abbruch der Replica)."""
    n = 0
    for rec in await _list(T.c.status == "revoking", limit=200):
        if int(((rec.get("payload") or {}).get("recert") or {}).get("at") or 0) > _now() - RECOVERY_AFTER:
            continue  # läuft womöglich noch
        try:
            await _remove_grants(rec, None)
            n += 1 if await _finish_revoke(rec, None, v, resumed=True) else 0
        except Exception as e:  # nächster Durchlauf versucht es erneut, Health meldet hängende Entzüge
            log.warning("self-service: Entzug %s nicht fortgesetzt: %s", rec["id"], e)
    return n


async def _recert_remind(v: dict) -> int:
    days = int(v.get("recertify_days") or 0)
    if days <= 0:
        return 0
    resp = await _responsibilities()
    counts: dict[str, tuple] = {}
    for r in await _list(T.c.kind == "connector", T.c.status == "approved", limit=5000):
        n, name = counts.get(r["target_id"], (0, r["name"]))
        counts[r["target_id"]] = (n + 1, name)
    sent = 0
    for key, (n, name) in counts.items():
        owners = resp.get(("connector", key))
        if not owners or not await _state_claim(f"recert:{key}", days * 86400):
            continue
        await _inbox(await _group_member_ids(owners) or await _admin_user_ids(), f"Konnektor „{name}“: {n} Zugriff(e) über den Self-Service. "
                     f"Bitte prüfen, ob sie noch nötig sind: {_STATE['prefix']}#recert", f"wss:recert:{key}:{_now()}", v)
        sent += 1
    return sent


# ===========================================================================
# src/wss/ops/recovery.py
# ===========================================================================
# Recovery unterbrochener Freigaben (S09).
#
# Anträge, die länger als RECOVERY_AFTER in approving stehen, werden gegen den Ist-Zustand in
# Open WebUI abgeglichen.

# from typing import Optional

# from sqlalchemy import select

# from open_webui.internal.db import get_async_db_context
from open_webui.models.knowledge import Knowledges

# from ..core import RECOVERY_AFTER, _STATE, log, _now
# from ..db import T, _list, _transition
# from ..access import _grant_tuples, _grants
# from ..security import _audit
# from ..items import _get_item
# from ..connectors import _conn_config
# from ..notify import _describe, _inbox
# from ..fingerprint import _item_hash
# from ..kinds.share import _release_meta, _release_of
# from ..kinds.skill import _skill_matches
# from ..kinds.connector import _connector_status, _connector_wanted
# from ..kinds.access import _access_wanted
# from ..catalog import _object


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


# ===========================================================================
# src/wss/ops/drift.py
# ===========================================================================
# Drift-Erkennung: geteilte Modelle und Skills (S03) sowie Konnektor-Grants (K2).

# from ..core import log, _now
# from ..db import T, _list, _set_values, _transition
# from ..access import _admin_user_ids, _approver_user_ids, _grants
# from ..security import _audit
# from ..items import _get_item
# from ..connectors import _conn_config, _conn_key, _connections
# from ..notify import _describe, _inbox
# from ..fingerprint import _item_hash
# from ..kinds.connector import _connector_wanted


async def _check_share_drift(target_type: str, target_id: str, v: dict) -> int:
    from open_webui.models.access_grants import AccessGrants

    # Freigaben im Kopie-Modus (ab 0.8) hängen an der veröffentlichten Kopie, nicht am Original.
    recs = [r for r in await _list(T.c.kind == "share", T.c.target_type == target_type, T.c.status == "approved", limit=5000)
            if ((r.get("payload") or {}).get("published_id") or r["target_id"]) == target_id]
    if not recs:
        return 0
    item = await _get_item(target_type, target_id)
    if item is None:
        return 0
    h = _item_hash(target_type, item)
    n = 0
    for rec in recs:
        p = dict(rec.get("payload") or {})
        if not p.get("baseline"):  # Freigaben vor 0.7: Fingerabdruck beim ersten Abgleich nachtragen
            p.update(baseline=h, baseline_at=_now(), baseline_source="nachgetragen")
            await _set_values(rec["id"], {"payload": p})
            continue
        if p["baseline"] == h:
            continue
        owner_and_approvers = {rec["user_id"]} | await _approver_user_ids(v)
        if v.get("share_drift_action", "revoke") == "revoke":
            p["drift"] = {"at": _now(), "hash": h, "action": "revoked"}
            done = await _transition(rec["id"], ("approved",), {"status": "revoked", "payload": p})
            if not done:
                continue
            granted = p.get("granted")
            if granted is None:  # Freigaben vor 0.7: beantragte Lesezugriffe
                granted = _grants(rec.get("audience") or [])
            for g in granted:
                try:
                    await AccessGrants.revoke_access(target_type, target_id, g["principal_type"], g["principal_id"],
                                                     g.get("permission", "read"))  # target_id = ggf. die Kopie
                except Exception as e:
                    log.warning("self-service: Grant nicht entzogen: %s", e)
            _audit("revoked_drift", done, None, revoked=granted)
            await _inbox(owner_and_approvers, f"{_describe(rec)}: Das Objekt wurde nach der Freigabe geändert. "
                         "Die Freigabe wurde entzogen. Für die neue Fassung bitte erneut beantragen.",
                         f"wss:{rec['id']}:revoked", v)
        else:
            if (p.get("drift") or {}).get("hash") == h:
                continue
            p["drift"] = {"at": _now(), "hash": h, "action": "notified"}
            await _set_values(rec["id"], {"payload": p})
            _audit("drift_notified", rec, None)
            await _inbox(owner_and_approvers, f"{_describe(rec)}: Das Objekt wurde nach der Freigabe geändert. "
                         "Die Freigabe besteht weiter, bitte prüfen.", f"wss:{rec['id']}:drift:{h[:12]}", v)
        n += 1
    return n


async def _sweep_share_drift(v: dict) -> int:
    targets = {(r["target_type"], (r.get("payload") or {}).get("published_id") or r["target_id"]) for r in
               await _list(T.c.kind == "share", T.c.status == "approved", limit=5000)}
    n = 0
    for tt, tid in targets:
        try:
            n += await _check_share_drift(tt, tid, v)
        except Exception as e:
            log.warning("self-service: Drift-Prüfung %s/%s fehlgeschlagen: %s", tt, tid, e)
    return n


async def _check_connector_grants(v: dict) -> int:
    """Über den Self-Service gesetzte Konnektor-Grants, die nicht mehr existieren, melden – nie wiederherstellen."""
    recs = await _list(T.c.kind == "connector", T.c.status == "approved", limit=5000)
    if not recs:
        return 0
    by_key = {_conn_key(c, i)[0]: _conn_config(c) for i, c in enumerate(await _connections())}
    n = 0
    for rec in recs:
        p = dict(rec.get("payload") or {})
        wanted = p.get("granted") or _connector_wanted(rec, rec.get("audience") or [])
        cfg = by_key.get(rec["target_id"])
        have = {(g.get("principal_type"), g.get("principal_id")) for g in (cfg or {}).get("access_grants") or []}
        missing = [g for g in wanted if (g["principal_type"], g["principal_id"]) not in have]
        if not missing:
            continue
        p["missing"] = {"at": _now(), "grants": missing}
        done = await _transition(rec["id"], ("approved",), {"status": "revoked", "payload": p})
        if not done:
            continue
        n += 1
        _audit("revoked_externally", done, None, missing=missing)
        await _inbox(await _admin_user_ids() | {rec["user_id"]},
                     f"{_describe(rec)}: Die Freigabe ist in den Verbindungen nicht mehr vorhanden (entfernt oder "
                     "überschrieben). Sie wird nicht automatisch wiederhergestellt, bei Bedarf bitte neu beantragen.",
                     f"wss:{rec['id']}:revoked", v)
    return n


# ===========================================================================
# src/wss/ops/policy.py
# ===========================================================================
# Compliance-Check der Open-WebUI-Rechte gegen die Rechte-Policy (S12).

# import hashlib
# import json
# from typing import Optional

# from open_webui.models.groups import Groups

# from ..core import _STATE, _csv, log, _now
# from ..db import _state_swap
# from ..access import _admin_user_ids
# from ..notify import _inbox


POLICY_FORBIDDEN = ("workspace.tools", "workspace.tools_import", "sharing.models", "sharing.public_models",
                    "sharing.knowledge", "sharing.public_knowledge", "sharing.tools", "sharing.public_tools",
                    "sharing.skills", "sharing.public_skills")
POLICY_AUTHORS = ("workspace.models", "workspace.models_import", "workspace.skills", "workspace.skills_import")
POLICY_MAINTAINERS = ("workspace.knowledge",)
# Ab 2.1.1. Geprüft nur, wenn die Funktion global an ist (Config-Schlüssel), und abschaltbar über das Valve
# policy_exempt_permissions, wenn ein Recht bewusst freigegeben ist.
POLICY_OPTIONAL = {
    # Über Tether eingebundene MCP- und OpenAPI-Server sieht nur die Person selbst: an Katalog und Freigabe vorbei.
    "features.tether": ("tether.enable", "umgeht Konnektor-Katalog und Freigabe"),
    "sharing.canvas": ("canvas.enable", "Teilen ohne Freigabeweg"),
    "sharing.public_canvas": ("canvas.enable", "Teilen ohne Freigabeweg"),
    "sharing.artifacts": ("artifacts.enable", "Teilen ohne Freigabeweg"),
    "sharing.public_artifacts": ("artifacts.enable", "Teilen ohne Freigabeweg"),
}


def _perm(perms: dict, dotted: str) -> bool:
    cur = perms
    for part in dotted.split("."):
        if not isinstance(cur, dict):
            return False
        cur = cur.get(part)
    return cur is True


async def _policy_check(v: dict, notify: bool = True) -> dict:
    """Standardrechte und alle Gruppen gegen die Rechte-Policy des Self-Service prüfen."""
    import copy

    from open_webui.models.config import Config

    defaults = await Config.get("user.permissions") or {}
    try:  # fehlende Schlüssel wie Open WebUI selbst mit den Standardwerten füllen
        from open_webui.config import DEFAULT_USER_PERMISSIONS
        from open_webui.utils.access_control import fill_missing_permissions

        defaults = fill_missing_permissions(copy.deepcopy(defaults), DEFAULT_USER_PERMISSIONS)
    except Exception:
        pass
    authors = set(_csv(v.get("author_group_ids", "")))
    maintainers = set(_csv(v.get("maintainer_group_id", ""))) | set(_csv(v.get("approver_group_ids", "")))
    exempt = set(_csv(v.get("policy_exempt_permissions", "")))
    # Funktion global aus: das Recht wirkt nicht und wird nicht gemeldet.
    gates = {gate: bool(await Config.get(gate, False)) for gate, _ in POLICY_OPTIONAL.values()}
    optional = {key: rule for key, (gate, rule) in POLICY_OPTIONAL.items() if gates[gate] and key not in exempt}
    violations = []

    def check(scope: str, perms: dict, gid: Optional[str]):
        for key in POLICY_FORBIDDEN:
            if _perm(perms, key):
                violations.append({"scope": scope, "group_id": gid, "permission": key, "rule": "nur Admins"})
        for key in POLICY_AUTHORS:
            if _perm(perms, key) and gid not in authors:
                violations.append({"scope": scope, "group_id": gid, "permission": key, "rule": "nur Autorengruppen"})
        for key in POLICY_MAINTAINERS:
            if _perm(perms, key) and gid not in maintainers:
                violations.append({"scope": scope, "group_id": gid, "permission": key,
                                   "rule": "nur KB-Pflege und Approver"})
        for key, rule in optional.items():
            if _perm(perms, key):
                violations.append({"scope": scope, "group_id": gid, "permission": key, "rule": rule})

    check("Standardrechte", defaults, None)
    for g in await Groups.get_all_groups():
        check(f"Gruppe {g.name}", getattr(g, "permissions", None) or {}, g.id)
    result = {"checked_at": _now(), "violations": violations}
    _STATE["policy"] = result
    sig = hashlib.sha256(json.dumps(sorted((x["scope"], x["permission"]) for x in violations)).encode()).hexdigest()[:16]
    if await _state_swap("policy", {"sig": sig, "count": len(violations)}) and violations:
        log.warning("self-service: %d Abweichung(en) der Rechte-Policy: %s", len(violations),
                    "; ".join(f"{x['scope']}: {x['permission']}" for x in violations[:10]))
        if notify:
            first = violations[0]
            await _inbox(await _admin_user_ids(),
                         f"Self-Service: {len(violations)} Abweichung(en) der Rechte-Policy, z. B. {first['scope']} hat "
                         f"{first['permission']} ({first['rule']}). Details unter {_STATE['prefix']}#status",
                         f"wss:policy:{sig}", v)
    return result


# ===========================================================================
# src/wss/ops/archived.py
# ===========================================================================
# Archivierte Konten: offene Anträge schließen.
#
# Archivierte Personen können sich nicht mehr anmelden, ihre Anträge blieben sonst offen und zählten weiter
# gegen das Limit, wenn das Konto wiederhergestellt wird. Auslöser ist das Event user.archived, die stündliche
# Wartung fängt verpasste Events ab.

# from typing import Optional

# from open_webui.models.users import Users

# from ..core import OPEN_STATES, log, _now
# from ..db import T, _list, _transition
# from ..security import _audit


async def _archived_ids(user_ids) -> set[str]:
    ids = list({u for u in user_ids if u})
    if not ids:
        return set()
    try:
        users = await Users.get_users_by_user_ids(ids)
    except Exception as e:
        log.debug("self-service: Archivstatus nicht lesbar: %s", e)
        return set()
    return {u.id for u in users if u.archived_at}


async def _close_archived_requests(user_id: Optional[str] = None) -> int:
    """Offene Anträge archivierter Konten zurückziehen: nach dem Event für eine Person, in der Wartung für alle."""
    where = [T.c.status.in_(OPEN_STATES)] + ([T.c.user_id == user_id] if user_id else [])
    recs = await _list(*where, limit=1000)
    archived = await _archived_ids(r["user_id"] for r in recs)
    closed = 0
    for rec in recs:
        if rec["user_id"] not in archived:
            continue
        done = await _transition(rec["id"], OPEN_STATES, {"status": "withdrawn", "decided_at": _now(),
                                                          "decision_comment": "Konto archiviert"})
        if done:
            _audit("withdrawn", done, None, reason="user_archived")
            closed += 1
    if closed:
        log.info("self-service: %d offene(r) Antrag/Anträge archivierter Konten zurückgezogen", closed)
    return closed


# ===========================================================================
# src/wss/ops/retention.py
# ===========================================================================
# Aufbewahrungsfristen (S13, ab 0.8).
#
# Inhalte entschiedener Anträge (Code, Dateien, Begründung) nach retention_days löschen; Hash und
# Entscheidung bleiben (PURGE_KEEP).

# import json

# from ..core import FINAL_STATES, PURGE_KEEP, SOURCE, log, _now
# from ..db import T, _list, _set_values


async def _purge(v: dict) -> int:
    """Inhalte entschiedener Anträge nach retention_days löschen; Hash, Metadaten und Entscheidung bleiben."""
    days = int(v.get("retention_days") or 0)
    if days <= 0:
        return 0
    # Marker: gelöschte Anträge haben eine leere Begründung (Pflichtfeld beim Einreichen)
    rows = await _list(T.c.status.in_(FINAL_STATES), T.c.decided_at < _now() - days * 86400, T.c.justification != "",
                       limit=1000)
    for r in rows:
        p = r.get("payload") or {}
        keep = {k: p[k] for k in PURGE_KEEP if k in p}
        a = p.get("analysis") or {}
        if a:  # Zählungen behalten, Fundstellen (enthalten Code-Ausschnitte) löschen
            keep["analysis"] = {"ok": a.get("ok"), "flag_count": a.get("flag_count", len(a.get("flags") or [])),
                                "high_count": a.get("high_count")}
        keep["purged_at"] = _now()
        await _set_values(r["id"], {"payload": keep, "justification": ""})
    if rows:
        log.info("AUDIT %s", json.dumps({"component": SOURCE, "action": "purged", "count": len(rows),
                                         "retention_days": days, "ts": _now()}))
    return len(rows)


# ===========================================================================
# src/wss/ops/maintenance.py
# ===========================================================================
# Hintergrund-Task je Replica.
#
# Jede Minute (SIDEBAR_INTERVAL): Eintrag in der Seitenleiste prüfen. Alle MAINT_INTERVAL Sekunden:
# Abgleich hängender Freigaben, Fortsetzen abgebrochener Entzüge.
# Stündlich zusätzlich Drift, Konnektor-Grants, Erinnerungen zur Rezertifizierung, Compliance-Check,
# Aufbewahrung, (ab 2.0) der geprüfte Stand der Katalogeinträge und (ab 2.1.1) offene Anträge archivierter Konten.

# import asyncio
# import time

# from ..core import MAINT_HOURLY, MAINT_INTERVAL, MAINT_START_DELAY, MAINTENANCE_ENABLED, SIDEBAR_INTERVAL, _STATE, log, _now
# from ..settings import _kind_enabled, _settings
# from ..sidebar import _sidebar_sync
# from ..recert import _recert_remind, _resume_revocations
# from .recovery import _reconcile
# from .drift import _check_connector_grants, _sweep_share_drift
# from .policy import _policy_check
# from .archived import _close_archived_requests
# from .retention import _purge
# from ..catalog import _catalog_sweep


async def _maintenance_once(v: dict, hourly: bool) -> dict:
    out = {"reconciled": await _reconcile(v), "revocations_resumed": await _resume_revocations(v)}
    if hourly:
        out["drift"] = await _sweep_share_drift(v)
        if _kind_enabled("connector", v):
            out["connector_missing"] = await _check_connector_grants(v)
            out["recert_reminders"] = await _recert_remind(v)
        if v.get("policy_check", True):
            out["policy_violations"] = len((await _policy_check(v))["violations"])
        out["purged"] = await _purge(v)
        out["archived_closed"] = await _close_archived_requests()
        if _kind_enabled("access", v):
            out["catalog_review"] = await _catalog_sweep(v)
    _STATE["maintenance"] = {"at": _now(), **out}
    return out


async def _maintenance_loop() -> None:
    await asyncio.sleep(MAINT_START_DELAY)
    last_run = last_hourly = -float("inf")
    while True:
        try:
            v, active = await _settings()
            # Seitenleiste jede Minute: Valves-Änderungen kommen nur auf einer Replica als Event an.
            _sidebar_sync(v, active)
            if active and time.monotonic() - last_run >= MAINT_INTERVAL:
                hourly = time.monotonic() - last_hourly >= MAINT_HOURLY
                await _maintenance_once(v, hourly)
                last_run = time.monotonic()
                if hourly:
                    last_hourly = last_run
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("self-service: Wartung fehlgeschlagen: %s", e)
        await asyncio.sleep(SIDEBAR_INTERVAL)


def _start_maintenance(app) -> None:
    # Der Task hängt an app.state, damit ein Code-Update (neues Modul) den alten Task beendet.
    old = getattr(app.state, "_wss_maintenance", None)
    if old is not None and not old.done():
        old.cancel()
    if MAINTENANCE_ENABLED:
        app.state._wss_maintenance = asyncio.create_task(_maintenance_loop())


# ===========================================================================
# src/wss/ops/health.py
# ===========================================================================
# Zustand für /api/health und den Admin-Status, ohne personenbezogene Daten.

# from ..core import RECOVERY_AFTER, _STATE, VERSION, log, _now
# from ..db import T, _list
# from ..settings import _settings
# from ..chat import CHAT_API


async def _health() -> tuple[int, dict]:
    problems, warnings = [], []
    try:
        v, active = await _settings()
    except Exception as e:
        log.error("self-service: Health ohne Einstellungen: %s", e)
        return 503, {"status": "error", "version": VERSION, "guard": "unknown", "problems": ["settings_unreadable"]}
    if _STATE["valves_error"]:
        problems.append("valves_invalid")
    if _STATE["core_handler"] is False:
        problems.append("core_handler_missing")
    if _STATE["schema_error"]:
        problems.append("schema_missing")
    if _STATE["prefix_error"]:
        warnings.append("route_prefix_invalid")
    if not active:
        warnings.append("function_inactive")
    if not v["guard_native_create"]:
        warnings.append("guard_disabled")
    if not v.get("portal_enabled", True):
        warnings.append("portal_disabled")
    if _STATE["unique_indexes"] is False:
        warnings.append("unique_indexes_missing")
    try:  # Entzug, den auch die Wartung nicht abschließen konnte (S16/S33)
        if any(int(((r.get("payload") or {}).get("recert") or {}).get("at") or 0) < _now() - 2 * RECOVERY_AFTER
               for r in await _list(T.c.status == "revoking", limit=50)):
            warnings.append("revocation_stuck")
    except Exception as e:
        log.warning("self-service: Health ohne Entzugsstatus: %s", e)
    sidebar = _STATE["sidebar"] or {}
    if sidebar.get("enabled") and not sidebar.get("installed"):
        warnings.append("sidebar_not_installed")
    policy = _STATE["policy"]
    if policy and policy["violations"]:
        warnings.append("policy_violations")
    guard = "degraded" if _STATE["core_handler"] is False else ("active" if v["guard_native_create"] else "disabled")
    body = {
        "status": "error" if problems else ("warning" if warnings else "ok"),
        "version": VERSION,
        "code_sha256": _STATE["code_sha256"],
        "guard": guard,
        "function_active": active,
        "problems": problems,
        "warnings": warnings,
        "policy_violations": len(policy["violations"]) if policy else None,
        "policy_checked_at": policy["checked_at"] if policy else None,
        "maintenance_at": (_STATE["maintenance"] or {}).get("at"),
        "sidebar": {"enabled": bool(sidebar.get("enabled")), "installed": bool(sidebar.get("installed")),
                    "sha256": sidebar.get("sha256"), "entry": bool(sidebar.get("entry")),
                    "chat_links": bool(sidebar.get("chat_links"))},
        "chat": {"registered": bool(_STATE["chat"]), "api": CHAT_API},  # ab 2.0.0-phase1.2
        "ts": _now(),
    }
    return (503 if problems else 200), body


# ===========================================================================
# src/wss/web/schemas.py
# ===========================================================================
# Request-Bodies der JSON-API.

from typing import Literal, Optional

from pydantic import BaseModel, Field


class AudienceRef(BaseModel):
    type: Literal["group", "team"]
    id: str


class RequestBody(BaseModel):
    kind: Literal["knowledge", "share", "tool", "skill", "connector"] = "knowledge"  # access: /catalog/{id}/install
    name: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=2000)
    justification: str = Field(default="", max_length=2000)
    audience: list[AudienceRef] = Field(default_factory=list)
    target_type: Optional[Literal["model", "skill"]] = None  # share
    target_id: Optional[str] = Field(default=None, max_length=256)  # share
    tool_id: Optional[str] = Field(default=None, max_length=64)  # tool
    skill_id: Optional[str] = Field(default=None, max_length=64)  # skill: ID der freigegebenen Kopie
    source_skill_id: Optional[str] = Field(default=None, max_length=256)  # skill: eigener Skill als Quelle
    content: Optional[str] = None  # tool: Code, skill: SKILL.md (ohne Quelle); Größe über Valves begrenzt
    connector_key: Optional[str] = Field(default=None, max_length=300)  # connector: Katalogschlüssel


class ConnectorMetaBody(BaseModel):
    key: str = Field(max_length=300)
    route: Literal["direct", "litellm", "other", ""] = ""
    owner: str = Field(default="", max_length=200)
    data_class: str = Field(default="", max_length=100)
    notes: str = Field(default="", max_length=2000)
    requestable: bool = True
    hidden: bool = False
    # ab 2.0.0-phase1.2: Chat-Hinweis. Suchbegriffe kommagetrennt, chat_hint = im Chat erkennen
    keywords: str = Field(default="", max_length=500)
    chat_hint: bool = True


class ResponsibilityBody(BaseModel):
    scope_type: Literal["group", "connector"]
    scope_id: str = Field(max_length=300)
    approver_group_id: str = Field(default="", max_length=300)  # leer = zentrale Regel


class DecisionBody(BaseModel):
    comment: str = Field(default="", max_length=2000)
    audience: Optional[list[AudienceRef]] = None  # nur einschränken; erweitern nur Admins
    confirm: bool = False  # Skills: alle Dateien und Hinweise geprüft (CONFIRM_KINDS)


class AnalyzeBody(BaseModel):
    content: str


class SkillAnalyzeBody(BaseModel):
    content: Optional[str] = None
    source_skill_id: Optional[str] = None


class CatalogEntryBody(BaseModel):
    """Katalogeintrag anlegen oder ändern (ab 2.0). item_type und object_id ändern sich nach dem Anlegen nicht."""
    item_type: Literal["model", "skill", "prompt", "knowledge", "tool", "connector"] = "model"
    object_id: str = Field(default="", max_length=300)
    title: str = Field(default="", max_length=120)
    summary: str = Field(default="", max_length=300)
    description: str = Field(default="", max_length=8000)
    category: str = Field(default="", max_length=60)
    tags: list[str] = Field(default_factory=list, max_length=10)
    provider_group_id: str = Field(default="", max_length=300)
    visibility: list[str] = Field(default_factory=lambda: ["*"], max_length=200)  # ["*"] = alle
    version: str = Field(default="", max_length=30)
    status: Literal["draft", "published", "deprecated"] = "draft"
    reconfirm: bool = False  # Objekt im aktuellen Stand erneut geprüft (S03): setzt den geprüften Stand neu


class InstallBody(BaseModel):
    """Hinzufügen aus dem Katalog: ohne Zielgruppe für sich, sonst für eigene Gruppen und Teams."""
    justification: str = Field(default="", max_length=2000)
    audience: list[AudienceRef] = Field(default_factory=list)


# ===========================================================================
# src/wss/web/common.py
# ===========================================================================
# Gemeinsame Hilfen der Routen: aktive Person, Ausgabe von Anträgen, ID-Prüfung, Skill-Dateien.

# import re
# from typing import Optional

from fastapi import Depends, HTTPException

# from open_webui.models.users import Users
from open_webui.utils.auth import get_verified_user

# from ..core import ADMIN_KINDS, ITEM_LABEL
# from ..settings import _settings
# from ..items import _get_item
# from ..analysis.skill import _file_size


async def _active_user(user=Depends(get_verified_user)):
    # Routen überleben Deaktivieren/Löschen bis zum Neustart -> bei jedem Aufruf prüfen.
    v, active = await _settings()
    if not active or not v.get("portal_enabled", True):
        raise HTTPException(status_code=404)
    return user


def _public(rec: dict, names: dict[tuple, str], users: dict[str, dict], with_content: bool) -> dict:
    out = {k: rec.get(k) for k in ("id", "kind", "name", "description", "justification", "status", "source",
                                    "decision_comment", "knowledge_id", "target_type", "target_id",
                                    "created_at", "decided_at")}
    out["audience"] = [{**a, "name": names.get((a["type"], a["id"]), a["id"])} for a in rec.get("audience") or []]
    out["requester"] = users.get(rec["user_id"])
    out["decided_by"] = users.get(rec.get("decided_by")) if rec.get("decided_by") else None
    payload = rec.get("payload") or {}
    if rec["kind"] in ADMIN_KINDS:
        out["analysis"] = payload.get("analysis")
        out["sha256"] = payload.get("sha256")
    if rec["kind"] == "share":
        out["drift"] = payload.get("drift")
        out["mode"] = payload.get("mode") or "grant"
        out["published_id"] = payload.get("published_id")
        out["version"] = payload.get("version")
    if payload.get("purged_at"):
        out["purged_at"] = payload["purged_at"]
    if rec.get("status") == "failed" and payload.get("interrupted"):
        out["interrupted"] = payload["interrupted"]
    if rec["kind"] == "connector" and payload.get("recert"):
        out["recert"] = payload["recert"]
    if rec["kind"] == "connector" and payload.get("missing"):
        out["missing"] = payload.get("missing")
    if rec["kind"] == "tool" and with_content:
        out["content"] = payload.get("content")
    if rec["kind"] == "skill":
        out["source_skill_id"] = payload.get("source_skill_id")
        if with_content:
            out["files"] = payload.get("files")
    if rec["kind"] == "connector":
        out["personal"] = bool(payload.get("personal"))
        out["connector_type"] = payload.get("type")
    if rec["kind"] == "access":
        out["personal"] = bool(payload.get("personal"))
        out["catalog_id"] = payload.get("catalog_id")
        out["object_id"] = payload.get("object_id")
        out["item_label"] = ITEM_LABEL.get(rec.get("target_type"), rec.get("target_type"))
        out["version"] = payload.get("version")
    return out


async def _users_map(ids: set[str]) -> dict[str, dict]:
    ids = {i for i in ids if i}
    if not ids:
        return {}
    try:  # eine Abfrage statt einer je Person (S05)
        users = await Users.get_users_by_user_ids(list(ids))
    except Exception:
        users = [u for u in [await Users.get_user_by_id(uid) for uid in ids] if u]
    return {u.id: {"id": u.id, "name": u.name, "email": u.email} for u in users}


def _check_tool_id(tool_id: str) -> str:
    tool_id = (tool_id or "").strip()
    if not tool_id or not tool_id.isidentifier():
        raise HTTPException(status_code=400, detail="Tool-ID: nur Buchstaben, Ziffern und Unterstrich, nicht mit Ziffer beginnen.")
    return tool_id.lower()


def _check_skill_id(skill_id: str) -> str:
    # Gleiche Regel wie create_new_skill: klein, Leerzeichen -> '-', nur [a-z0-9_-].
    skill_id = (skill_id or "").strip().lower().replace(" ", "-")
    if not re.fullmatch(r"[a-z0-9_-]+", skill_id):
        raise HTTPException(status_code=400, detail="Skill-ID: nur Kleinbuchstaben, Ziffern, '-' und '_'.")
    return skill_id


async def _skill_files_for(user, source_skill_id: Optional[str], content: Optional[str], v: dict) -> tuple[list, Optional[dict]]:
    """Dateien aus eigenem Skill (Snapshot) oder aus eingefügter SKILL.md."""
    source = None
    if source_skill_id:
        source = await _get_item("skill", source_skill_id)
        if source is None or source.user_id != user.id:
            raise HTTPException(status_code=404, detail="Nur eigene Skills können als Quelle dienen.")
        files = list((source.data or {}).get("files") or []) or [{"path": "SKILL.md", "content": source.content}]
    else:
        if not (content or "").strip():
            raise HTTPException(status_code=400, detail="SKILL.md fehlt.")
        files = [{"path": "SKILL.md", "content": content}]
    files = [{k: f.get(k) for k in ("path", "content", "encoding") if f.get(k) is not None} for f in files]
    if len(files) > int(v.get("skill_max_files") or 50):
        raise HTTPException(status_code=413, detail=f"Mehr als {v.get('skill_max_files')} Dateien.")
    if sum(_file_size(f) for f in files) > int(v["skill_max_kb"]) * 1024:
        raise HTTPException(status_code=413, detail=f"Skill größer als {v['skill_max_kb']} KB.")
    meta = {"source_skill_id": source.id, "source_version_id": getattr(source, "version_id", None)} if source else None
    return files, meta


# ===========================================================================
# src/wss/web/page.py
# ===========================================================================
# Portal-Seite mit strikter CSP (S14), Health-Endpunkt, Weiterleitung vom alten Pfad /kb-antrag.
#
# _PAGE_HTML erzeugt tools/build.py aus ui/index.html, ui/style.css und ui/app.js.

# import json

from fastapi import BackgroundTasks, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from open_webui.utils.auth import bearer_security, get_current_user

# from ..core import LEGACY_PREFIX, VERIFIED_ROLES
# from ..settings import _settings
# from ..ops.health import _health


def _page_headers(nonce: str) -> dict:
    # Strikte CSP (S14): nur eigene Skripte/Styles mit Nonce. Einbetten nur von derselben Herkunft
    # (ab 2.0: Overlay aus der Seitenleiste), fremde Seiten können das Portal nicht einrahmen.
    # Schriften lädt die Seite von Open WebUI (/assets/fonts), daher font-src 'self'.
    return {
        "Cache-Control": "no-store",
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
            "img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'"
        ),
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "X-Frame-Options": "SAMEORIGIN",
    }


def _render_page(prefix: str) -> tuple[str, str]:
    import secrets

    nonce = secrets.token_urlsafe(16)
    html = (_PAGE_HTML.replace("__PREFIX_JSON__", json.dumps(prefix))  # noqa: F821, _PAGE_HTML baut tools/build.py
            .replace("<style>", f'<style nonce="{nonce}">', 1).replace("<script>", f'<script nonce="{nonce}">', 1))
    return html, nonce


def _routes_page(router, prefix: str) -> None:
    """Seite, Health und Weiterleitung vom alten Pfad."""
    # ---- Seite: Session-Prüfung, bevor HTML ausgeliefert wird ----
    @router.get(prefix, include_in_schema=False)
    async def page(request: Request, response: Response, background_tasks: BackgroundTasks,
                   auth_token=Depends(bearer_security)):
        try:
            user = await get_current_user(request, response, background_tasks, auth_token)
        except Exception:
            user = None
        v, active = await _settings()
        if user is None or user.role not in VERIFIED_ROLES or not active or not v.get("portal_enabled", True):
            return RedirectResponse(url="/", status_code=302)
        html, nonce = _render_page(prefix)
        return HTMLResponse(html, headers=_page_headers(nonce))

    # ---- Health: ohne Anmeldung, ohne personenbezogene Daten (Readiness, Monitoring) ----
    @router.get(f"{prefix}/api/health", include_in_schema=False)
    async def health():
        from fastapi.responses import JSONResponse

        code, body = await _health()
        return JSONResponse(body, status_code=code, headers={"Cache-Control": "no-store"})

    if prefix != LEGACY_PREFIX:  # alte Lesezeichen und Inbox-Links
        @router.get(LEGACY_PREFIX, include_in_schema=False)
        async def legacy():
            return RedirectResponse(url=prefix, status_code=302)


# ===========================================================================
# src/wss/web/api_portal.py
# ===========================================================================
# Grunddaten fürs Portal: Rollen der Person, Konnektor-Katalog, eigene Objekte.

# import json

from fastapi import Depends, HTTPException, Request

# from ..core import CONFIRM_KINDS, KINDS
# from ..settings import _kind_enabled, _settings
# from ..sidebar import _sidebar_label
# from ..access import (
#     _audience_names, _decide_ctx, _decides_any, _grant_tuples, _is_admin_reviewer, _share_types, _user_audiences,
# )
# from ..security import _audit, _require_write_auth
# from ..items import _owned_items
# from ..connectors import _catalog, _conn_key, _connections, _persistent_connections, _save_conn_meta
# from ..kinds.share import _release_id, _release_meta, _release_of
# from ..recert import _recert_scope
# from ..catalog import _cat_list, _is_provider, _provider_ctx, _visible
# from ..chat import _chat_reset
# from .schemas import ConnectorMetaBody
# from .common import _active_user


def _routes_portal(router, prefix: str) -> None:
    """Grunddaten fürs Portal: Rollen der Person, Konnektor-Katalog, eigene Objekte."""
    @router.get(f"{prefix}/api/me", include_in_schema=False)
    async def me(user=Depends(_active_user)):
        v, _ = await _settings()
        ctx = await _decide_ctx(user, v)
        catalog = {"enabled": _kind_enabled("access", v), "provider": False, "visible": 0}
        if catalog["enabled"]:  # Reiter „Plugins“: für Anbieter immer, sonst sobald etwas sichtbar ist
            pctx = await _provider_ctx(user, v)
            catalog["provider"] = _is_provider(pctx)
            catalog["visible"] = sum(1 for e in await _cat_list() if _visible(e, pctx["member"]))
        return {
            "is_approver": _decides_any(ctx),  # Reiter „Zu prüfen“
            "catalog": catalog,
            "recert": user.role == "admin" or bool(await _recert_scope(user)),
            "share_mode": v.get("share_mode", "copy"),
            "is_admin_reviewer": _is_admin_reviewer(user),
            "audiences": await _user_audiences(user),
            "max_open": v["max_open_requests_per_user"],
            "enabled": {k: _kind_enabled(k, v) for k in KINDS},
            "share_types": _share_types(v),
            "tool_max_kb": v["tool_max_kb"],
            "skill_max_kb": v["skill_max_kb"],
            "connector_reviewers": v.get("connector_reviewers", "admins"),
            "is_admin": user.role == "admin",
            "confirm_kinds": list(CONFIRM_KINDS),
            "plugins": bool(v.get("sidebar_enabled")),
            "plugins_label": _sidebar_label(v),
        }

    @router.get(f"{prefix}/api/sidebar", include_in_schema=False)
    async def sidebar(user=Depends(_active_user)):
        # Schlank für loader.js (P01): nur ob der Eintrag erscheint und wie er heißt. Das Skript fragt
        # alle fünf Minuten nach, /api/me wäre dafür zu teuer (Gruppen, Zuständigkeiten, Katalog).
        v, _ = await _settings()
        return {"enabled": bool(v.get("sidebar_enabled")), "label": _sidebar_label(v)}

    # ---- Konnektor-Katalog ----
    @router.get(f"{prefix}/api/connectors", include_in_schema=False)
    async def connectors(user=Depends(_active_user)):
        v, _ = await _settings()
        if not _kind_enabled("connector", v):
            raise HTTPException(status_code=403, detail="Der Konnektor-Katalog ist deaktiviert.")
        return {"items": await _catalog(user, v), "persistent": _persistent_connections()}

    @router.put(f"{prefix}/api/connectors/meta", include_in_schema=False)
    async def connector_meta(request: Request, body: ConnectorMetaBody, user=Depends(_active_user)):
        _require_write_auth(request)
        if not _is_admin_reviewer(user):
            raise HTTPException(status_code=403, detail="Nur Admins pflegen den Katalog.")
        conns = await _connections()
        if body.key not in {_conn_key(c, i)[0] for i, c in enumerate(conns)}:
            raise HTTPException(status_code=404, detail="Konnektor nicht gefunden.")
        data = body.model_dump(exclude={"key"})
        await _save_conn_meta(body.key, data, user.id)
        _chat_reset()  # Suchbegriffe und chat_hint wirken auf dieser Replica sofort, sonst nach CHAT_INDEX_TTL
        _audit("connector_meta", {"kind": "connector", "target_type": "connector", "target_id": body.key,
                                  "name": json.dumps(data, ensure_ascii=False)[:500]}, user)
        return {"ok": True}

    @router.get(f"{prefix}/api/my-items", include_in_schema=False)
    async def my_items(user=Depends(_active_user)):
        v, _ = await _settings()
        shareable = _share_types(v)
        names = await _audience_names()
        items = []
        for it in await _owned_items(user):
            shared = [{"type": t, "id": i, "name": names.get((t, i), i)} for t, i, _ in it["grants"] if t in ("group", "team")]
            public = any(i == "*" for _, i, _ in it["grants"])
            entry = {"type": it["type"], "id": it["id"], "name": it["name"], "audience": shared, "public": public,
                     "shareable": it["type"] in shareable}
            if it["type"] == "model" and v.get("share_mode", "copy") == "copy":
                try:
                    pub = await _release_of(it["id"])
                except LookupError:
                    pub, entry["shareable"], entry["blocked"] = None, False, f"ID {_release_id(it['id'])} fremd belegt"
                if pub is not None:
                    entry["published"] = {
                        "id": pub.id, "version": _release_meta(pub).get("version"),
                        "audience": [{"type": t, "id": i, "name": names.get((t, i), i)}
                                     for t, i, _ in _grant_tuples(pub.access_grants) if t in ("group", "team")]}
            items.append(entry)
        return {"items": items}


# ===========================================================================
# src/wss/web/api_requests.py
# ===========================================================================
# Anträge: Liste, Detail, Vorabprüfung von Tools und Skills, Anlegen, Freigeben, Ablehnen,
# Zurückziehen.

# from fastapi import Depends, HTTPException, Request
from sqlalchemy import or_

# from ..core import ADMIN_KINDS, LIMIT_STATES, OPEN_STATES, TARGET_LABEL, _now
# from ..db import T, _count, _get, _list_light, _transition
# from ..settings import _kind_enabled, _settings
# from ..access import (
#     _audience_names, _can_decide, _can_decide_ctx, _decide_ctx, _decides_any, _grant_tuples, _share_types,
# )
# from ..security import _audit, _rate_limit, _require_write_auth
# from ..items import _get_item
# from ..analysis.tool import _analyze_tool
# from ..analysis.skill import _analyze_skill
# from ..analysis.run import _run_analysis
# from ..submit import _create_request, _submit_connector
# from ..kinds.share import _changes, _release_id, _release_meta, _release_of, _snapshot, _snapshot_sha
# from ..approval import _approve, _reject
# from ..catalog import _with_current_provider
# from .schemas import AnalyzeBody, DecisionBody, RequestBody, SkillAnalyzeBody
# from .common import _active_user, _check_skill_id, _check_tool_id, _public, _skill_files_for, _users_map


def _routes_requests(router, prefix: str) -> None:
    """Anträge: Liste, Detail, Vorabprüfung, Anlegen, Freigeben, Ablehnen, Zurückziehen."""
    @router.get(f"{prefix}/api/requests", include_in_schema=False)
    async def list_requests(scope: str = "mine", page: int = 1, per_page: int = 20, user=Depends(_active_user)):
        # Listen ohne Code und Dateien, seitenweise und in SQL gefiltert (S05). Inhalt: Detail-Endpunkt.
        v, _ = await _settings()
        page, per_page = max(1, page), min(max(1, per_page), 100)
        if scope == "pending":
            # Erst die Rolle, dann die Datenbank (S34): Wer nichts entscheidet, löst keine Abfrage aus.
            ctx = await _decide_ctx(user, v)
            if not (ctx["admin"] or _decides_any(ctx)):
                raise HTTPException(status_code=403)
            # Zuständigkeit je Antrag (zentral, Fachbereich, Datenverantwortliche) in Python; offene Anträge
            # sind wenige Hundert und werden ohne Code, Dateien und Snapshots geladen.
            where = [T.c.status.in_(OPEN_STATES)]
            if not ctx["admin"]:
                where.append(or_(T.c.kind.is_(None), T.c.kind.notin_(ADMIN_KINDS)))
            rows_open = await _with_current_provider(await _list_light(*where, limit=2000), v)  # Katalog: S02
            mine_ok = [r for r in rows_open if _can_decide_ctx(ctx, r, v)]
            total = len(mine_ok)
            rows = mine_ok[(page - 1) * per_page: page * per_page]
        else:
            where = (T.c.user_id == user.id,)
            total = await _count(*where)
            rows = await _list_light(*where, limit=per_page, offset=(page - 1) * per_page)
        names = await _audience_names()
        users = await _users_map({r["user_id"] for r in rows} | {r["decided_by"] for r in rows if r["decided_by"]})
        return {"items": [_public(r, names, users, with_content=False) for r in rows],
                "total": total, "page": page, "per_page": per_page}

    @router.get(f"{prefix}/api/requests/{{req_id}}", include_in_schema=False)
    async def request_detail(req_id: str, user=Depends(_active_user)):
        v, _ = await _settings()
        rec = await _get(req_id)
        rec = (await _with_current_provider([rec], v))[0] if rec else None
        if rec is None or (rec["user_id"] != user.id and not await _can_decide(user, rec, v)):
            raise HTTPException(status_code=404, detail="Antrag nicht gefunden.")
        names = await _audience_names()
        users = await _users_map({rec["user_id"], rec.get("decided_by")})
        out = _public(rec, names, users, with_content=True)
        p = rec.get("payload") or {}
        if rec["kind"] == "share" and p.get("mode") == "copy" and p.get("snapshot"):
            try:
                pub = await _release_of(rec["target_id"])
            except LookupError as e:
                pub, out["release_error"] = None, str(e)
            out["release"] = {
                "published_id": p.get("published_id"),
                "exists": pub is not None,
                "version": _release_meta(pub).get("version") if pub else None,
                "audience_now": [{"type": t, "id": i, "name": names.get((t, i), i)}
                                 for t, i, _ in _grant_tuples(pub.access_grants)] if pub else [],
                "changes": _changes(_snapshot(pub) if pub else None, p["snapshot"]),
            }
        return out

    @router.post(f"{prefix}/api/tools/analyze", include_in_schema=False)
    async def analyze(request: Request, body: AnalyzeBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        await _rate_limit(request, user, "analyze", v)
        if len(body.content.encode()) > int(v["tool_max_kb"]) * 1024:
            raise HTTPException(status_code=413, detail=f"Code größer als {v['tool_max_kb']} KB.")
        return await _run_analysis(_analyze_tool, body.content)

    @router.post(f"{prefix}/api/skills/analyze", include_in_schema=False)
    async def analyze_skill(request: Request, body: SkillAnalyzeBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        await _rate_limit(request, user, "analyze", v)
        files, _meta = await _skill_files_for(user, body.source_skill_id, body.content, v)
        return await _run_analysis(_analyze_skill, files, v)

    @router.post(f"{prefix}/api/requests", include_in_schema=False)
    async def create(request: Request, body: RequestBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        await _rate_limit(request, user, "write", v)
        if not _kind_enabled(body.kind, v):
            raise HTTPException(status_code=403, detail="Diese Antragsart ist deaktiviert.")
        if not body.justification.strip():
            raise HTTPException(status_code=400, detail="Begründung fehlt.")
        common = dict(description=body.description, justification=body.justification,
                      audience=body.audience, source="portal", v=v)

        if body.kind == "knowledge":
            rec = await _create_request(user, kind="knowledge", name=body.name, **common)

        elif body.kind == "share":
            if not body.target_type or not body.target_id:
                raise HTTPException(status_code=400, detail="Modell oder Skill fehlt.")
            if body.target_type not in _share_types(v):
                raise HTTPException(status_code=403, detail=f"{TARGET_LABEL[body.target_type]}s werden nicht per Freigabe-Antrag geteilt."
                                    + (" Bitte „Skill einreichen“ nutzen." if body.target_type == "skill" else ""))
            item = await _get_item(body.target_type, body.target_id)
            if item is None or item.user_id != user.id:
                raise HTTPException(status_code=404, detail="Nur eigene Modelle und Skills können freigegeben werden.")
            if not body.audience:
                raise HTTPException(status_code=400, detail="Bitte mindestens eine Gruppe oder ein Team wählen.")
            share_payload = None
            if body.target_type == "model" and v.get("share_mode", "copy") == "copy":
                try:  # ID der Kopie darf nicht fremd belegt sein
                    await _release_of(item.id)
                except LookupError as e:
                    raise HTTPException(status_code=409, detail=str(e))
                snap = _snapshot(item)
                share_payload = {"mode": "copy", "published_id": _release_id(item.id), "snapshot": snap,
                                 "snapshot_sha256": _snapshot_sha(snap)}
            rec = await _create_request(
                user, kind="share", name=item.name, target_type=body.target_type, target_id=item.id,
                payload=share_payload,
                conflicts=[((T.c.kind == "share", T.c.target_type == body.target_type, T.c.target_id == item.id,
                             T.c.status.in_(LIMIT_STATES)), "Für dieses Objekt läuft bereits ein Freigabe-Antrag.")],
                **common)

        elif body.kind == "connector":
            rec = await _submit_connector(user, body.connector_key or "", body.audience, description=body.description,
                                          justification=body.justification, source="portal", v=v)

        elif body.kind == "skill":
            from open_webui.models.skills import Skills

            skill_id = _check_skill_id(body.skill_id)
            files, meta = await _skill_files_for(user, body.source_skill_id, body.content, v)
            analysis = await _run_analysis(_analyze_skill, files, v)
            if not analysis["ok"]:
                raise HTTPException(status_code=400, detail=f"Skill nicht einreichbar: {analysis['error']}")
            fm = analysis["frontmatter"]
            name = (body.name or fm.get("name") or skill_id).strip()
            if await Skills.get_skill_by_id(skill_id) is not None:
                raise HTTPException(status_code=409, detail="Diese Skill-ID ist bereits vergeben.")
            if await Skills.get_skill_by_name(name) is not None:
                raise HTTPException(status_code=409, detail="Ein Skill mit diesem Namen existiert bereits.")
            common["description"] = body.description or fm.get("description", "")
            rec = await _create_request(
                user, kind="skill", name=name, target_type="skill", target_id=skill_id,
                payload={"files": files, "analysis": analysis, **(meta or {})},
                conflicts=[((T.c.kind == "skill", T.c.target_id == skill_id, T.c.status.in_(LIMIT_STATES)),
                            "Für diese Skill-ID läuft bereits eine Einreichung.")],
                **common)

        else:  # tool: nur Einreichung, die ID ist ein Vorschlag (auch für ein vorhandenes Tool)
            tool_id = _check_tool_id(body.tool_id)
            content = body.content or ""
            if len(content.encode()) > int(v["tool_max_kb"]) * 1024:
                raise HTTPException(status_code=413, detail=f"Code größer als {v['tool_max_kb']} KB.")
            analysis = await _run_analysis(_analyze_tool, content)
            if not analysis["ok"]:
                raise HTTPException(status_code=400, detail=f"Code nicht einreichbar: {analysis['error']}")
            rec = await _create_request(
                user, kind="tool", name=body.name or tool_id, target_type="tool", target_id=tool_id,
                payload={"content": content, "analysis": analysis},
                conflicts=[((T.c.kind == "tool", T.c.target_id == tool_id, T.c.status.in_(LIMIT_STATES)),
                            "Für diese Tool-ID läuft bereits eine Einreichung.")],
                **common)
        return {"ok": True, "id": rec["id"]}

    async def _load_for_decision(req_id: str, user, v: dict) -> dict:
        rec = await _get(req_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Antrag nicht gefunden.")
        rec = (await _with_current_provider([rec], v))[0]  # Katalog: aktuelle Anbietergruppe entscheidet (S02)
        if not await _can_decide(user, rec, v):
            raise HTTPException(status_code=403, detail="Keine Berechtigung für diese Antragsart.")
        return rec

    @router.post(f"{prefix}/api/requests/{{req_id}}/approve", include_in_schema=False)
    async def approve(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        rec = await _load_for_decision(req_id, user, v)
        done = await _approve(request, user, rec, body.comment, body.audience, v, confirm=body.confirm)
        return {"ok": True, "knowledge_id": done.get("knowledge_id"), "target_id": done.get("target_id")}

    @router.post(f"{prefix}/api/requests/{{req_id}}/reject", include_in_schema=False)
    async def reject(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        rec = await _load_for_decision(req_id, user, v)
        await _reject(user, rec, body.comment, v)
        return {"ok": True}

    @router.post(f"{prefix}/api/requests/{{req_id}}/withdraw", include_in_schema=False)
    async def withdraw(request: Request, req_id: str, user=Depends(_active_user)):
        _require_write_auth(request)
        rec = await _get(req_id)
        if rec is None or rec["user_id"] != user.id:
            raise HTTPException(status_code=404)
        done = await _transition(req_id, OPEN_STATES, {"status": "withdrawn", "decided_at": _now()})
        if done is None:
            raise HTTPException(status_code=409, detail="Antrag ist nicht mehr offen.")
        _audit("withdrawn", done, user)
        return {"ok": True}


# ===========================================================================
# src/wss/web/api_admin.py
# ===========================================================================
# Admin-Endpunkte: Status, Policy-Check, Zuständigkeiten, Wartung.

# from fastapi import Depends, HTTPException, Request
from sqlalchemy import insert

# from open_webui.internal.db import get_async_db_context
# from open_webui.models.groups import Groups

# from ..core import _STATE, _now
# from ..db import T, T_RESP, _count
# from ..settings import _kind_enabled, _settings
# from ..access import _audience_names, _responsibilities
# from ..security import _audit, _require_write_auth
# from ..connectors import _catalog
# from ..ops.policy import _policy_check
# from ..ops.maintenance import _maintenance_once
# from ..ops.health import _health
# from .schemas import ResponsibilityBody
# from .common import _active_user


def _routes_admin(router, prefix: str) -> None:
    """Admin: Status, Policy-Check, Zuständigkeiten, Wartung."""
    @router.get(f"{prefix}/api/admin/status", include_in_schema=False)
    async def admin_status(user=Depends(_active_user)):
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        _, body = await _health()
        return {**body, "valves_error": _STATE["valves_error"], "prefix_error": _STATE["prefix_error"],
                "unique_indexes": _STATE["unique_indexes"],
                "policy": _STATE["policy"],
                "approving": await _count(T.c.status == "approving"),
                "schema_error": _STATE["schema_error"], "maintenance": _STATE["maintenance"],
                "sidebar": _STATE["sidebar"],
                "share_mode": v.get("share_mode"), "retention_days": v.get("retention_days"),
                "share_drift_action": v.get("share_drift_action")}

    @router.post(f"{prefix}/api/admin/policy-check", include_in_schema=False)
    async def admin_policy_check(request: Request, user=Depends(_active_user)):
        _require_write_auth(request)
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        return await _policy_check(v, notify=False)

    # ---- Zuständigkeiten (Admins) ----
    @router.get(f"{prefix}/api/admin/responsibilities", include_in_schema=False)
    async def responsibilities(user=Depends(_active_user)):
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        resp = await _responsibilities()
        groups = sorted(((g.id, g.name) for g in await Groups.get_all_groups()), key=lambda x: x[1].lower())
        out = {"options": [{"id": i, "name": n} for i, n in groups],
               "groups": [{"id": i, "name": n, "approver_group_id": resp.get(("group", i))} for i, n in groups],
               "connectors": []}
        if _kind_enabled("connector", v):
            out["connectors"] = [{"key": c["key"], "name": c["name"], "approver_group_id": resp.get(("connector", c["key"]))}
                                 for c in await _catalog(user, v)]
        return out

    @router.put(f"{prefix}/api/admin/responsibilities", include_in_schema=False)
    async def set_responsibility(request: Request, body: ResponsibilityBody, user=Depends(_active_user)):
        _require_write_auth(request)
        if user.role != "admin":
            raise HTTPException(status_code=403)
        names = await _audience_names()
        if body.approver_group_id and ("group", body.approver_group_id) not in names:
            raise HTTPException(status_code=404, detail="Approver-Gruppe nicht gefunden.")
        if body.scope_type == "group" and ("group", body.scope_id) not in names:
            raise HTTPException(status_code=404, detail="Zielgruppe nicht gefunden.")
        async with get_async_db_context() as db:
            await db.execute(T_RESP.delete().where(T_RESP.c.scope_type == body.scope_type, T_RESP.c.scope_id == body.scope_id))
            if body.approver_group_id:
                await db.execute(insert(T_RESP).values(scope_type=body.scope_type, scope_id=body.scope_id,
                                                       approver_group_id=body.approver_group_id,
                                                       updated_by=user.id, updated_at=_now()))
            await db.commit()
        _STATE["resp"] = {}
        _audit("responsibility", {"kind": body.scope_type, "target_id": body.scope_id,
                                  "name": body.approver_group_id or "(zentral)"}, user)
        return {"ok": True}

    @router.post(f"{prefix}/api/admin/maintenance", include_in_schema=False)
    async def admin_maintenance(request: Request, user=Depends(_active_user)):
        _require_write_auth(request)
        if user.role != "admin":
            raise HTTPException(status_code=403)
        v, _ = await _settings()
        return await _maintenance_once(v, hourly=True)


# ===========================================================================
# src/wss/web/api_recert.py
# ===========================================================================
# Rezertifizierung: Liste und Entziehen von Konnektor-Zugriffen.

# from fastapi import Depends, HTTPException, Request

# from ..db import _get
# from ..settings import _settings
# from ..security import _require_write_auth
# from ..recert import _recert_list, _recert_revoke, _recert_scope
# from .schemas import DecisionBody
# from .common import _active_user


def _routes_recert(router, prefix: str) -> None:
    """Rezertifizierung von Konnektor-Zugriffen."""
    # ---- Rezertifizierung (Datenverantwortliche, Admins) ----
    @router.get(f"{prefix}/api/recert", include_in_schema=False)
    async def recert_list(user=Depends(_active_user)):
        return {"items": await _recert_list(user)}

    @router.post(f"{prefix}/api/recert/{{req_id}}/revoke", include_in_schema=False)
    async def recert_revoke(request: Request, req_id: str, body: DecisionBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, _ = await _settings()
        rec = await _get(req_id)
        if rec is None or rec["kind"] != "connector":
            raise HTTPException(status_code=404, detail="Zugriff nicht gefunden.")
        scope = await _recert_scope(user)
        if scope is not None and rec["target_id"] not in scope:
            raise HTTPException(status_code=403, detail="Nur Datenverantwortliche des Konnektors und Admins.")
        await _recert_revoke(request, user, rec, body.comment, v)
        return {"ok": True}


# ===========================================================================
# src/wss/web/api_catalog.py
# ===========================================================================
# Katalog (ab 2.0): Suche, Details und Hinzufügen für alle; Pflege für Admins und die Anbietergruppe.

from fastapi import Depends, HTTPException, Query, Request

# from ..core import _STATE, ITEM_EFFECT, ITEM_LABEL, ITEM_TYPES, LIMIT_STATES
# from ..db import T
# from ..settings import _kind_enabled, _settings
# from ..access import _access_reviewers, _admin_user_ids, _audience_names, _member_ids, _user_audiences
# from ..security import _audit, _rate_limit, _require_write_auth
# from ..connectors import _conn_metas
# from ..notify import _inbox
# from ..submit import _create_request, _submit_connector
# from ..catalog import (
#     _baseline, _can_maintain, _candidates, _cat_delete, _cat_get, _cat_insert, _cat_list, _cat_update, _check_entry,
#     _eligible, _entry_public, _is_provider, _matches, _object, _object_details, _open_access_requests,
#     _outside_visibility, _provider_ctx, _provider_of, _states, _trust_issue, _visible,
# )
# from .schemas import CatalogEntryBody, InstallBody
# from .common import _active_user

REVIEW_PENDING = "Der Eintrag wird gerade neu geprüft. Hinzufügen ist bis dahin nicht möglich."


async def _catalog_on() -> dict:
    v, _ = await _settings()
    if not _kind_enabled("access", v):
        raise HTTPException(status_code=403, detail="Der Katalog ist deaktiviert.")
    return v


def _clean_tags(tags) -> list[str]:
    out: list[str] = []
    for t in tags or []:
        t = " ".join(str(t).split())[:30]
        if t and t.lower() not in {x.lower() for x in out}:
            out.append(t)
    return out[:10]


def _clean_entry(body: CatalogEntryBody, pctx: dict, names: dict) -> dict:
    """Felder eines Eintrags prüfen. Anbieter wählen eine eigene Anbietergruppe, Admins eine der
    Anbietergruppen oder keine (dann entscheidet die zentrale Freigabe)."""
    title = " ".join(body.title.split())
    if not title:
        raise HTTPException(status_code=400, detail="Titel fehlt.")
    pg = body.provider_group_id.strip() or None
    if pctx["admin"]:
        if pg and pg not in pctx["providers"]:
            raise HTTPException(status_code=400, detail="Die Anbietergruppe steht nicht in catalog_provider_group_ids.")
    elif pg not in pctx["groups"]:
        raise HTTPException(status_code=403, detail="Bitte eine eigene Anbietergruppe wählen.")
    vis = [x.strip() for x in body.visibility if x.strip()]
    if "*" in vis:
        vis = ["*"]
    else:
        unknown = [g for g in vis if ("group", g) not in names]
        if unknown:
            raise HTTPException(status_code=400, detail=f"Unbekannte Gruppe: {', '.join(unknown[:5])}.")
        vis = list(dict.fromkeys(vis))
    return {"title": title, "summary": " ".join(body.summary.split()), "description": body.description.strip(),
            "category": " ".join(body.category.split()), "tags": _clean_tags(body.tags), "provider_group_id": pg,
            "visibility": vis, "version": body.version.strip(), "status": body.status}


def _cat_audit(rec: dict) -> dict:
    return {"kind": "catalog", "id": rec["id"], "name": rec.get("title"), "target_type": rec.get("item_type"),
            "target_id": rec.get("object_id"), "status": rec.get("status")}


def _routes_catalog(router, prefix: str) -> None:
    """Katalog: Suche, Details, Hinzufügen; Pflege unter /api/admin/catalog."""
    @router.get(f"{prefix}/api/catalog", include_in_schema=False)
    async def catalog_search(q: str = "", item_type: str = Query("", alias="type"), category: str = "",
                             page: int = 1, per_page: int = 24, user=Depends(_active_user)):
        v = await _catalog_on()
        member = await _member_ids(user)
        visible = [e for e in await _cat_list() if _visible(e, member)]
        hits = [e for e in visible if _matches(e, q[:200], item_type, category)]
        page, per_page = max(1, page), min(max(1, per_page), 100)
        rows = hits[(page - 1) * per_page: page * per_page]
        states = await _states(user, rows, member)
        names = await _audience_names()
        counts = {t: sum(1 for e in visible if e["item_type"] == t) for t in ITEM_TYPES}
        return {"items": [_entry_public(e, names, state=states[e["id"]]) for e in rows], "total": len(hits),
                "page": page, "per_page": per_page,
                "categories": sorted({e["category"] for e in visible if e["category"]}, key=str.lower),
                "types": [{"id": t, "label": ITEM_LABEL[t], "count": n} for t, n in counts.items() if n],
                "connector_requests": _kind_enabled("connector", v)}

    @router.get(f"{prefix}/api/catalog/{{entry_id}}", include_in_schema=False)
    async def catalog_detail(entry_id: str, user=Depends(_active_user)):
        v = await _catalog_on()
        pctx = await _provider_ctx(user, v)
        e = await _cat_get(entry_id)
        if e is None or not (_visible(e, pctx["member"]) or _can_maintain(pctx, e)):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        obj = await _object(e["item_type"], e["object_id"])
        review = await _check_entry(e, v, obj) if e["status"] == "published" else e.get("review_reason")  # S03
        names = await _audience_names()
        out = _entry_public(e, names, state=(await _states(user, [e], pctx["member"]))[e["id"]], full=True)
        out["object"] = await _object_details(user, e["item_type"], e["object_id"], obj, v)
        out["effect"] = f"„{e['title']}“ {ITEM_EFFECT.get(e['item_type'], 'ist nutzbar')}."
        reason = None
        if e["status"] != "published":
            reason = "Der Eintrag ist nicht veröffentlicht."
        elif obj is None:
            reason = "Das Objekt existiert nicht mehr."
        elif review:
            reason = REVIEW_PENDING
        elif e["item_type"] == "connector":
            if not _kind_enabled("connector", v):
                reason = "Zugriffsanträge auf Konnektoren sind deaktiviert."
            elif not out["object"].get("requestable", True):
                reason = out["object"].get("not_requestable_reason")
        # Zielgruppen nur innerhalb der Sichtbarkeit (S01), Konnektoren nur Gruppen
        auds = [a for a in await _user_audiences(user) if not _outside_visibility(e, [a])
                and (e["item_type"] != "connector" or a["type"] == "group")]
        out["install"] = {"possible": reason is None, "reason": reason, "groups_only": e["item_type"] == "connector",
                          "audiences": auds, "groups_limited": "*" not in (e.get("visibility") or [])}
        out["can_maintain"] = _can_maintain(pctx, e)
        if out["can_maintain"]:
            out.update({k: x for k, x in _entry_public(e, names, maint=True).items() if k not in out})
            out["review_reason"] = review
        return out

    @router.post(f"{prefix}/api/catalog/{{entry_id}}/install", include_in_schema=False)
    async def catalog_install(request: Request, entry_id: str, body: InstallBody, user=Depends(_active_user)):
        # Phase 1: Hinzufügen ist immer ein Antrag. Er geht an die Anbietergruppe des Eintrags,
        # bei Konnektoren an die Zuständigen wie im Reiter Konnektoren.
        _require_write_auth(request)
        v = await _catalog_on()
        await _rate_limit(request, user, "write", v)
        member = await _member_ids(user)
        e = await _cat_get(entry_id)
        if e is None or not _visible(e, member):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        if not body.justification.strip():
            raise HTTPException(status_code=400, detail="Begründung fehlt.")
        desc = f"Aus dem Katalog: {e['title']}" + (f", Version {e['version']}" if e.get("version") else "")
        if await _check_entry(e, v):  # geprüfter Stand (S03), markiert den Eintrag bei einer Abweichung
            raise HTTPException(status_code=409, detail=REVIEW_PENDING)
        if _outside_visibility(e, body.audience):  # S01: nur Zielgruppen, die den Eintrag sehen dürfen
            raise HTTPException(status_code=400, detail="Nur Gruppen, die den Eintrag sehen dürfen. Teams nur bei Einträgen, "
                                                        "die für alle sichtbar sind.")
        if e["item_type"] == "connector":
            if not _kind_enabled("connector", v):
                raise HTTPException(status_code=403, detail="Zugriffsanträge auf Konnektoren sind deaktiviert.")
            rec = await _submit_connector(user, e["object_id"], body.audience, description=desc,
                                          justification=body.justification, source="catalog", v=v,
                                          extra={"catalog_id": e["id"]})  # S04: Katalogbedingungen bei der Freigabe
            return {"ok": True, "id": rec["id"], "kind": "connector"}
        personal = not body.audience
        if personal:
            if (await _states(user, [e], member))[e["id"]] == "added":
                raise HTTPException(status_code=409, detail="Sie haben bereits Zugriff.")
        else:
            own = {(a["type"], a["id"]) for a in await _user_audiences(user)}
            if any((a.type, a.id) not in own for a in body.audience):
                raise HTTPException(status_code=400, detail="Nur eigene Gruppen und Teams können gewählt werden.")
        rec = await _create_request(
            user, kind="access", name=e["title"], description=desc, justification=body.justification,
            audience=body.audience, source="catalog", v=v, target_type=e["item_type"], target_id=e["id"],
            payload={"catalog_id": e["id"], "object_id": e["object_id"], "personal": personal,
                     "provider_group_id": e.get("provider_group_id"), "version": e.get("version") or ""},
            conflicts=[((T.c.kind == "access", T.c.target_id == e["id"], T.c.user_id == user.id,
                         T.c.status.in_(LIMIT_STATES)), "Für diesen Eintrag läuft bereits ein Antrag von Ihnen.")])
        return {"ok": True, "id": rec["id"], "kind": "access"}

    # ---- Pflege: Admins alle Einträge, die Anbietergruppe ihre eigenen ----
    async def _maintainer(user) -> tuple[dict, dict]:
        v = await _catalog_on()
        pctx = await _provider_ctx(user, v)
        if not _is_provider(pctx):
            raise HTTPException(status_code=403, detail="Den Katalog pflegen Admins und die Anbietergruppe.")
        return v, pctx

    @router.get(f"{prefix}/api/admin/catalog", include_in_schema=False)
    async def catalog_admin(user=Depends(_active_user)):
        _v, pctx = await _maintainer(user)
        names = await _audience_names()
        entries = await _cat_list()
        provider_ids = pctx["providers"] if pctx["admin"] else pctx["groups"]
        return {
            "items": [_entry_public(e, names, maint=True) for e in entries if _can_maintain(pctx, e)],
            "provider_groups": sorted(({"id": g, "name": names.get(("group", g), g)} for g in provider_ids),
                                      key=lambda x: x["name"].lower()),
            "provider_required": not pctx["admin"],
            "groups": sorted(({"id": i, "name": n} for (t, i), n in names.items() if t == "group"),
                             key=lambda x: x["name"].lower()),
            "types": [{"id": t, "label": ITEM_LABEL[t]} for t in ITEM_TYPES],
            "categories": sorted({e["category"] for e in entries if e["category"]}, key=str.lower),
        }

    @router.get(f"{prefix}/api/admin/catalog/candidates", include_in_schema=False)
    async def catalog_candidates(item_type: str = Query("model", alias="type"), user=Depends(_active_user)):
        v, _pctx = await _maintainer(user)
        if item_type not in ITEM_TYPES:
            raise HTTPException(status_code=400, detail="Unbekannter Inhaltstyp.")
        return {"items": await _candidates(user, item_type, v)}

    @router.post(f"{prefix}/api/admin/catalog", include_in_schema=False)
    async def catalog_create(request: Request, body: CatalogEntryBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, pctx = await _maintainer(user)
        await _rate_limit(request, user, "write", v)
        values = _clean_entry(body, pctx, await _audience_names())
        oid = body.object_id.strip()
        obj = await _object(body.item_type, oid)
        if obj is None:
            raise HTTPException(status_code=404, detail="Objekt nicht gefunden.")
        metas = await _conn_metas() if body.item_type == "connector" else {}
        reason = await _eligible(user, body.item_type, oid, obj, v, await _admin_user_ids(), metas)
        if reason:
            raise HTTPException(status_code=403, detail=reason)
        rec = await _cat_insert({"item_type": body.item_type, "object_id": oid, "open_for": [], "review_reason": None,
                                 "baseline": _baseline(body.item_type, obj, user.id), **values}, user.id)
        _audit("catalog_publish", _cat_audit(rec), user, change="created", provider_group_id=rec["provider_group_id"],
               visibility=rec["visibility"], version=rec["version"])
        return {"ok": True, "id": rec["id"]}

    @router.put(f"{prefix}/api/admin/catalog/{{entry_id}}", include_in_schema=False)
    async def catalog_update(request: Request, entry_id: str, body: CatalogEntryBody, user=Depends(_active_user)):
        _require_write_auth(request)
        v, pctx = await _maintainer(user)
        await _rate_limit(request, user, "write", v)
        e = await _cat_get(entry_id)
        if e is None or not _can_maintain(pctx, e):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        if body.item_type != e["item_type"] or (body.object_id.strip() and body.object_id.strip() != e["object_id"]):
            raise HTTPException(status_code=400, detail="Art und Objekt eines Eintrags lassen sich nicht ändern.")
        values = _clean_entry(body, pctx, await _audience_names())
        obj = await _object(e["item_type"], e["object_id"])
        if values["status"] == "published":
            if obj is None:
                raise HTTPException(status_code=409, detail="Das Objekt existiert nicht mehr, der Eintrag kann nicht veröffentlicht werden.")
            admins = await _admin_user_ids()
            metas = await _conn_metas() if e["item_type"] == "connector" else {}
            if body.reconfirm:  # S03: erneut geprüft, nur wer das Objekt auch aufnehmen dürfte
                reason = await _eligible(user, e["item_type"], e["object_id"], obj, v, admins, metas)
                if reason:
                    raise HTTPException(status_code=403, detail=reason)
                values.update(baseline=_baseline(e["item_type"], obj, user.id), review_reason=None)
            else:
                issue = await _trust_issue(e, obj, v, admins, metas)
                if issue:
                    raise HTTPException(status_code=409, detail=f"{issue} Bitte das Objekt prüfen und mit „Objekt erneut "
                                                                 "geprüft“ speichern.")
                values["review_reason"] = None
                if not e.get("baseline"):  # angelegt mit 2.0.0-phase1: aktuellen Stand übernehmen
                    values["baseline"] = _baseline(e["item_type"], obj, user.id)
        rec = await _cat_update(entry_id, values, user.id)
        old_pg, new_pg = _provider_of(e, v), _provider_of(rec, v)
        if old_pg != new_pg:  # S02: offene Anträge liegen ab jetzt bei der neuen Zuständigkeit
            open_ = await _open_access_requests(entry_id)
            if open_:
                what = "Ein offener Antrag" if len(open_) == 1 else f"{len(open_)} offene Anträge"
                await _inbox(await _access_reviewers(new_pg, v),
                             f"{what} auf „{rec['title']}“ {'liegt' if len(open_) == 1 else 'liegen'} jetzt bei Ihnen. Prüfung unter "
                                  f"{_STATE['prefix']}#review", f"wss:catalog:{entry_id}:provider:{new_pg}:{rec['updated_at']}", v)
        _audit("catalog_publish", _cat_audit(rec), user, change="updated",
               before={k: e.get(k) for k in ("status", "visibility", "provider_group_id", "version", "review_reason")},
               reconfirmed=bool(body.reconfirm),
               provider_group_id=rec["provider_group_id"], visibility=rec["visibility"], version=rec["version"])
        return {"ok": True, "id": entry_id}

    @router.delete(f"{prefix}/api/admin/catalog/{{entry_id}}", include_in_schema=False)
    async def catalog_delete(request: Request, entry_id: str, user=Depends(_active_user)):
        # Entfernt nur den Eintrag. Erteilte Zugriffe bleiben, offene Anträge darauf lassen sich nur noch ablehnen.
        _require_write_auth(request)
        _v, pctx = await _maintainer(user)
        e = await _cat_get(entry_id)
        if e is None or not _can_maintain(pctx, e):
            raise HTTPException(status_code=404, detail="Eintrag nicht gefunden.")
        await _cat_delete(entry_id)
        _audit("catalog_delete", _cat_audit(e), user)
        return {"ok": True}


# ===========================================================================
# src/wss/web/guard.py
# ===========================================================================
# Guard auf POST /api/v1/knowledge/create, fail-closed (S04).
#
# Der Guard hängt nicht am Aktiv-Status der Function: Deaktivieren schaltet nur das Portal ab.

# from fastapi import Depends, HTTPException, Request

from open_webui.models.knowledge import KnowledgeForm
# from open_webui.utils.auth import get_verified_user

# from ..core import log
# from ..settings import _kind_enabled, _settings
# from ..access import _is_approver
# from ..submit import _create_request


def _routes_guard(router, prefix: str) -> None:
    """Guard auf den nativen Create-Endpunkt für Wissensdatenbanken."""
    # ---- Guard: nativer Create-Endpunkt für Wissensdatenbanken ----
    from open_webui.routers import knowledge as core_knowledge

    @router.post("/api/v1/knowledge/create", include_in_schema=False)
    async def guarded_create(request: Request, form_data: KnowledgeForm, user=Depends(get_verified_user)):
        # Admins immer durchlassen (unabhängig von admins_can_approve).
        if user.role == "admin":
            return await core_knowledge.create_new_knowledge(request=request, form_data=form_data, user=user)
        # Fail-closed (S04): Fehler beim Lesen von Valves oder Gruppen -> 503, kein Durchlass.
        try:
            v, active = await _settings()
            approver = await _is_approver(user, v)
        except Exception as e:
            log.error("self-service: Guard ohne Entscheidungsgrundlage, blockiere: %s", e)
            raise HTTPException(status_code=503, detail="Freigabeprüfung derzeit nicht verfügbar. Bitte später erneut versuchen.")
        # Der Guard hängt bewusst nicht am Aktiv-Status: Deaktivieren schaltet nur das Portal ab.
        # Durchlass nur, wenn der Guard per Valve aus ist, oder für Approver.
        if not v["guard_native_create"] or approver:
            return await core_knowledge.create_new_knowledge(request=request, form_data=form_data, user=user)
        if not active or not v.get("portal_enabled", True):
            raise HTTPException(status_code=403, detail="Neue Wissensdatenbanken sind derzeit gesperrt. Bitte an das Admin-Team wenden.")
        if v["guard_mode"] == "capture" and _kind_enabled("knowledge", v):
            requested = [{"type": g.get("principal_type"), "id": g.get("principal_id")}
                         for g in (form_data.access_grants or [])
                         if g.get("principal_type") in ("group", "team")]
            rec = await _create_request(
                user, kind="knowledge", name=form_data.name, description=form_data.description,
                justification="(über den nativen Dialog eingereicht)", audience=requested, source="native", v=v,
            )
            # Das native Frontend zeigt 'detail' als Toast an.
            raise HTTPException(
                status_code=403,
                detail=f"Antrag „{rec['name']}“ wurde zur Freigabe eingereicht. Status und Begründung: {prefix}",
            )
        raise HTTPException(status_code=403, detail=f"Neue Wissensdatenbanken bitte unter {prefix} beantragen.")


# ===========================================================================
# src/wss/web/mount.py
# ===========================================================================
# Routen einhängen nach dem Prune-Muster (Classic298).
#
# Alte eigene Routen entfernen (In-place-Code-Update), die neuen an Index 0 vor den
# SPA-Catch-all und den Core-Router setzen, danach prüfen, ob der Core-Handler hinter dem Guard
# noch existiert.

from fastapi import APIRouter

# from ..core import ROUTE_MARK, _STATE, log
# from .page import _routes_page
# from .api_portal import _routes_portal
# from .api_requests import _routes_requests
# from .api_admin import _routes_admin
# from .api_recert import _routes_recert
# from .api_catalog import _routes_catalog
# from .guard import _routes_guard


def _mount(app, prefix: str) -> None:
    # Eigene, veraltete Routen entfernen (In-place-Code-Update), dann neu mounten.
    app.router.routes[:] = [r for r in app.router.routes if not getattr(r, ROUTE_MARK, False)]
    router = APIRouter()
    # Die Reihenfolge der Gruppen ist ohne Bedeutung: kein Pfad überschneidet sich mit einem
    # anderen (Smoke-Test "Eigene Routen überschneiden sich nicht").
    _routes_page(router, prefix)
    _routes_portal(router, prefix)
    _routes_requests(router, prefix)
    _routes_admin(router, prefix)
    _routes_recert(router, prefix)
    _routes_catalog(router, prefix)
    _routes_guard(router, prefix)

    before = len(app.router.routes)
    app.include_router(router)
    added = app.router.routes[before:]
    del app.router.routes[before:]
    for r in added:
        setattr(r, ROUTE_MARK, True)
    # Vor alle anderen Routen: Seite vor dem SPA-Catch-all, Guard vor dem Core-Router.
    app.router.routes[0:0] = added

    # Selbsttest nach Upgrades: existiert der Core-Handler noch, den der Guard abschirmt?
    from open_webui.routers import knowledge as core_knowledge
    found = any(getattr(r, "endpoint", None) is core_knowledge.create_new_knowledge for r in _iter_routes(app.router.routes))
    _STATE["core_handler"] = found
    if not found:
        log.error("self-service: Core-Handler create_new_knowledge nicht gefunden – Guard womöglich wirkungslos, Upgrade prüfen!")


def _iter_routes(routes):
    # Neuere FastAPI-Versionen kapseln eingebundene Router (original_router).
    for r in routes:
        yield r
        sub = getattr(getattr(r, "original_router", None), "routes", None)
        if sub:
            yield from _iter_routes(sub)


# ===========================================================================
# src/wss/event.py
# ===========================================================================
# Event-Function: Valves, Start und Neu-Mounten auf jeder Replica, Reaktion auf fremde Änderungen.

# from typing import Literal, Optional

# from pydantic import BaseModel, Field

from open_webui.events import EVENTS

# from .core import KINDS, _STATE, log
# from .db import _ensure_table
# from .settings import _clean_prefix, _kind_enabled, _settings
# from .sidebar import _sidebar_sync
# from .chat import _chat_register, _chat_reset
# from .ops.drift import _check_connector_grants, _check_share_drift
# from .ops.policy import _policy_check
# from .ops.archived import _close_archived_requests
# from .ops.maintenance import _start_maintenance
# from .web.mount import _mount


async def _init(app, valves: dict, force: bool = False) -> None:
    if app is None or (_STATE["mounted"] and not force):
        return
    await _ensure_table(bool(valves.get("auto_migrate", True)))
    prefix = _clean_prefix(valves.get("route_prefix"))
    _mount(app, prefix)
    _STATE.update(mounted=True, prefix=prefix, cache={})
    _sidebar_sync((await _settings())[0], active=True)  # gespeicherte Valves; ungültige schalten den Eintrag ab
    _chat_reset()
    _chat_register(app)  # app.state.wss_chat für Filter „Konnektor-Hinweis“ und Action „Konnektor freischalten“
    _start_maintenance(app)
    log.info("self-service bereit unter %s (guard=%s/%s, arten=%s)", prefix, valves["guard_native_create"],
             valves["guard_mode"], ",".join(k for k in KINDS if _kind_enabled(k, valves)))


class Event:
    class Valves(BaseModel):
        route_prefix: str = Field(default="/self-service", description="Pfad des Portals, nur a-z, 0-9 und '-'. /kb-antrag leitet dorthin um. Änderung erfordert Neustart.")
        portal_enabled: bool = Field(default=True, description="Portal und API an. Aus = nur noch der Guard wirkt (er hängt nicht am Portal).")
        sidebar_enabled: bool = Field(default=False, description="Ab 2.0: Eintrag in der Seitenleiste von Open WebUI, öffnet das Portal als Overlay. Schreibt einen Block in static/loader.js.")
        sidebar_label: str = Field(default="Plugins", description="Beschriftung des Eintrags in der Seitenleiste, höchstens 40 Zeichen.")
        chat_links: bool = Field(default=False, description="Ab 2.0.0-phase1.2: Links aus Karten im Chat (Filter „Konnektor-Hinweis“, Tool „Plugin Discovery“) öffnen das Portal als Overlay. Schreibt dafür den Block in static/loader.js, auch ohne Eintrag in der Seitenleiste.")
        enable_access: bool = Field(default=True, description="Ab 2.0: Katalog (Reiter „Plugins“) mit Zugriffsanträgen auf geprüfte Modelle, Skills, Prompts, Wissensdatenbanken, Tools und Konnektoren.")
        catalog_provider_group_ids: str = Field(default="", description="Ab 2.0: Kommagetrennte Gruppen-IDs der Anbieter (anfangs das AI-Team). Mitglieder nehmen Objekte in den Katalog auf, pflegen die Einträge ihrer Gruppe und entscheiden Zugriffsanträge darauf.")
        enable_knowledge: bool = Field(default=True, description="Anträge auf neue Wissensdatenbanken.")
        enable_share: bool = Field(default=True, description="Freigabe-Anträge für eigene Objekte (Teilen mit Gruppen/Teams), Typen siehe share_types.")
        share_types: str = Field(default="model", description="Kommagetrennt: model, skill. Skills standardmäßig nicht, sie laufen über die Einreichung.")
        enable_tool: bool = Field(default=True, description="Tool-Einreichung: Admins prüfen und nehmen an, das AI-Team setzt selbst um. Es wird nichts installiert.")
        enable_skill: bool = Field(default=True, description="Skill-Einreichung mit Inhaltsprüfung durch Admins.")
        approver_group_ids: str = Field(default="", description="Kommagetrennte Gruppen-IDs: geben Wissensdatenbanken und Freigaben frei (und legen Wissensdatenbanken nativ an). Tools und Skills entscheiden nur Admins.")
        admins_can_approve: bool = Field(default=True, description="Admins dürfen Wissensdatenbanken und Freigaben genehmigen.")
        allow_self_approval: bool = Field(default=False, description="Aus = Vier-Augen-Prinzip, gilt für alle Antragsarten.")
        maintainer_group_id: str = Field(default="", description="Optional: Gruppe mit workspace.knowledge (ohne Sharing-Rechte), in die Antragsteller:innen bei Freigabe einer Wissensdatenbank aufgenommen werden.")
        guard_native_create: bool = Field(default=True, description="POST /api/v1/knowledge/create für Nicht-Approver abfangen. Wirkt auch bei deaktivierter Function (fail-closed); zum Abbau erst hier ausschalten.")
        guard_mode: Literal["capture", "block"] = Field(default="capture", description="capture = nativen Dialog als Antrag übernehmen; block = auf das Portal verweisen.")
        max_open_requests_per_user: int = Field(default=3, description="Max. offene Anträge pro Person (alle Arten zusammen).")
        tool_max_kb: int = Field(default=256, description="Maximale Größe eingereichten Tool-Codes in KB.")
        skill_max_kb: int = Field(default=1024, description="Maximale Gesamtgröße eines eingereichten Skills (alle Dateien) in KB.")
        enable_connector: bool = Field(default=True, description="Konnektor-Katalog und Zugriffsanträge (MCP/OpenAPI-Tool-Server)")
        connector_reviewers: Literal["admins", "approvers"] = Field(
            default="admins",
            description="Wer Konnektor-Zugriffe entscheidet: admins (Standard) oder die Approver-Gruppen",
        )
        author_group_ids: str = Field(default="", description="Kommagetrennte Gruppen-IDs, die eigene Modelle und Skills bauen dürfen (für den Compliance-Check).")
        share_drift_action: Literal["revoke", "notify"] = Field(default="revoke", description="Geteiltes Modell/Skill nach der Freigabe geändert: revoke = Freigabe entziehen, notify = nur melden.")
        policy_check: bool = Field(default=True, description="Standardrechte und Gruppen stündlich und bei Änderungen gegen die Rechte-Policy prüfen.")
        policy_exempt_permissions: str = Field(default="", description="Ab 2.1.1: Kommagetrennte Rechte, die der Compliance-Check nicht meldet, weil sie bewusst freigegeben sind. Nur für features.tether, sharing.canvas, sharing.public_canvas, sharing.artifacts und sharing.public_artifacts.")
        skill_allowed_extensions: str = Field(default=".md,.txt,.py,.json,.yaml,.yml,.csv", description="Erlaubte Dateiendungen in Skills, kommagetrennt.")
        skill_allow_binary: bool = Field(default=False, description="Binärdateien in Skills zulassen (Inhalt nicht prüfbar).")
        skill_max_files: int = Field(default=50, ge=1, description="Maximale Anzahl Dateien je Skill.")
        rate_limit_per_minute: int = Field(default=30, ge=0, description="Prüf- und Antragsaufrufe je Person und Minute, 0 = aus. Über Redis replica-übergreifend.")
        catalog_group_names: Literal["all", "members"] = Field(default="all", description="Konnektor-Katalog: Gruppennamen allen zeigen oder nur Mitgliedern (sonst nur die Anzahl).")
        share_mode: Literal["copy", "grant"] = Field(default="copy", description="Modelle teilen: copy = geprüfte Kopie (Owner = publisher_user_id), Original bleibt privat; grant = Original freigeben (bis 0.7).")
        publisher_user_id: str = Field(default="", description="Owner der veröffentlichten Modellkopien (z. B. ein Service-Konto). Leer = freigebende Person.")
        retention_days: int = Field(default=0, ge=0, description="Inhalte entschiedener Anträge (Code, Dateien, Begründung) nach N Tagen löschen, 0 = nie. Hash und Entscheidung bleiben.")
        recertify_days: int = Field(default=0, ge=0, description="Datenverantwortliche alle N Tage an aktive Konnektor-Zugriffe erinnern, 0 = aus.")
        auto_migrate: bool = Field(default=True, description="Tabellen und Indizes beim Start selbst anlegen. Aus = sql/ vorab einspielen, die Function prüft nur.")
        notify_inbox: bool = Field(default=True, description="Inbox-Benachrichtigungen an Prüfende und Antragsteller:innen (benötigt aktivierte Notifications in Open WebUI).")

    def __init__(self):
        self.valves = self.Valves()

    async def event(self, event: dict, __event_name__: str = None, __app__=None, __id__: str = None, **kwargs):
        name = __event_name__ or ""
        if __id__:
            _STATE["function_id"] = __id__
        subject_id = ((event or {}).get("subject") or {}).get("id")
        own = subject_id == __id__
        valves = self.valves.model_dump()

        if name == "system.startup.completed":  # feuert auf jeder Replica
            await _init(__app__, valves)
            return
        if own and name in (EVENTS.FUNCTION_ENABLING.name, EVENTS.FUNCTION_VALVES_UPDATED.name, EVENTS.FUNCTION_UPDATED.name):
            _STATE["cache"] = {}
            await _init(__app__, valves, force=True)
            return
        if own and name == EVENTS.FUNCTION_DISABLING.name:
            _STATE["cache"] = {}
            _sidebar_sync(valves, active=False)  # andere Replicas: das Skript blendet den Eintrag aus, die Wartung räumt auf
            return
        if not _STATE["mounted"]:  # Code-Update ohne Neustart
            await _init(__app__, valves)
        await _on_event(name, subject_id)


async def _on_event(name: str, subject_id: Optional[str]) -> None:
    """Fremde Änderungen sofort prüfen. Events kommen ohne Wiederholung, der stündliche Abgleich fängt Lücken."""
    # Namen aus dem Katalog von Open WebUI 0.14.3, Umbenennungen fallen im Integrationstest auf
    model_upd, skill_upd = EVENTS.MODEL_UPDATED.name, EVENTS.SKILL_UPDATED.name
    servers_upd = EVENTS.CONFIG_TOOL_SERVERS_UPDATED.name
    policy_events = {EVENTS.USER_PERMISSIONS_UPDATED.name, EVENTS.GROUP_UPDATED.name, EVENTS.GROUP_CREATED.name}
    user_archived = EVENTS.USER_ARCHIVED.name
    if name == servers_upd:  # Chat-Hinweis: Verbindungen geändert, Index sofort neu aufbauen
        _chat_reset()
    if name not in {model_upd, skill_upd, servers_upd, user_archived} | policy_events:
        return
    try:
        v, active = await _settings()
        if not active:
            return
        if name in (model_upd, skill_upd) and subject_id:
            await _check_share_drift("model" if name == model_upd else "skill", subject_id, v)
        elif name == servers_upd and _kind_enabled("connector", v):
            await _check_connector_grants(v)
        elif name in policy_events and v.get("policy_check", True):
            await _policy_check(v)
        elif name == user_archived and subject_id:
            await _close_archived_requests(subject_id)
    except Exception as e:
        log.warning("self-service: Prüfung nach %s fehlgeschlagen: %s", name, e)


# ===========================================================================
# Seite aus ui/index.html, ui/style.css und ui/app.js (inline, keine externen
# Ressourcen, air-gapped tauglich). Quellen bearbeiten, dann tools/build.py ausführen.
# ===========================================================================
_PAGE_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Self-Service</title>
<style>
@font-face{font-family:Inter;src:url(/assets/fonts/Inter-Variable.ttf);font-display:swap}
@font-face{font-family:Vazirmatn;src:url(/assets/fonts/Vazirmatn-Variable.ttf);font-display:swap}
:root{color-scheme:light dark;--font:var(--app-font-family,-apple-system),BlinkMacSystemFont,"Inter","Vazirmatn",ui-sans-serif,system-ui,"Segoe UI",Roboto,Ubuntu,Cantarell,"Noto Sans",sans-serif,"Helvetica Neue",Arial,"Apple Color Emoji","Segoe UI Emoji","Segoe UI Symbol","Noto Color Emoji";--mono:ui-monospace,SFMono-Regular,Menlo,Monaco,Consolas,"Liberation Mono","Courier New",monospace;--bg:#fff;--fg:#111;--mut:#666;--card:#f6f6f7;--bd:#ddd;--acc:#2563eb;--ok:#15803d;--err:#b91c1c;--warn:#b45309}
@media (prefers-color-scheme:dark){:root:not(.light){color-scheme:dark;--bg:#111;--fg:#eee;--mut:#9a9a9a;--card:#1b1b1d;--bd:#333;--warn:#f59e0b}}
:root.dark{color-scheme:dark;--bg:#111;--fg:#eee;--mut:#9a9a9a;--card:#1b1b1d;--bd:#333;--warn:#f59e0b}
:root.light{color-scheme:light}
body{margin:0;font-family:var(--font);font-size:calc(14px * var(--app-text-scale,1));line-height:1.5;font-variant-ligatures:no-contextual;background:var(--bg);color:var(--fg)}
main{max-width:1040px;margin:0 auto;padding:24px}
h1{margin:8px 0 4px}h2{margin:0 0 8px;font-size:17px}
nav{display:flex;flex-wrap:wrap;gap:6px;margin:16px 0}
nav button{background:transparent;color:var(--fg);border:1px solid var(--bd)}
nav button.on{background:var(--acc);color:#fff;border-color:var(--acc)}
section{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px 18px;margin:12px 0}
label{display:block;margin:10px 0 4px;font-weight:600}
input[type=text],textarea,select{width:100%;box-sizing:border-box;padding:8px;border:1px solid var(--bd);border-radius:6px;background:var(--bg);color:var(--fg);font:inherit}
textarea{min-height:64px}textarea.code{min-height:280px;font:12px/1.45 var(--mono);white-space:pre}
button{padding:6px 12px;border:0;border-radius:6px;background:var(--acc);color:#fff;font:inherit;cursor:pointer}
button.sec{background:transparent;color:var(--fg);border:1px solid var(--bd)}button.danger{background:var(--err)}
button:disabled{opacity:.5;cursor:default}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--bd);vertical-align:top}
.muted{color:var(--mut)}.small{font-size:12px}
.st-approved{color:var(--ok);font-weight:600}.st-rejected,.st-failed,.st-revoked{color:var(--err);font-weight:600}.st-revoking{color:var(--warn);font-weight:600}
.hash{font:11px var(--mono);word-break:break-all}
.tbl{overflow-x:auto;max-width:100%}
.badge{display:inline-block;padding:1px 8px;border-radius:999px;border:1px solid var(--bd);font-size:12px;margin-right:6px}
.groups label{display:inline-flex;gap:6px;font-weight:400;margin-right:14px}
.warn{color:var(--warn)}.err{color:var(--err)}.ok{color:var(--ok)}
pre.diff .add{color:var(--ok)}pre.diff .del{color:var(--err)}
pre.code{max-height:420px;overflow:auto;background:var(--bg);border:1px solid var(--bd);border-radius:6px;padding:8px;font:12px/1.45 var(--mono)}
.card{border:1px solid var(--bd);border-radius:8px;padding:12px;margin:10px 0;background:var(--bg)}
.row{display:flex;gap:12px;flex-wrap:wrap}.row>div{flex:1;min-width:220px}
#msg{min-height:1.5em;margin:8px 0}
.chip{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;margin-left:8px;border:1px solid currentColor}
dl.kv{display:grid;grid-template-columns:max-content 1fr;gap:2px 12px;margin:8px 0}dl.kv dt{color:var(--mut)}dl.kv dd{margin:0}
.toolbar{display:flex;gap:12px;flex-wrap:wrap;align-items:center}.toolbar input[type=text]{flex:1;min-width:200px}
.toolbar label{display:inline-flex;gap:6px;font-weight:400;margin:0}
details.req{margin-top:8px}details.req summary{cursor:pointer;color:var(--acc)}
.embedded .back{display:none}.embedded main{padding-top:8px}
.toolbar select{width:auto;min-width:160px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:12px;margin-top:12px}
button.tile{display:flex;flex-direction:column;align-items:flex-start;gap:6px;text-align:left;background:var(--bg);color:var(--fg);border:1px solid var(--bd);border-radius:10px;padding:12px 14px}
button.tile:hover,button.tile:focus-visible{border-color:var(--acc)}
button.tile strong{font-size:15px}button.tile .sum{font-size:13px}
.tile-top{display:flex;justify-content:space-between;align-items:center;width:100%}.tile-top .chip,.tile-top .badge{margin:0}
.chip.muted{color:var(--mut)}
.md p{margin:6px 0}.md ul{margin:6px 0;padding-left:20px}.md h3{font-size:15px;margin:12px 0 4px}
#pl-detail h2{margin:12px 0 6px}
</style></head><body><main>
<p class="back"><a href="/">&larr; zur&uuml;ck zu Open WebUI</a></p>
<h1>Self-Service</h1>
<p class="muted">Katalog gepr&uuml;fter Inhalte, Antr&auml;ge auf Wissensdatenbanken, Freigaben f&uuml;r eigene Modelle, Tool- und Skill-Einreichungen sowie Zugriff auf Konnektoren. Jeder Antrag wird gepr&uuml;ft, bevor er wirksam wird.</p>
<nav id="tabs"></nav>
<div id="msg"></div>

<section data-tab="plugins" hidden><h2 id="pl-title">Plugins</h2>
<div id="pl-browse">
<p class="muted small">Gepr&uuml;fte Modelle, Skills, Prompt-Vorlagen, Wissensdatenbanken, Tools und Konnektoren. Hinzuf&uuml;gen gibt Ihnen Lesezugriff, sobald die Anbieter zustimmen. Installiert oder kopiert wird nichts.</p>
<div class="toolbar"><input type="text" id="pl-q" placeholder="Suchen (Titel, Beschreibung, Schlagwort)" aria-label="Katalog durchsuchen">
<select id="pl-type" aria-label="Art"><option value="">Alle Arten</option></select>
<select id="pl-cat" aria-label="Kategorie"><option value="">Alle Kategorien</option></select></div>
<div id="pl-list" class="tiles"></div></div>
<div id="pl-detail" hidden></div></section>
<section data-tab="catalog" hidden><h2>Katalog pflegen</h2>
<p class="muted small">Ein Eintrag verweist auf ein gepr&uuml;ftes Objekt in Open WebUI: Modelle, Skills und Tools von Admins oder dem Ver&ouml;ffentlichungskonto, eigene Prompt-Vorlagen und Wissensdatenbanken, Konnektoren mit Katalogangaben. Antr&auml;ge auf einen Eintrag entscheidet seine Anbietergruppe.</p>
<p><button type="button" id="ct-new">Neuer Eintrag</button></p>
<form id="f-cat" class="card" hidden>
<h2 id="ct-head">Neuer Eintrag</h2>
<div class="row"><div><label for="ct-type">Art *</label><select id="ct-type"></select></div>
<div><label for="ct-object">Objekt *</label><select id="ct-object"></select></div></div>
<div class="row"><div><label for="ct-name">Titel *</label><input id="ct-name" type="text" maxlength="120" required></div>
<div><label for="ct-version">Version</label><input id="ct-version" type="text" maxlength="30" placeholder="z. B. 1.0"></div></div>
<label for="ct-summary">Kurzbeschreibung (ein Satz f&uuml;r Liste und Suche)</label><input id="ct-summary" type="text" maxlength="300">
<label for="ct-desc">Beschreibung (Abs&auml;tze, Listen mit &bdquo;-&ldquo;, **fett**)</label><textarea id="ct-desc" maxlength="8000"></textarea>
<div class="row"><div><label for="ct-cat">Kategorie</label><input id="ct-cat" type="text" maxlength="60" list="ct-cats"><datalist id="ct-cats"></datalist></div>
<div><label for="ct-tags">Schlagworte (kommagetrennt, h&ouml;chstens 10)</label><input id="ct-tags" type="text"></div></div>
<div class="row"><div><label for="ct-provider">Anbietergruppe (entscheidet Antr&auml;ge)</label><select id="ct-provider"></select></div>
<div><label for="ct-status">Status</label><select id="ct-status"><option value="draft">Entwurf</option><option value="published">ver&ouml;ffentlicht</option><option value="deprecated">abgek&uuml;ndigt</option></select></div></div>
<label>Sichtbar f&uuml;r</label>
<div class="groups"><label><input type="radio" name="ct-vis" value="all" id="ct-vis-all" checked> alle</label>
<label><input type="radio" name="ct-vis" value="groups" id="ct-vis-groups"> bestimmte Gruppen</label></div>
<div id="ct-groups" class="groups" hidden></div>
<div id="ct-review" class="warn small" hidden></div>
<label id="ct-reconfirm-l" class="small" hidden><input type="checkbox" id="ct-reconfirm"> Objekt in seinem aktuellen Stand erneut gepr&uuml;ft (setzt den gepr&uuml;ften Stand neu)</label>
<p><button type="submit">Speichern</button> <button type="button" class="sec" id="ct-cancel">Abbrechen</button></p></form>
<div id="ct-list" class="muted">l&auml;dt&hellip;</div></section>
<section data-tab="knowledge" hidden><h2>Neue Wissensdatenbank beantragen</h2>
<p class="muted small">Nach der Freigabe wird die Wissensdatenbank angelegt. Sie werden Eigent&uuml;mer:in und k&ouml;nnen Dokumente hochladen.</p>
<form id="f-knowledge">
<label for="kb-name">Name *</label><input id="kb-name" type="text" maxlength="120" required>
<label for="kb-desc">Beschreibung (wof&uuml;r wird die Wissensdatenbank im Chat genutzt?)</label><textarea id="kb-desc" maxlength="2000"></textarea>
<label for="kb-just">Begr&uuml;ndung / Zweck *</label><textarea id="kb-just" maxlength="2000" required></textarea>
<label>Lesezugriff f&uuml;r Gruppen / Teams</label><div class="groups" data-aud="knowledge"></div>
<p><button type="submit">Antrag einreichen</button></p></form></section>

<section data-tab="share" hidden><h2 id="sh-title">Modell freigeben</h2>
<p class="muted small" id="sh-intro">Eigene Modelle sind zun&auml;chst nur f&uuml;r Sie sichtbar. Hier beantragen Sie, dass Gruppen oder Teams sie lesen und nutzen d&uuml;rfen.</p>
<form id="f-share">
<label for="sh-item">Objekt *</label><select id="sh-item" required></select>
<div id="sh-current" class="muted small"></div>
<label>Freigeben f&uuml;r *</label><div class="groups" data-aud="share"></div>
<label for="sh-just">Begr&uuml;ndung *</label><textarea id="sh-just" maxlength="2000" required></textarea>
<p><button type="submit">Freigabe beantragen</button></p></form></section>

<section data-tab="tool" hidden><h2>Tool einreichen</h2>
<p class="muted small">Reichen Sie Code oder einen Entwurf f&uuml;r ein Tool ein. Das Portal installiert nichts: Das AI-Team pr&uuml;ft die Einreichung und setzt das Tool selbst um, zum Beispiel als MCP-Server. Sie werden &uuml;ber die Entscheidung informiert.</p>
<form id="f-tool">
<div class="row"><div><label for="tl-id">Tool-ID (Vorschlag) *</label><input id="tl-id" type="text" maxlength="64" placeholder="z. B. wetter_abfrage" required></div>
<div><label for="tl-name">Name *</label><input id="tl-name" type="text" maxlength="120" required></div></div>
<label for="tl-desc">Beschreibung</label><textarea id="tl-desc" maxlength="2000"></textarea>
<label for="tl-just">Begr&uuml;ndung / Einsatzzweck *</label><textarea id="tl-just" maxlength="2000" required></textarea>
<label>Wer soll das Tool nutzen? (Gruppen / Teams)</label><div class="groups" data-aud="tool"></div>
<label for="tl-code">Code *</label><textarea id="tl-code" class="code" spellcheck="false" required></textarea>
<div id="tl-analysis" class="small"></div>
<p><button type="button" class="sec" id="tl-check">Code pr&uuml;fen</button> <button type="submit">Einreichen</button></p></form></section>

<section data-tab="skill" hidden><h2>Skill einreichen</h2>
<p class="muted small">Skills werden in Chats automatisch angeboten und k&ouml;nnen das Modell anleiten, Skripte oder Befehle auszuf&uuml;hren. Ein Admin pr&uuml;ft den Inhalt und ver&ouml;ffentlicht den Skill. Sie erhalten danach Lesezugriff, &Auml;nderungen laufen &uuml;ber eine neue Einreichung.</p>
<form id="f-skill">
<label>Quelle</label>
<div class="groups"><label><input type="radio" name="sk-src" value="own" id="sk-src-own"> eigener Skill</label>
<label><input type="radio" name="sk-src" value="paste" id="sk-src-paste" checked> SKILL.md einf&uuml;gen</label></div>
<div id="sk-own-box" hidden><label for="sk-source">Eigener Skill *</label><select id="sk-source"></select></div>
<div class="row"><div><label for="sk-id">Skill-ID der Ver&ouml;ffentlichung *</label><input id="sk-id" type="text" maxlength="64" placeholder="z. B. angebotsvorlage" required></div>
<div><label for="sk-name">Name *</label><input id="sk-name" type="text" maxlength="120" required></div></div>
<label for="sk-desc">Beschreibung (leer = aus dem Frontmatter)</label><textarea id="sk-desc" maxlength="2000"></textarea>
<label for="sk-just">Begr&uuml;ndung / Einsatzzweck *</label><textarea id="sk-just" maxlength="2000" required></textarea>
<label>Lesezugriff f&uuml;r Gruppen / Teams</label><div class="groups" data-aud="skill"></div>
<div id="sk-paste-box"><label for="sk-content">SKILL.md *</label><textarea id="sk-content" class="code" spellcheck="false" placeholder="---&#10;name: angebotsvorlage&#10;description: ...&#10;---&#10;# Angebotsvorlage"></textarea></div>
<div id="sk-analysis" class="small"></div>
<p><button type="button" class="sec" id="sk-check">Inhalt pr&uuml;fen</button> <button type="submit">Einreichen</button></p></form></section>

<section data-tab="connectors" hidden><h2>Konnektoren</h2>
<p class="muted small">Alle in Open WebUI angebundenen Tool-Server (MCP und OpenAPI): wie man sich anmeldet, wer Zugriff hat und in welchen Modellen sie hinterlegt sind. Zugangsdaten werden nicht angezeigt.</p>
<div class="toolbar"><input type="text" id="cn-q" placeholder="Suchen (Name, Beschreibung, Modell)">
<label><input type="checkbox" id="cn-mine"> nur nutzbare</label><label><input type="checkbox" id="cn-models"> nur in Modellen hinterlegte</label></div>
<div id="cn-list" class="muted">l&auml;dt&hellip;</div></section>

<section data-tab="mine" hidden><h2>Meine Antr&auml;ge</h2><div id="mine" class="muted">l&auml;dt&hellip;</div></section>
<section data-tab="review" hidden><h2>Zu pr&uuml;fen</h2><div id="pending" class="muted">l&auml;dt&hellip;</div></section>
<section data-tab="recert" hidden><h2>Rezertifizierung</h2>
<p class="muted small">Zugriffe auf Konnektoren, die &uuml;ber den Self-Service freigegeben wurden. Pr&uuml;fen Sie, ob sie noch n&ouml;tig sind, und entziehen Sie nicht mehr ben&ouml;tigte.</p>
<div id="rc-box" class="muted">l&auml;dt&hellip;</div></section>
<section data-tab="status" hidden><h2>Betrieb</h2>
<p class="muted small">Zustand dieser Replica und Abgleich der Open-WebUI-Rechte mit der Policy des Self-Service. Der Health-Endpunkt f&uuml;r Load Balancer und Monitoring liegt unter <code id="st-health"></code>.</p>
<div id="st-box" class="muted">l&auml;dt&hellip;</div>
<h2>Zust&auml;ndigkeiten</h2>
<p class="muted small">Ohne Eintrag entscheiden die zentralen Approver (Zielgruppen) bzw. die Standardregel (Konnektoren). Mit Eintrag entscheidet nur die gew&auml;hlte Gruppe, dazu Admins.</p>
<div id="rs-box" class="muted">l&auml;dt&hellip;</div></section>
</main><script>
(function(){
const P=__PREFIX_JSON__;
// Anmeldung über das Cookie von Open WebUI (gleiche Herkunft, ab 2.1.1). Open WebUI legt im Browser kein Token im
// localStorage ab; das HttpOnly-Cookie "token" setzt es bei jeder Erneuerung neu.
const EMBEDDED=window.self!==window.top;
const STATUS={pending:'offen',approving:'in Bearbeitung',approved:'freigegeben',rejected:'abgelehnt',failed:'Fehler',withdrawn:'zur\\u00fcckgezogen',revoked:'entzogen',revoking:'wird entzogen'};
const PER_PAGE=20;
const HEALTH={valves_invalid:'Valves ung\\u00fcltig, Portal aus, Guard blockiert',core_handler_missing:'Core-Handler f\\u00fcr Wissensdatenbanken nicht gefunden, Guard m\\u00f6glicherweise wirkungslos',route_prefix_invalid:'route_prefix ung\\u00fcltig, /self-service aktiv',function_inactive:'Function deaktiviert, Guard blockiert weiter',guard_disabled:'Guard per Valve ausgeschaltet',portal_disabled:'Portal per Valve ausgeschaltet',unique_indexes_missing:'Unique-Indizes fehlen (Duplikate offener Antr\\u00e4ge?)',policy_violations:'Abweichungen der Rechte-Policy',settings_unreadable:'Einstellungen nicht lesbar',schema_missing:'Datenbankschema unvollst\\u00e4ndig (auto_migrate aus, sql/ einspielen)',revocation_stuck:'Entzug eines Konnektor-Zugriffs h\\u00e4ngt, siehe Log',sidebar_not_installed:'Skript in static/loader.js nicht geschrieben (Seitenleiste, Links aus Karten)'};
const KIND={knowledge:'Wissensdatenbank',share:'Freigabe',tool:'Tool',skill:'Skill',connector:'Konnektor-Zugriff',access:'Katalog'};
const CTYPE={mcp:'MCP',openapi:'OpenAPI'};
const TARGET={model:'Modell',skill:'Skill',tool:'Tool'};
function reviewer(){return me.is_approver||me.is_admin_reviewer;}
let me=null,items=[],current='mine',conns=[],focusConn='',focusEntry='';
// Zugangstoken leben standardmäßig 15 Minuten (ACCESS_TOKEN_MAX_AGE). Im Overlay erneuert Open WebUI die Sitzung über den
// eigenen fetch-Wrapper im Elternfenster; ein Aufruf darüber setzt auch das Cookie neu. Als eigene Seite geht das
// nicht (dafür braucht es den Browser-Schlüssel von Open WebUI), dann führt der Weg über die Startseite.
async function renew(){
  if(!EMBEDDED)return false;
  try{await window.parent.fetch('/api/v1/auths/',{cache:'no-store'});return true;}catch(e){return false;}
}
function relogin(){
  if(EMBEDDED){try{window.top.location.reload();return;}catch(e){}}
  location.href='/';
}
async function api(path,opts,retried){
  opts=opts||{};
  const r=await fetch(P+'/api'+path,Object.assign({},opts,{credentials:'same-origin',headers:{'Content-Type':'application/json'}}));
  if(r.status===401&&!retried&&await renew())return api(path,opts,true);
  if(r.status===401){relogin();throw new Error('Sitzung abgelaufen, bitte neu anmelden.');}
  const d=await r.json().catch(function(){return {};});
  if(!r.ok) throw new Error(typeof d.detail==='string'?d.detail:('HTTP '+r.status));
  return d;
}
function el(tag,text,cls){const e=document.createElement(tag);if(text!=null)e.textContent=text;if(cls)e.className=cls;return e;}
function fmt(ts){return ts?new Date(ts*1000).toLocaleString('de-DE'):'';}
function msg(text,err){const m=document.getElementById('msg');m.textContent=text||'';m.className=err?'err':'ok';}
function audText(list){return (list||[]).map(function(a){return a.name+(a.type==='team'?' (Team)':'');}).join(', ');}
function statusNode(it){return el('span',it.kind==='tool'&&it.status==='approved'?'angenommen':(STATUS[it.status]||it.status),'st-'+it.status);}
function kindText(it){return it.kind==='share'?('Freigabe '+(TARGET[it.target_type]||'')):it.kind==='access'?('Katalog \\u00b7 '+(it.item_label||'')):KIND[it.kind]||it.kind;}

function tabs(){
  const t=[];
  // Katalog (ab 2.0): f\\u00fcr Anbieter immer, sonst sobald etwas sichtbar ist oder die Seitenleiste darauf zeigt
  if(me.catalog.enabled&&(me.plugins||me.catalog.provider||me.catalog.visible>0)){t.push(['plugins',me.plugins_label]);document.getElementById('pl-title').textContent=me.plugins_label;}
  if(me.enabled.knowledge)t.push(['knowledge','Wissensdatenbank']);
  if(me.enabled.share&&me.share_types.length)t.push(['share',(me.share_types.indexOf('skill')>=0?'Modell/Skill':'Modell')+' freigeben']);
  if(me.enabled.tool)t.push(['tool','Tool einreichen']);
  if(me.enabled.skill)t.push(['skill','Skill einreichen']);
  if(me.enabled.connector)t.push(['connectors','Konnektoren']);
  t.push(['mine','Meine Antr\\u00e4ge']);
  if(reviewer())t.push(['review','Zu pr\\u00fcfen']);
  if(me.catalog.enabled&&me.catalog.provider)t.push(['catalog','Katalog pflegen']);
  if(me.recert)t.push(['recert','Rezertifizierung']);
  if(me.is_admin)t.push(['status','Betrieb']);
  const nav=document.getElementById('tabs');nav.textContent='';
  t.forEach(function(x){const b=el('button',x[1]);b.type='button';b.dataset.tab=x[0];b.onclick=function(){show(x[0]);};nav.appendChild(b);});
}
function show(name){
  current=name;msg('');
  document.querySelectorAll('section[data-tab]').forEach(function(s){s.hidden=s.dataset.tab!==name;});
  document.querySelectorAll('#tabs button').forEach(function(b){b.className=b.dataset.tab===name?'on':'';});
  if(name==='mine')loadMine(1);if(name==='review')loadPending(1);if(name==='status'){loadStatus();loadResp();}if(name==='recert')loadRecert();if(name==='share'||name==='skill')loadItems();if(name==='connectors')loadConnectors();
  if(name==='plugins'){closeEntry();loadCatalog(1);if(focusEntry){const id=focusEntry;focusEntry='';openEntry(id);}}if(name==='catalog')loadCatAdmin();
}
function audiencePickers(){
  document.querySelectorAll('[data-aud]').forEach(function(g){
    g.textContent='';
    if(!me.audiences.length){g.appendChild(el('span','Sie sind in keiner Gruppe und keinem Team.','muted'));return;}
    me.audiences.forEach(function(x){const l=el('label');const i=el('input');i.type='checkbox';i.value=x.type+':'+x.id;l.appendChild(i);l.appendChild(document.createTextNode(x.name+(x.type==='team'?' (Team)':'')));g.appendChild(l);});
  });
}
function picked(kind){return Array.prototype.map.call(document.querySelectorAll('[data-aud="'+kind+'"] input:checked'),function(i){const p=i.value.split(':');return {type:p[0],id:p.slice(1).join(':')};});}
function render(target,list,cols){
  target.textContent='';target.className='';
  if(!list.length){target.appendChild(el('p','Keine Eintr\\u00e4ge.','muted'));return;}
  const t=el('table'),h=el('tr');cols.forEach(function(c){h.appendChild(el('th',c[0]));});t.appendChild(h);
  list.forEach(function(it){const tr=el('tr');cols.forEach(function(c){const td=el('td');const v=c[1](it);if(v instanceof Node)td.appendChild(v);else td.textContent=v==null?'':v;tr.appendChild(td);});t.appendChild(tr);});
  const wrap=el('div',null,'tbl');wrap.appendChild(t);target.appendChild(wrap);
}
function analysisNode(a){
  const w=el('div',null,'small');if(!a)return w;
  if(a.error)w.appendChild(el('div',a.error,'err'));
  if(a.has_tools_class)w.appendChild(el('div','Funktionen: '+(a.methods.join(', ')||'keine \\u00f6ffentlichen Methoden'),'ok'));
  if(a.frontmatter&&a.frontmatter.requirements)w.appendChild(el('div','requirements im Frontmatter: '+a.frontmatter.requirements+' \\u2013 Pakete m\\u00fcssen offline verf\\u00fcgbar sein.','warn'));
  if(a.imports&&a.imports.length)w.appendChild(el('div','Imports: '+a.imports.join(', '),'muted'));
  if(a.files){w.appendChild(el('div','Dateien ('+a.files.length+', davon '+a.scripts+' Skripte): '+a.files.map(function(f){return f.path+' ('+f.bytes+' B'+(f.binary?', bin\\u00e4r':'')+')';}).join(', '),'muted'));
    if(a.frontmatter&&a.frontmatter.name)w.appendChild(el('div','Frontmatter: '+a.frontmatter.name+(a.frontmatter.description?' \\u2013 '+a.frontmatter.description:''),'ok'));}
  (a.errors||[]).slice(1).forEach(function(e){w.appendChild(el('div',e,'err'));});
  const total=a.flag_count!=null?a.flag_count:(a.flags||[]).length;
  if(a.flags&&a.flags.length){
    w.appendChild(el('div','Hinweise aus der automatischen Durchsicht, keine Sicherheitspr\\u00fcfung: '+total+(a.high_count?' (davon '+a.high_count+' mit hohem Risiko)':'')+(a.truncated?' \\u2013 angezeigt die ersten '+a.flags.length:''),'warn'));
    const ul=el('ul');a.flags.forEach(function(f){ul.appendChild(el('li',(f.high?'[hoch] ':'')+(f.file?f.file+(f.line?':'+f.line:''):'Zeile '+f.line)+' \\u2013 '+f.text,f.high?'err':''));});w.appendChild(ul);}
  else if(a.ok)w.appendChild(el('div','Die automatische Durchsicht hat nichts gefunden. Das ersetzt keine Pr\\u00fcfung.','muted'));
  return w;
}
function codeNode(content,title){
  const d=el('details');d.appendChild(el('summary',(title||'Code anzeigen')+' ('+((content||'').split('\\n').length)+' Zeilen)'));
  const lines=(content||'').split('\\n').map(function(l,i){return String(i+1).padStart(4,' ')+'  '+l;});
  d.appendChild(el('pre',lines.join('\\n'),'code'));return d;
}
function filesNode(files){
  const w=el('div');(files||[]).forEach(function(f){
    if(f.encoding==='base64'){w.appendChild(el('div',f.path+' \\u2013 Bin\\u00e4rdatei, nicht angezeigt','warn small'));return;}
    const d=codeNode(f.content,f.path);if(f.path==='SKILL.md')d.open=true;w.appendChild(d);});
  return w;
}
function pager(box,d,load){
  if(d.total>d.page*d.per_page){const b=el('button','Weitere laden ('+(d.total-d.page*d.per_page)+')','sec');b.onclick=function(){load(d.page+1);};box.appendChild(b);}
}
let mineItems=[];
async function loadMine(page){
  const d=await api('/requests?scope=mine&page='+page+'&per_page='+PER_PAGE);
  mineItems=page===1?d.items:mineItems.concat(d.items);
  const box=document.getElementById('mine');
  render(box,mineItems,[
    ['Art',kindText],
    ['Name',function(it){return it.name;}],
    ['Status',statusNode],
    ['Gruppen/Teams',function(it){return (it.kind==='connector'||it.kind==='access')&&it.personal?'nur ich':(audText(it.audience)||'\\u2013');}],
    ['Eingereicht',function(it){return fmt(it.created_at);}],
    ['Kommentar',function(it){
      if(it.status==='revoked'&&it.drift)return 'Objekt nach der Freigabe ge\\u00e4ndert, Freigabe entzogen. Bitte neu beantragen.';
      if(it.status==='revoked'&&it.recert)return 'Bei der \\u00dcberpr\\u00fcfung entzogen'+(it.recert.comment?': '+it.recert.comment:'.');
      if(it.purged_at&&!it.decision_comment)return 'Inhalt nach Aufbewahrungsfrist gel\\u00f6scht';
      if(it.status==='revoked'&&it.missing)return 'Zugriff in den Verbindungen entfernt. Bei Bedarf neu beantragen.';
      return it.decision_comment||'';}],
    ['',function(it){
      if(it.status==='approved'&&it.kind==='knowledge'&&it.knowledge_id){const a=el('a','\\u00f6ffnen');a.href='/workspace/knowledge/'+encodeURIComponent(it.knowledge_id);return a;}
      if(it.status==='approved'&&it.kind==='share'&&it.published_id)return el('span','ver\\u00f6ffentlicht als Version '+(it.version||1),'muted');
      if(it.status==='approved'&&it.kind==='tool')return el('span','Umsetzung durch das AI-Team','muted');
      if(it.status==='approved'&&(it.kind==='skill'||it.kind==='connector'||it.kind==='access'))return el('span','im Chat verf\\u00fcgbar','muted');
      if(it.status==='pending'||it.status==='failed'){const b=el('button','zur\\u00fcckziehen','sec');b.onclick=async function(){try{await api('/requests/'+it.id+'/withdraw',{method:'POST'});loadMine(1);}catch(e){msg(e.message,true);}};return b;}
      return '';}]
  ]);
  pager(box,d,loadMine);
}
async function loadPending(page){
  const d=await api('/requests?scope=pending&page='+page+'&per_page='+PER_PAGE);const box=document.getElementById('pending');
  if(page===1){box.textContent='';box.className='';}else{const old=box.querySelector('button.more');if(old)old.remove();}
  if(!d.items.length&&page===1){box.appendChild(el('p','Nichts zu pr\\u00fcfen.','muted'));return;}
  if(page===1)box.appendChild(el('p',d.total+' offene Antr\\u00e4ge','muted small'));
  let cmap={};if(me.enabled.connector&&d.items.some(function(it){return it.kind==='connector';})){
    try{(await api('/connectors')).items.forEach(function(c){cmap[c.key]=c;});}catch(e){}}
  d.items.forEach(function(it){
    const c=el('div',null,'card');
    const head=el('div');head.appendChild(el('span',kindText(it),'badge'));head.appendChild(el('strong',it.name));
    if(it.status==='failed')head.appendChild(el('span',it.interrupted?' \\u2013 Freigabe unterbrochen: Ist-Zustand pr\\u00fcfen, dann erneut freigeben oder ablehnen':' \\u2013 letzter Versuch fehlgeschlagen','err'));c.appendChild(head);
    c.appendChild(el('div','von '+(it.requester?it.requester.name+' <'+it.requester.email+'>':'?')+' am '+fmt(it.created_at),'muted small'));
    if(it.kind==='share')c.appendChild(el('div',(TARGET[it.target_type]||'')+'-ID: '+it.target_id,'small'));
    if(it.kind==='tool')c.appendChild(el('div','Tool-ID: '+it.target_id,'small'));
    if(it.kind==='skill')c.appendChild(el('div','Skill-ID: '+it.target_id+(it.source_skill_id?' \\u2013 Quelle: eigener Skill '+it.source_skill_id:' \\u2013 eingef\\u00fcgte SKILL.md'),'small'));
    if(it.description)c.appendChild(el('div',it.description,'small'));
    c.appendChild(el('div','Begr\\u00fcndung: '+it.justification,'small'));
    if(it.kind==='connector'){const cc=cmap[it.target_id];
      c.appendChild(el('div','Konnektor: '+it.target_id+(cc?' \\u00b7 Anmeldung: '+cc.auth_label+' \\u00b7 Zugriff bisher: '+accessText(cc.access):''),'small'));
      c.appendChild(el('div','Zugriff f\\u00fcr: '+(it.personal?'Antragsteller:in pers\\u00f6nlich':audText(it.audience)),'small'));
      if(cc&&cc.meta.data_class)c.appendChild(el('div','Datenklasse: '+cc.meta.data_class,'small'));
      c.appendChild(el('div','Freigeben erg\\u00e4nzt die Zugriffsrechte dieser Verbindung (Admin-Einstellungen \\u2192 Verbindungen). Es werden keine Zugangsdaten weitergegeben.','warn small'));}
    if(it.kind==='access'){
      c.appendChild(el('div','Katalogeintrag: '+(it.item_label||'')+' \\u00b7 Objekt-ID '+it.object_id+(it.version?' \\u00b7 Version '+it.version:''),'small'));
      c.appendChild(el('div','Zugriff f\\u00fcr: '+(it.personal?'Antragsteller:in pers\\u00f6nlich':audText(it.audience)),'small'));
      c.appendChild(el('div','Freigeben gibt Lesezugriff auf das Objekt. Kopiert oder installiert wird nichts.','muted small'));}
    const aud=audiencePick(it);if(aud)c.appendChild(aud.node);
    if(it.kind==='share'&&it.mode==='copy'){const rb=el('button','\\u00c4nderungen gegen\\u00fcber der ver\\u00f6ffentlichten Fassung','sec');const rh=el('div');
      rb.onclick=async function(){rb.disabled=true;try{const full=await api('/requests/'+encodeURIComponent(it.id));rh.textContent='';rh.appendChild(releaseNode(full));rb.remove();}catch(e){msg(e.message,true);rb.disabled=false;}};
      c.appendChild(rb);c.appendChild(rh);
      c.appendChild(el('div','Freigeben ver\\u00f6ffentlicht diesen Stand als eigenes Modell. Sp\\u00e4tere \\u00c4nderungen am Original wirken erst nach einem neuen Antrag.','warn small'));}
    const needsConfirm=me.confirm_kinds.indexOf(it.kind)>=0;
    if(it.kind==='tool'||it.kind==='skill'){c.appendChild(analysisNode(it.analysis));
      if(it.sha256){const h=el('div',null,'small muted');h.appendChild(document.createTextNode('SHA-256: '));h.appendChild(el('span',it.sha256,'hash'));c.appendChild(h);}
      const lb=el('button',it.kind==='tool'?'Code laden':'Dateien laden','sec');const holder=el('div');
      lb.onclick=async function(){lb.disabled=true;try{const full=await api('/requests/'+encodeURIComponent(it.id));holder.textContent='';
        holder.appendChild(it.kind==='tool'?codeNode(full.content):filesNode(full.files));lb.remove();}catch(e){msg(e.message,true);lb.disabled=false;}};
      c.appendChild(lb);c.appendChild(holder);
      c.appendChild(el('div',it.kind==='tool'?'Annehmen legt nichts an und f\\u00fchrt keinen Code aus. Das AI-Team \\u00fcbernimmt die Einreichung und setzt sie selbst um, z. B. als MCP-Server.':'Freigeben ver\\u00f6ffentlicht diese Fassung f\\u00fcr die Zielgruppen. Der Skill wird dort automatisch angeboten.',it.kind==='tool'?'muted small':'warn small'));}
    const cm=el('textarea');cm.placeholder='Kommentar (optional)';cm.style.minHeight='40px';c.appendChild(cm);
    let confirmBox=null;
    if(needsConfirm){const l=el('label');l.style.fontWeight='400';confirmBox=el('input');confirmBox.type='checkbox';l.appendChild(confirmBox);
      l.appendChild(document.createTextNode(' Ich habe alle Dateien und alle Hinweise gepr\\u00fcft.'));c.appendChild(l);}
    const ok=el('button',it.kind==='tool'?'annehmen':'freigeben'),no=el('button','ablehnen','danger');no.style.marginLeft='6px';
    const act=function(path){return async function(){
      const body={comment:cm.value};
      if(path==='approve'){if(confirmBox&&!confirmBox.checked){msg('Bitte die Pr\\u00fcfung best\\u00e4tigen.',true);return;}
        body.confirm=!!(confirmBox&&confirmBox.checked);const sel=aud?aud.selected():null;if(sel)body.audience=sel;}
      ok.disabled=no.disabled=true;
      try{await api('/requests/'+it.id+'/'+path,{method:'POST',body:JSON.stringify(body)});msg(path==='approve'?(it.kind==='tool'?'Angenommen.':'Freigegeben.'):'Abgelehnt.');loadPending(1);}
      catch(e){msg(e.message,true);ok.disabled=no.disabled=false;}};};
    ok.onclick=act('approve');no.onclick=act('reject');
    const p=el('p');p.appendChild(ok);p.appendChild(no);c.appendChild(p);box.appendChild(c);
  });
  if(d.total>d.page*d.per_page){const b=el('button','Weitere laden ('+(d.total-d.page*d.per_page)+')','sec more');b.onclick=function(){loadPending(d.page+1);};box.appendChild(b);}
}
function releaseNode(full){
  const w=el('div',null,'small');const r=full.release;
  if(full.release_error){w.appendChild(el('div',full.release_error,'err'));return w;}
  if(!r){w.appendChild(el('div','Keine Angaben zur Ver\\u00f6ffentlichung.','muted'));return w;}
  w.appendChild(el('div',r.exists?('Ver\\u00f6ffentlicht als '+r.published_id+', Version '+r.version+' \\u2192 neu: Version '+(r.version+1)+'. Bisher freigegeben f\\u00fcr: '+(audText(r.audience_now)||'niemanden')):('Erste Ver\\u00f6ffentlichung als '+r.published_id),'muted'));
  if(!r.changes.length){w.appendChild(el('div','Keine inhaltlichen \\u00c4nderungen.','ok'));return w;}
  const plain=r.changes.filter(function(x){return !x.diff;});
  if(plain.length){const t=el('div');render(t,plain,[['Feld',function(x){return x.field;}],['Bisher',function(x){return x.before==null?'\\u2013':el('pre',x.before,'code');}],['Neu',function(x){return x.after==null?'(entfernt)':el('pre',x.after,'code');}]]);w.appendChild(t);}
  r.changes.filter(function(x){return x.diff;}).forEach(function(x){
    w.appendChild(el('div',x.field+' (vollst\\u00e4ndig, Zeilen mit - entfallen, mit + neu)','small'));
    const pre=el('pre',null,'code diff');x.diff.split('\\n').forEach(function(line){
      pre.appendChild(el('span',line+'\\n',line[0]==='+'&&line.slice(0,3)!=='+++'?'add':line[0]==='-'&&line.slice(0,3)!=='---'?'del':null));});
    w.appendChild(pre);});
  return w;
}
async function loadResp(){
  const box=document.getElementById('rs-box');
  try{const d=await api('/admin/responsibilities');box.textContent='';box.className='';
    const pick=function(scope,id,current){const s=el('select');const o0=el('option','\\u2013 zentral / Standard');o0.value='';s.appendChild(o0);
      d.options.forEach(function(g){const o=el('option',g.name);o.value=g.id;o.selected=g.id===current;s.appendChild(o);});
      s.addEventListener('change',async function(){try{await api('/admin/responsibilities',{method:'PUT',body:JSON.stringify({scope_type:scope,scope_id:id,approver_group_id:s.value})});msg('Zust\\u00e4ndigkeit gespeichert.');}catch(e){msg(e.message,true);}});return s;};
    box.appendChild(el('div','Zielgruppen \\u2192 Approver-Gruppe des Fachbereichs','small'));
    const t1=el('div');render(t1,d.groups,[['Zielgruppe',function(x){return x.name;}],['Entscheidet',function(x){return pick('group',x.id,x.approver_group_id);}]]);box.appendChild(t1);
    if(d.connectors.length){box.appendChild(el('div','Konnektoren \\u2192 Datenverantwortliche','small'));
      const t2=el('div');render(t2,d.connectors,[['Konnektor',function(x){return x.name;}],['Entscheidet',function(x){return pick('connector',x.key,x.approver_group_id);}]]);box.appendChild(t2);}
  }catch(e){box.textContent=e.message;box.className='err';}
}
async function loadRecert(){
  const box=document.getElementById('rc-box');
  try{const d=await api('/recert');box.textContent='';box.className='';
    if(!d.items.length){box.appendChild(el('p','Keine aktiven Zugriffe \\u00fcber den Self-Service.','muted'));return;}
    d.items.forEach(function(cn){const card=el('div',null,'card');card.appendChild(el('strong',cn.name));card.appendChild(el('span',' '+cn.grants.length+' Zugriff(e)','muted small'));
      const t=el('div');render(t,cn.grants,[
        ['F\\u00fcr',function(g){return g.personal?((g.requester||{}).name||'?')+' (pers\\u00f6nlich)':audText(g.audience);}],
        ['Beantragt von',function(g){return (g.requester||{}).name||'?';}],
        ['Freigegeben',function(g){return fmt(g.approved_at)+((g.decided_by||{}).name?' von '+g.decided_by.name:'');}],
        ['',function(g){const w=el('div');const cm=el('input');cm.type='text';cm.placeholder='Begr\\u00fcndung (optional)';const b=el('button','entziehen','danger');
          b.onclick=async function(){b.disabled=true;try{await api('/recert/'+encodeURIComponent(g.request_id)+'/revoke',{method:'POST',body:JSON.stringify({comment:cm.value})});msg('Zugriff entzogen.');loadRecert();}catch(e){msg(e.message,true);b.disabled=false;}};
          w.appendChild(cm);w.appendChild(b);return w;}]]);
      card.appendChild(t);box.appendChild(card);});
  }catch(e){box.textContent=e.message;box.className='err';}
}
function audiencePick(it){
  // Zielgruppen nur einschr\\u00e4nken (Haken entfernen); erweitern geht nur f\\u00fcr Admins \\u00fcber die API.
  if((it.kind==='connector'||it.kind==='access')&&it.personal)return null;
  const list=it.audience||[];
  const node=el('div',null,'small');node.appendChild(el('div',list.length?'Zielgruppen (Haken entfernen, um einzuschr\\u00e4nken):':'Zielgruppen: keine','muted'));
  const box=el('div',null,'groups');const boxes=[];
  list.forEach(function(a){const l=el('label');const i=el('input');i.type='checkbox';i.checked=true;l.appendChild(i);
    l.appendChild(document.createTextNode(a.name+(a.type==='team'?' (Team)':'')));box.appendChild(l);boxes.push([i,a]);});
  node.appendChild(box);
  return {node:node,selected:function(){if(boxes.every(function(x){return x[0].checked;}))return null;
    return boxes.filter(function(x){return x[0].checked;}).map(function(x){return {type:x[1].type,id:x[1].id};});}};
}
async function loadStatus(){
  document.getElementById('st-health').textContent=P+'/api/health';
  const box=document.getElementById('st-box');
  try{const d=await api('/admin/status');box.textContent='';box.className='';
    const dl=el('dl',null,'kv small');
    kv(dl,'Status',el('span',d.status,d.status==='ok'?'ok':d.status==='warning'?'warn':'err'));
    kv(dl,'Version',d.version);kv(dl,'Code (SHA-256)',el('span',d.code_sha256||'\\u2013','hash'));
    kv(dl,'Guard',d.guard);kv(dl,'Function aktiv',d.function_active?'ja':'nein');
    kv(dl,'Freigaben in Bearbeitung',String(d.approving));kv(dl,'Modelle teilen',d.share_mode==='copy'?'gepr\\u00fcfte Kopie':'Original freigeben');
    kv(dl,'Aufbewahrung',d.retention_days?d.retention_days+' Tage':'unbegrenzt');if(d.schema_error)kv(dl,'Schema',el('span',d.schema_error,'err'));kv(dl,'Ge\\u00e4nderte geteilte Objekte',d.share_drift_action==='revoke'?'Freigabe entziehen':'nur melden');
    box.appendChild(dl);
    (d.problems||[]).forEach(function(p){box.appendChild(el('div',HEALTH[p]||p,'err small'));});
    (d.warnings||[]).forEach(function(p){box.appendChild(el('div',HEALTH[p]||p,'warn small'));});
    if(d.valves_error)box.appendChild(el('pre',d.valves_error,'code'));
    box.appendChild(el('h2','Rechte-Policy'));
    const pol=d.policy;
    box.appendChild(el('p',pol?('Zuletzt gepr\\u00fcft: '+fmt(pol.checked_at)+' \\u2013 '+pol.violations.length+' Abweichung(en)'):'Noch nicht gepr\\u00fcft.','muted small'));
    if(pol&&pol.violations.length){const t=el('div');render(t,pol.violations,[['Bereich',function(x){return x.scope;}],['Recht',function(x){return x.permission;}],['Regel',function(x){return x.rule;}]]);box.appendChild(t);}
    const b=el('button','Rechte jetzt pr\\u00fcfen','sec');b.onclick=async function(){b.disabled=true;try{await api('/admin/policy-check',{method:'POST'});loadStatus();}catch(e){msg(e.message,true);b.disabled=false;}};
    const mb=el('button','Wartung jetzt ausf\\u00fchren','sec');mb.style.marginLeft='6px';mb.onclick=async function(){mb.disabled=true;try{const r=await api('/admin/maintenance',{method:'POST'});msg('Wartung: '+JSON.stringify(r));loadStatus();}catch(e){msg(e.message,true);mb.disabled=false;}};
    const pp=el('p');pp.appendChild(b);pp.appendChild(mb);box.appendChild(pp);
    if(d.maintenance)box.appendChild(el('div','Letzte Wartung: '+fmt(d.maintenance.at),'muted small'));
  }catch(e){box.textContent=e.message;box.className='err';}
}
async function loadItems(){
  const d=await api('/my-items');items=d.items;const s=document.getElementById('sh-item');s.textContent='';
  document.getElementById('sh-title').textContent=(me.share_types.indexOf('skill')>=0?'Modell oder Skill':'Modell')+' freigeben';
  if(me.share_mode==='copy')document.getElementById('sh-intro').textContent='Ver\\u00f6ffentlicht wird eine gepr\\u00fcfte Kopie Ihres Modells mit dem Stand beim Antrag. Ihr Original bleibt privat und Sie k\\u00f6nnen weiter daran arbeiten. \\u00c4nderungen ver\\u00f6ffentlichen Sie mit einem neuen Antrag.';
  const shareable=items.filter(function(i){return i.shareable;});
  if(!shareable.length){const o=el('option','Keine eigenen freigebbaren Objekte vorhanden');o.value='';s.appendChild(o);}
  ['model','skill'].forEach(function(t){const g=el('optgroup');g.label=t==='model'?'Modelle':'Skills';
    shareable.filter(function(i){return i.type===t;}).forEach(function(i){const o=el('option',i.name);o.value=i.type+':'+i.id;g.appendChild(o);});
    if(g.children.length)s.appendChild(g);});
  showCurrent();
  const src=document.getElementById('sk-source');src.textContent='';
  const own=items.filter(function(i){return i.type==='skill';});
  own.forEach(function(i){const o=el('option',i.name+' ('+i.id+')');o.value=i.id;src.appendChild(o);});
  document.getElementById('sk-src-own').disabled=!own.length;
  if(!own.length){document.getElementById('sk-src-paste').checked=true;}
  skillMode();
}
function skillMode(){
  const own=document.getElementById('sk-src-own').checked;
  document.getElementById('sk-own-box').hidden=!own;document.getElementById('sk-paste-box').hidden=own;
  document.getElementById('sk-content').required=!own;
  if(own)prefillFromSource();
}
function prefillFromSource(){
  const id=val('sk-source');const it=items.find(function(i){return i.type==='skill'&&i.id===id;});if(!it)return;
  document.getElementById('sk-id').value=it.id+'-freigabe';document.getElementById('sk-name').value=it.name+' (freigegeben)';
}
function skillBody(){
  const own=document.getElementById('sk-src-own').checked;
  return own?{source_skill_id:val('sk-source')}:{content:document.getElementById('sk-content').value};
}
document.getElementById('sk-src-own').addEventListener('change',skillMode);
document.getElementById('sk-src-paste').addEventListener('change',skillMode);
document.getElementById('sk-source').addEventListener('change',prefillFromSource);
function showCurrent(){
  const v=document.getElementById('sh-item').value;const it=items.find(function(i){return i.type+':'+i.id===v;});
  const box=document.getElementById('sh-current');
  if(!it){box.textContent='';return;}
  if(it.type==='model'&&me.share_mode==='copy'){
    if(it.blocked){box.textContent='Nicht freigebbar: '+it.blocked;return;}
    box.textContent=it.published?('Ver\\u00f6ffentlicht als '+it.published.id+', Version '+(it.published.version||1)+', freigegeben f\\u00fcr: '+(audText(it.published.audience)||'niemanden')+'. Ein neuer Antrag ver\\u00f6ffentlicht Ihren aktuellen Stand als n\\u00e4chste Version.'):'Noch nicht ver\\u00f6ffentlicht. Ihr Original bleibt privat.';
    return;}
  box.textContent='Aktuell freigegeben f\\u00fcr: '+(it.public?'alle':(audText(it.audience)||'niemanden (privat)'));
}
document.getElementById('sh-item').addEventListener('change',showCurrent);
function accessText(a){
  if(a.public)return 'alle';if(a.admins_only)return 'nur Admins';
  const p=[];if(a.groups.length)p.push('Gruppen: '+a.groups.join(', '));if(a.other_groups)p.push((a.groups.length?'+ ':'')+a.other_groups+(a.other_groups===1?' weitere Gruppe':' weitere Gruppen'));if(a.persons)p.push(a.persons+(a.persons===1?' Einzelperson':' Einzelpersonen'));
  return p.join(' \\u00b7 ');
}
function kv(dl,k,v){if(v==null||v==='')return;dl.appendChild(el('dt',k));const dd=el('dd');if(v instanceof Node)dd.appendChild(v);else dd.textContent=v;dl.appendChild(dd);}
async function loadConnectors(){
  const box=document.getElementById('cn-list');
  try{const d=await api('/connectors');conns=d.items;
    if(!d.persistent)msg('Hinweis: ENABLE_PERSISTENT_CONFIG ist aus \\u2013 Zugriffsantr\\u00e4ge k\\u00f6nnen nicht gespeichert werden.',true);
    renderConnectors();}catch(e){box.textContent=e.message;box.className='err';}
}
function renderConnectors(){
  const box=document.getElementById('cn-list');box.textContent='';box.className='';
  const q=val('cn-q').toLowerCase(),onlyMine=document.getElementById('cn-mine').checked,onlyModels=document.getElementById('cn-models').checked;
  const list=conns.filter(function(c){
    if(onlyMine&&!c.my_access)return false;if(onlyModels&&!c.models.length&&!c.hidden_models)return false;
    if(!q)return true;
    return [c.name,c.description,c.key].concat(c.models.map(function(m){return m.name;})).join(' ').toLowerCase().indexOf(q)>=0;});
  box.appendChild(el('p',list.length+' von '+conns.length+' Konnektoren','muted small'));
  list.forEach(function(c){box.appendChild(connectorCard(c));});
  if(focusConn){const k=focusConn;focusConn='';const card=[...box.querySelectorAll('[data-key]')].find(function(n){return n.dataset.key===k;});
    if(card){const d=card.querySelector('details.req');if(d)d.open=true;card.scrollIntoView({block:'start'});
      const c=conns.find(function(x){return x.key===k;});if(c)document.getElementById('cn-q').value=c.name;}}
}
function connectorCard(c){
  const card=el('div',null,'card');card.dataset.key=c.key;const head=el('div');
  head.appendChild(el('span',CTYPE[c.type]||c.type,'badge'));head.appendChild(el('strong',c.name));
  if(!c.enabled)head.appendChild(el('span','deaktiviert','chip muted'));
  else if(c.my_access)head.appendChild(el('span','nutzbar','chip ok'));
  else if(c.pending)head.appendChild(el('span','Antrag offen','chip warn'));
  else head.appendChild(el('span','kein Zugriff','chip muted'));
  card.appendChild(head);
  if(c.description)card.appendChild(el('div',c.description,'small'));
  const dl=el('dl',null,'kv small');
  kv(dl,'Anmeldung',c.auth_label+(c.personal_login?' \\u2013 beim ersten Aufruf meldet man sich selbst beim Dienst an':''));
  kv(dl,'Zugriff',accessText(c.access));
  let models=c.models.map(function(m){return m.name+(m.base?' (Basismodell)':'');}).join(', ');
  if(c.hidden_models)models+=(models?' + ':'')+c.hidden_models+' weitere ohne Ihren Zugriff';
  kv(dl,'In Modellen',models||'in keinem Modell hinterlegt \\u2013 bei Zugriff im Chat \\u00fcber das Werkzeug-Men\\u00fc zuschaltbar');
  kv(dl,'Anbindung',c.meta.route_label);kv(dl,'Verantwortlich',c.meta.owner);kv(dl,'Datenklasse',c.meta.data_class);kv(dl,'Hinweise',c.meta.notes);
  if(c.url!==undefined){kv(dl,'URL (nur Admins)',c.url+(c.path?' \\u00b7 '+c.path:''));kv(dl,'Katalog-Schl\\u00fcssel',c.key);
    if(c.meta.hidden)kv(dl,'Sichtbarkeit','im Katalog nur f\\u00fcr Personen mit Zugriff sichtbar');}
  card.appendChild(dl);
  if(!c.my_access&&c.enabled&&c.models.length)card.appendChild(el('div','In den genannten Modellen wird dieser Konnektor ohne Zugriff stillschweigend \\u00fcbersprungen.','warn small'));
  if(c.pending)card.appendChild(el('div','Ihr Antrag l\\u00e4uft. Den Stand sehen Sie unter \\u201eMeine Antr\\u00e4ge\\u201c.','muted small'));
  else if(c.requestable)card.appendChild(requestForm(c));
  else if(!c.my_access&&c.not_requestable_reason)card.appendChild(el('div',c.not_requestable_reason,'muted small'));
  if(me.is_admin_reviewer)card.appendChild(metaForm(c));
  return card;
}
function requestForm(c){
  const groups=me.audiences.filter(function(a){return a.type==='group';});
  if(c.my_access&&!groups.length)return el('span');
  const d=el('details',null,'req');d.appendChild(el('summary',c.my_access?'F\\u00fcr eine Gruppe beantragen':'Zugriff beantragen'));
  const f=el('form');const name='cn-for-'+c.key;
  const opt=function(value,text,checked){const l=el('label');l.style.fontWeight='400';const i=el('input');i.type='radio';i.name=name;i.value=value;i.checked=checked;l.appendChild(i);l.appendChild(document.createTextNode(' '+text));return l;};
  const gbox=el('div',null,'groups');
  groups.forEach(function(g){const l=el('label');const i=el('input');i.type='checkbox';i.value=g.id;l.appendChild(i);l.appendChild(document.createTextNode(g.name));gbox.appendChild(l);});
  if(!c.my_access)f.appendChild(opt('me','f\\u00fcr mich',true));
  if(groups.length){f.appendChild(opt('groups','f\\u00fcr Gruppen, in denen ich Mitglied bin',c.my_access));f.appendChild(gbox);}
  gbox.hidden=!c.my_access;
  f.addEventListener('change',function(){const r=f.querySelector('input[type=radio]:checked');gbox.hidden=!r||r.value!=='groups';});
  f.appendChild(el('label','Begr\\u00fcndung'));const j=el('textarea');j.required=true;j.placeholder='Wof\\u00fcr wird der Konnektor ben\\u00f6tigt?';f.appendChild(j);
  const b=el('button','Antrag stellen');b.type='submit';const p=el('p');p.appendChild(b);f.appendChild(p);
  f.addEventListener('submit',async function(ev){ev.preventDefault();
    const r=f.querySelector('input[type=radio]:checked');const forGroups=r&&r.value==='groups';
    const aud=forGroups?Array.prototype.map.call(gbox.querySelectorAll('input:checked'),function(i){return {type:'group',id:i.value};}):[];
    if(forGroups&&!aud.length){msg('Bitte mindestens eine Gruppe w\\u00e4hlen.',true);return;}
    b.disabled=true;
    try{await api('/requests',{method:'POST',body:JSON.stringify({kind:'connector',connector_key:c.key,justification:j.value,audience:aud})});
      msg('Antrag eingereicht.');loadConnectors();}catch(e){msg(e.message,true);b.disabled=false;}});
  d.appendChild(f);return d;
}
function metaForm(c){
  const d=el('details',null,'req');d.appendChild(el('summary','Katalogangaben bearbeiten (Admin)'));
  const f=el('form');const m=c.meta;
  const field=function(label,node){f.appendChild(el('label',label));f.appendChild(node);return node;};
  const route=el('select');[['','\\u2013'],['direct','direkt'],['litellm','\\u00fcber LiteLLM'],['other','sonstige']].forEach(function(o){const x=el('option',o[1]);x.value=o[0];x.selected=(m.route||'')===o[0];route.appendChild(x);});
  field('Anbindung',route);
  const inp=function(v){const i=el('input');i.type='text';i.value=v||'';return i;};
  const owner=field('Verantwortlich',inp(m.owner)),dc=field('Datenklasse',inp(m.data_class));
  const notes=field('Hinweise f\\u00fcr Nutzende',el('textarea'));notes.value=m.notes||'';
  const chk=function(text,v){const l=el('label');l.style.fontWeight='400';const i=el('input');i.type='checkbox';i.checked=v;l.appendChild(i);l.appendChild(document.createTextNode(' '+text));f.appendChild(l);return i;};
  const req=chk('Zugriffsantr\\u00e4ge erlauben',m.requestable!==false),hid=chk('im Katalog verbergen (nur f\\u00fcr Personen mit Zugriff sichtbar)',!!m.hidden);
  const kw=field('Suchbegriffe f\\u00fcr den Chat-Hinweis (kommagetrennt, z. B. Kundendaten, Angebote)',inp(m.keywords));
  const ch=chk('im Chat erkennen (Hinweis, wenn jemand ohne Zugriff danach fragt)',m.chat_hint!==false);
  const b=el('button','Speichern');b.type='submit';const p=el('p');p.appendChild(b);f.appendChild(p);
  f.addEventListener('submit',async function(ev){ev.preventDefault();b.disabled=true;
    try{await api('/connectors/meta',{method:'PUT',body:JSON.stringify({key:c.key,route:route.value,owner:owner.value,data_class:dc.value,notes:notes.value,requestable:req.checked,hidden:hid.checked,keywords:kw.value,chat_hint:ch.checked})});
      msg('Katalogangaben gespeichert.');loadConnectors();}catch(e){msg(e.message,true);b.disabled=false;}});
  d.appendChild(f);return d;
}
['cn-q','cn-mine','cn-models'].forEach(function(id){document.getElementById(id).addEventListener('input',renderConnectors);document.getElementById(id).addEventListener('change',renderConnectors);});
async function submit(body,form){try{await api('/requests',{method:'POST',body:JSON.stringify(body)});form.reset();msg('Antrag eingereicht.');return true;}catch(e){msg(e.message,true);return false;}}
document.getElementById('f-knowledge').addEventListener('submit',function(ev){ev.preventDefault();
  submit({kind:'knowledge',name:val('kb-name'),description:val('kb-desc'),justification:val('kb-just'),audience:picked('knowledge')},ev.target);});
document.getElementById('f-share').addEventListener('submit',function(ev){ev.preventDefault();
  const p=val('sh-item').split(':');submit({kind:'share',target_type:p[0],target_id:p.slice(1).join(':'),justification:val('sh-just'),audience:picked('share')},ev.target).then(loadItems);});
document.getElementById('f-tool').addEventListener('submit',function(ev){ev.preventDefault();
  submit({kind:'tool',tool_id:val('tl-id'),name:val('tl-name'),description:val('tl-desc'),justification:val('tl-just'),content:document.getElementById('tl-code').value,audience:picked('tool')},ev.target)
  .then(function(ok){if(ok)document.getElementById('tl-analysis').textContent='';});});
document.getElementById('tl-check').addEventListener('click',async function(){
  const box=document.getElementById('tl-analysis');box.textContent='pr\\u00fcfe\\u2026';
  try{const a=await api('/tools/analyze',{method:'POST',body:JSON.stringify({content:document.getElementById('tl-code').value})});box.textContent='';box.appendChild(analysisNode(a));}
  catch(e){box.textContent=e.message;box.className='err small';}});
document.getElementById('f-skill').addEventListener('submit',function(ev){ev.preventDefault();
  submit(Object.assign({kind:'skill',skill_id:val('sk-id'),name:val('sk-name'),description:val('sk-desc'),justification:val('sk-just'),audience:picked('skill')},skillBody()),ev.target)
  .then(function(ok){if(ok){document.getElementById('sk-analysis').textContent='';loadItems();}});});
document.getElementById('sk-check').addEventListener('click',async function(){
  const box=document.getElementById('sk-analysis');box.textContent='pr\\u00fcfe\\u2026';box.className='small';
  try{const a=await api('/skills/analyze',{method:'POST',body:JSON.stringify(skillBody())});box.textContent='';box.appendChild(analysisNode(a));}
  catch(e){box.textContent=e.message;box.className='err small';}});
function val(id){return document.getElementById(id).value;}
// ---- Katalog „Plugins“ (ab 2.0): Suche, Details, Hinzufügen; Pflege für Anbieter und Admins ----
const STATE_LABEL={available:'verfügbar',added:'hinzugefügt',requested:'beantragt'};
const CSTATUS={draft:'Entwurf',published:'veröffentlicht',deprecated:'abgekündigt'};
let catTimer=null,catAdmin=null,catEdit=null;
function fillSelect(id,opts,allLabel){
  const s=document.getElementById(id),cur=s.value;s.textContent='';
  if(allLabel!=null){const o0=el('option',allLabel);o0.value='';s.appendChild(o0);}
  opts.forEach(function(x){const o=el('option',x[1]);o.value=x[0];s.appendChild(o);});
  s.value=cur;if(s.value!==cur&&s.options.length)s.selectedIndex=0;
}
function stateChip(st){return el('span',STATE_LABEL[st]||'',st==='added'?'chip ok':st==='requested'?'chip warn':'chip muted');}
function inline(node,text){
  text.split(/(\\*\\*[^*]+\\*\\*)/).forEach(function(part){
    if(/^\\*\\*[^*]+\\*\\*$/.test(part))node.appendChild(el('strong',part.slice(2,-2)));else if(part)node.appendChild(document.createTextNode(part));});
  return node;
}
function mdNode(text){
  // Kleine, sichere Teilmenge von Markdown: Absätze, Listen, Überschriften, **fett**. Nur Textknoten.
  const w=el('div',null,'md');let list=null,para=null;
  (text||'').split('\\n').forEach(function(line){
    const t=line.trim();
    if(!t){list=para=null;return;}
    const li=/^[-*]\\s+(.*)$/.exec(t);
    if(li){para=null;if(!list){list=el('ul');w.appendChild(list);}list.appendChild(inline(el('li'),li[1]));return;}
    list=null;
    const h=/^#{1,6}\\s+(.*)$/.exec(t);
    if(h){para=null;w.appendChild(inline(el('h3'),h[1]));return;}
    if(para){para.appendChild(document.createTextNode(' '));inline(para,t);return;}
    para=inline(el('p'),t);w.appendChild(para);
  });
  return w;
}
function tile(it){
  const b=el('button',null,'tile');b.type='button';
  const top=el('div',null,'tile-top');top.appendChild(el('span',it.type_label,'badge'));top.appendChild(stateChip(it.state));b.appendChild(top);
  b.appendChild(el('strong',it.title));
  if(it.summary)b.appendChild(el('span',it.summary,'muted sum'));
  const foot=[it.category,it.provider?'Anbieter: '+it.provider:''].filter(Boolean).join(' · ');
  if(foot)b.appendChild(el('span',foot,'muted small'));
  b.onclick=function(){openEntry(it.id);};return b;
}
async function loadCatalog(page){
  const q=document.getElementById('pl-q').value.trim(),t=document.getElementById('pl-type').value,cat=document.getElementById('pl-cat').value;
  const list=document.getElementById('pl-list');
  try{
    const d=await api('/catalog?q='+encodeURIComponent(q)+'&type='+encodeURIComponent(t)+'&category='+encodeURIComponent(cat)+'&page='+page+'&per_page=48');
    fillSelect('pl-type',d.types.map(function(x){return [x.id,x.label+' ('+x.count+')'];}),'Alle Arten');
    fillSelect('pl-cat',d.categories.map(function(x){return [x,x];}),'Alle Kategorien');
    if(page===1){list.textContent='';list.className='tiles';}else{const old=list.querySelector('.more');if(old)old.remove();}
    if(!d.items.length&&page===1){list.appendChild(el('p',q||t||cat?'Keine Treffer.':'Noch keine Einträge im Katalog.','muted'));return;}
    d.items.forEach(function(it){list.appendChild(tile(it));});
    if(d.total>d.page*d.per_page){const b=el('button','Weitere laden ('+(d.total-d.page*d.per_page)+')','sec more');b.type='button';b.onclick=function(){loadCatalog(d.page+1);};list.appendChild(b);}
  }catch(e){list.textContent=e.message;list.className='err';}
}
function closeEntry(){document.getElementById('pl-detail').hidden=true;document.getElementById('pl-browse').hidden=false;}
function objectKv(dl,d){
  const o=d.object||{};
  if(!o.exists){kv(dl,'Objekt',el('span','existiert nicht mehr','err'));return;}
  if(d.item_type==='model'){kv(dl,'Basismodell',o.base_model_id);kv(dl,'Konnektoren',(o.connectors||[]).join(', ')||'keine');kv(dl,'Wissensdatenbanken',(o.knowledge||[]).join(', ')||'keine');}
  if(d.item_type==='prompt')kv(dl,'Befehl im Chat',o.command);
  if(d.item_type==='connector'){
    kv(dl,'Typ',CTYPE[o.type]||o.type);
    kv(dl,'Anmeldung',(o.auth_label||'')+(o.personal_login?' – beim ersten Aufruf melden Sie sich selbst beim Dienst an':''));
    const m=o.meta||{};kv(dl,'Anbindung',m.route_label);kv(dl,'Verantwortlich',m.owner);kv(dl,'Datenklasse',m.data_class);kv(dl,'Hinweise',m.notes);}
  if(o.description&&!d.description)kv(dl,'Beschreibung',o.description);
}
function installNode(d){
  const w=el('div',null,'card');
  if(!d.install.possible){w.appendChild(el('p',d.install.reason||'Hinzufügen ist nicht möglich.','muted'));return w;}
  if(d.state==='requested'){w.appendChild(el('p','Ihr Antrag läuft. Sie werden über die Entscheidung informiert, den Stand sehen Sie unter „Meine Anträge“.','muted'));return w;}
  const forMe=d.state!=='added';
  const auds=d.install.audiences||[];  // nur Zielgruppen, die den Eintrag sehen dürfen (vom Server, S01)
  w.appendChild(el('strong',forMe?'Hinzufügen':'Für Gruppen beantragen'));
  const teams=!(d.install.groups_only||d.install.groups_limited);
  if(!forMe)w.appendChild(el('p','Sie haben bereits Zugriff. Zusätzlich können Sie ihn für eigene Gruppen'+(teams?' oder Teams':'')+' beantragen.','muted small'));
  if(d.install.groups_limited&&auds.length)w.appendChild(el('p','Der Eintrag ist nur für bestimmte Gruppen sichtbar. Beantragen lässt er sich nur für diese.','muted small'));
  if(!forMe&&!auds.length){w.appendChild(el('p','Sie sind in keiner Gruppe.','muted small'));return w;}
  const opts=el('div',null,'groups'),gbox=el('div',null,'groups');gbox.hidden=forMe;
  const radio=function(val,label,checked){const l=el('label');const i=el('input');i.type='radio';i.name='pl-for';i.value=val;i.checked=checked;
    i.onchange=function(){gbox.hidden=val==='me';};l.appendChild(i);l.appendChild(document.createTextNode(' '+label));opts.appendChild(l);};
  if(forMe){radio('me','nur für mich',true);if(auds.length)radio('groups','für Gruppen'+(teams?' / Teams':''),false);w.appendChild(opts);}
  auds.forEach(function(a){const l=el('label');const i=el('input');i.type='checkbox';i.value=a.type+':'+a.id;l.appendChild(i);
    l.appendChild(document.createTextNode(a.name+(a.type==='team'?' (Team)':'')));gbox.appendChild(l);});
  w.appendChild(gbox);
  const lab=el('label','Wofür brauchen Sie es? *');lab.htmlFor='pl-just';const ta=el('textarea');ta.id='pl-just';ta.maxLength=2000;
  w.appendChild(lab);w.appendChild(ta);
  const note=el('div',null,'small');const b=el('button',forMe?'Hinzufügen beantragen':'Für Gruppen beantragen');b.type='button';
  b.onclick=async function(){
    const audience=gbox.hidden?[]:Array.prototype.map.call(gbox.querySelectorAll('input:checked'),function(i){const p=i.value.split(':');return {type:p[0],id:p.slice(1).join(':')};});
    if(!gbox.hidden&&!audience.length){note.textContent='Bitte mindestens eine Gruppe wählen.';note.className='err small';return;}
    if(!ta.value.trim()){note.textContent='Bitte kurz begründen.';note.className='err small';return;}
    b.disabled=true;
    try{await api('/catalog/'+encodeURIComponent(d.id)+'/install',{method:'POST',body:JSON.stringify({justification:ta.value,audience:audience})});
      await openEntry(d.id);msg('Antrag eingereicht. Die Anbieter entscheiden, Sie werden informiert.');}
    catch(e){note.textContent=e.message;note.className='err small';b.disabled=false;}};
  const p=el('p');p.appendChild(b);w.appendChild(p);w.appendChild(note);return w;
}
async function openEntry(id){
  const box=document.getElementById('pl-detail');document.getElementById('pl-browse').hidden=true;box.hidden=false;box.className='';box.textContent='lädt…';
  try{const d=await api('/catalog/'+encodeURIComponent(id));box.textContent='';
    const back=el('button','← zurück zur Übersicht','sec');back.type='button';back.onclick=function(){closeEntry();loadCatalog(1);};box.appendChild(back);
    box.appendChild(el('h2',d.title));
    const meta=el('div');meta.appendChild(el('span',d.type_label,'badge'));meta.appendChild(stateChip(d.state));
    if(d.status!=='published')meta.appendChild(el('span',CSTATUS[d.status]||d.status,'chip warn'));box.appendChild(meta);
    if(d.summary)box.appendChild(el('p',d.summary));
    if(d.description)box.appendChild(mdNode(d.description));
    const dl=el('dl',null,'kv small');
    kv(dl,'Kategorie',d.category);kv(dl,'Schlagworte',(d.tags||[]).join(', '));kv(dl,'Anbieter',d.provider||'zentrale Freigabe');
    kv(dl,'Version',d.version);kv(dl,'Aktualisiert',fmt(d.updated_at));objectKv(dl,d);box.appendChild(dl);
    box.appendChild(el('p','Was Hinzufügen bewirkt: '+d.effect+' Sie erhalten Lesezugriff, kopiert oder installiert wird nichts.','small'));
    box.appendChild(installNode(d));
    if(d.can_maintain&&me.catalog.provider){const eb=el('button','Eintrag bearbeiten','sec');eb.type='button';eb.onclick=function(){show('catalog');editEntry(d);};box.appendChild(eb);}
  }catch(e){box.textContent=e.message;box.className='err';}
}
document.getElementById('pl-q').addEventListener('input',function(){clearTimeout(catTimer);catTimer=setTimeout(function(){loadCatalog(1);},250);});
document.getElementById('pl-type').addEventListener('change',function(){loadCatalog(1);});
document.getElementById('pl-cat').addEventListener('change',function(){loadCatalog(1);});

let catBuilt=false;
async function ensureCatAdmin(force){
  // Daten neu laden; Auswahlfelder und Gruppen nur einmal bauen, damit ein offenes Formular seinen Stand behält.
  if(catAdmin&&!force)return catAdmin;
  catAdmin=await api('/admin/catalog');
  const dlc=document.getElementById('ct-cats');dlc.textContent='';catAdmin.categories.forEach(function(x){const o=el('option');o.value=x;dlc.appendChild(o);});
  if(catBuilt)return catAdmin;
  catBuilt=true;
  fillSelect('ct-type',catAdmin.types.map(function(x){return [x.id,x.label];}));
  fillSelect('ct-provider',catAdmin.provider_groups.map(function(x){return [x.id,x.name];}),catAdmin.provider_required?null:'keine (zentrale Freigabe)');
  const g=document.getElementById('ct-groups');g.textContent='';
  catAdmin.groups.forEach(function(x){const l=el('label');const i=el('input');i.type='checkbox';i.value=x.id;l.appendChild(i);l.appendChild(document.createTextNode(x.name));g.appendChild(l);});
  return catAdmin;
}
async function loadCatAdmin(){
  const box=document.getElementById('ct-list');
  try{await ensureCatAdmin(true);box.textContent='';box.className='';
    render(box,catAdmin.items,[
      ['Titel',function(x){return x.title;}],
      ['Art',function(x){return x.type_label;}],
      ['Status',function(x){if(x.review_reason){const r=el('span','neu prüfen','err');r.title=x.review_reason;return r;}
        return el('span',CSTATUS[x.status]||x.status,x.status==='published'?'ok':x.status==='draft'?'muted':'warn');}],
      ['Anbieter',function(x){return x.provider||'zentral';}],
      ['Sichtbar für',function(x){return x.visibility_names.join(', ')||'niemanden';}],
      ['Geändert',function(x){return fmt(x.updated_at);}],
      ['',function(x){const w=el('div');
        const b=el('button','bearbeiten','sec');b.type='button';
        b.onclick=async function(){try{editEntry(await api('/catalog/'+encodeURIComponent(x.id)));}catch(e){msg(e.message,true);}};
        const del=el('button','löschen','danger');del.type='button';del.style.marginLeft='6px';
        del.onclick=async function(){
          if(!del.dataset.sure){del.dataset.sure='1';del.textContent='wirklich löschen?';return;}
          del.disabled=true;try{await api('/admin/catalog/'+encodeURIComponent(x.id),{method:'DELETE'});msg('Eintrag gelöscht. Erteilte Zugriffe bleiben bestehen.');loadCatAdmin();}
          catch(e){msg(e.message,true);del.disabled=false;}};
        w.appendChild(b);w.appendChild(del);return w;}]]);
  }catch(e){box.textContent=e.message;box.className='err';}
}
function catVis(groups){
  const all=!groups||groups.indexOf('*')>=0;document.getElementById('ct-vis-all').checked=all;document.getElementById('ct-vis-groups').checked=!all;
  document.getElementById('ct-groups').hidden=all;
  document.querySelectorAll('#ct-groups input').forEach(function(i){i.checked=!all&&groups.indexOf(i.value)>=0;});
}
async function loadCandidates(){
  const s=document.getElementById('ct-object');s.textContent='';s.appendChild(el('option','lädt…'));
  try{const d=await api('/admin/catalog/candidates?type='+encodeURIComponent(document.getElementById('ct-type').value));s.textContent='';
    if(!d.items.length){const o=el('option','keine aufnehmbaren Objekte');o.value='';s.appendChild(o);}
    d.items.forEach(function(x){const o=el('option',x.name+(x.name!==x.id?' ('+x.id+')':''));o.value=x.id;o.dataset.name=x.name;s.appendChild(o);});
    nameFromObject();
  }catch(e){s.textContent='';msg(e.message,true);}
}
function nameFromObject(){
  const s=document.getElementById('ct-object'),n=document.getElementById('ct-name'),o=s.options[s.selectedIndex];
  if(o&&o.dataset.name&&!n.dataset.touched)n.value=o.dataset.name;
}
async function newEntry(){
  await ensureCatAdmin();catEdit=null;const f=document.getElementById('f-cat');f.reset();f.hidden=false;
  document.getElementById('ct-head').textContent='Neuer Eintrag';delete document.getElementById('ct-name').dataset.touched;
  document.getElementById('ct-review').hidden=true;document.getElementById('ct-reconfirm-l').hidden=true;
  document.getElementById('ct-type').disabled=false;document.getElementById('ct-object').disabled=false;
  if(catAdmin.provider_groups.length)document.getElementById('ct-provider').value=catAdmin.provider_required?catAdmin.provider_groups[0].id:'';
  catVis(['*']);await loadCandidates();f.scrollIntoView({block:'start'});
}
async function editEntry(d){
  await ensureCatAdmin();catEdit=d;const f=document.getElementById('f-cat');f.reset();f.hidden=false;
  document.getElementById('ct-head').textContent='Eintrag bearbeiten';
  const t=document.getElementById('ct-type'),o=document.getElementById('ct-object');t.value=d.item_type;t.disabled=true;
  o.textContent='';const opt=el('option',((d.object||{}).name||d.object_id)+' ('+d.object_id+')');opt.value=d.object_id;o.appendChild(opt);o.disabled=true;
  const n=document.getElementById('ct-name');n.value=d.title;n.dataset.touched='1';
  document.getElementById('ct-version').value=d.version||'';document.getElementById('ct-summary').value=d.summary||'';
  document.getElementById('ct-desc').value=d.description||'';document.getElementById('ct-cat').value=d.category||'';
  document.getElementById('ct-tags').value=(d.tags||[]).join(', ');document.getElementById('ct-provider').value=d.provider_group_id||'';
  document.getElementById('ct-status').value=d.status;catVis(d.visibility||['*']);
  const rv=document.getElementById('ct-review');rv.hidden=!d.review_reason;
  rv.textContent=d.review_reason?'Neu prüfen: '+d.review_reason+' Der Eintrag ist ausgeblendet, bis jemand das Objekt prüft und mit dem Haken unten speichert.':'';
  document.getElementById('ct-reconfirm-l').hidden=false;f.scrollIntoView({block:'start'});
}
document.getElementById('ct-new').addEventListener('click',function(){newEntry();});
document.getElementById('ct-cancel').addEventListener('click',function(){document.getElementById('f-cat').hidden=true;catEdit=null;});
document.getElementById('ct-type').addEventListener('change',function(){loadCandidates();});
document.getElementById('ct-object').addEventListener('change',nameFromObject);
document.getElementById('ct-name').addEventListener('input',function(){this.dataset.touched='1';});
document.querySelectorAll('input[name="ct-vis"]').forEach(function(r){r.addEventListener('change',function(){document.getElementById('ct-groups').hidden=document.getElementById('ct-vis-all').checked;});});
document.getElementById('f-cat').addEventListener('submit',async function(ev){
  ev.preventDefault();
  const all=document.getElementById('ct-vis-all').checked;
  const groups=Array.prototype.map.call(document.querySelectorAll('#ct-groups input:checked'),function(i){return i.value;});
  if(!all&&!groups.length){msg('Bitte mindestens eine Gruppe wählen oder „alle“.',true);return;}
  const body={item_type:document.getElementById('ct-type').value,object_id:document.getElementById('ct-object').value,
    title:val('ct-name'),summary:val('ct-summary'),description:val('ct-desc'),category:val('ct-cat'),
    tags:val('ct-tags').split(',').map(function(x){return x.trim();}).filter(Boolean),
    provider_group_id:document.getElementById('ct-provider').value||'',visibility:all?['*']:groups,
    version:val('ct-version'),status:document.getElementById('ct-status').value,reconfirm:!!catEdit&&document.getElementById('ct-reconfirm').checked};
  if(!body.object_id){msg('Bitte ein Objekt wählen.',true);return;}
  try{
    if(catEdit)await api('/admin/catalog/'+encodeURIComponent(catEdit.id),{method:'PUT',body:JSON.stringify(body)});
    else await api('/admin/catalog',{method:'POST',body:JSON.stringify(body)});
    document.getElementById('f-cat').hidden=true;catEdit=null;msg('Eintrag gespeichert.');loadCatAdmin();
  }catch(e){msg(e.message,true);}
});
// Schrift, Textgröße und Farbschema wie in Open WebUI (ab 2.0). Im Overlay vom Elternfenster
// (gleiche Herkunft), sonst aus localStorage.theme und den UI-Einstellungen des Kontos.
function lookFont(v){v=typeof v==='string'?v.replace(/[\\u0000-\\u001f\\u007f]/g,'').trim():'';
  if(v)document.documentElement.style.setProperty('--app-font-family','"'+v.replace(/\\\\/g,'\\\\\\\\').replace(/"/g,'\\\\"')+'"');}
function lookScale(v){const n=parseFloat(v);if(n>=0.5&&n<=3)document.documentElement.style.setProperty('--app-text-scale',String(n));}
function lookTheme(dark){document.documentElement.classList.add(dark?'dark':'light');}
async function look(){
  let src=null;try{if(EMBEDDED)src=window.parent.document.documentElement;}catch(e){}
  if(src){const cs=getComputedStyle(src),f=cs.getPropertyValue('--app-font-family').trim(),sc=cs.getPropertyValue('--app-text-scale').trim();
    if(f)document.documentElement.style.setProperty('--app-font-family',f);lookScale(sc);
    if(src.classList.contains('dark'))lookTheme(true);else if(src.classList.contains('light'))lookTheme(false);return;}
  let t='';try{t=localStorage.getItem('theme')||'';}catch(e){}
  if(t==='light')lookTheme(false);else if(t==='dark'||t==='oled-dark')lookTheme(true);
  try{const r=await fetch('/api/v1/users/user/settings',{credentials:'same-origin'});
    if(r.ok){const ui=((await r.json())||{}).ui||{};lookFont(ui.fontFamily);lookScale(ui.textScale);}}catch(e){}
}
look();
// Im Overlay aus der Seitenleiste (ab 2.0): kein Rücklink, Esc schließt das Overlay.
if(EMBEDDED){
  document.body.classList.add('embedded');
  document.addEventListener('keydown',function(e){if(e.key==='Escape')window.parent.postMessage({type:'wss-close'},location.origin);});
}
// Abmeldung bei Inaktivität (BROWSER_SESSION_IDLE_TIMEOUT): Open WebUI zählt nur Eingaben im
// eigenen Fenster, Eingaben im Portal sieht es nicht. Wie Open WebUI selbst höchstens alle 30 Sekunden melden und
// die anderen Fenster über den Kanal "webui-session" informieren. Ab- und Anmeldung in einem anderen Tab gelten auch hier.
(function(){
  const GAP=30000;let last=-Infinity,bc=null;
  try{bc=new BroadcastChannel('webui-session');
    bc.onmessage=function(e){if(e.data==='logout')relogin();else if(e.data==='login')location.reload();};}catch(e){}
  async function seen(ev){
    if(!ev.isTrusted||document.hidden)return;
    const now=performance.now();if(now-last<GAP)return;last=now;
    try{const r=await fetch('/api/v1/auths/sessions/activity',{method:'POST',credentials:'same-origin',cache:'no-store'});
      if(r.ok&&bc)bc.postMessage('activity');
    }catch(e){last=now-GAP+1000;}
  }
  ['pointerdown','keydown','wheel','touchmove'].forEach(function(t){window.addEventListener(t,seen,{capture:true,passive:true});});
})();
(async function(){
  try{me=await api('/me');tabs();audiencePickers();
    const first=me.enabled.knowledge?'knowledge':(me.enabled.share&&me.share_types.length)?'share':me.enabled.tool?'tool':me.enabled.skill?'skill':'mine';
    const plugins=!!document.querySelector('#tabs button[data-tab="plugins"]');
    // #connectors/<Schlüssel> (Karte im Chat, ab 2.0.0-phase1.2): Konnektor suchen und Antrag aufklappen
    const hp=location.hash.split('/'),h=hp[0];
    if(h==='#connectors'&&hp.length>1){try{focusConn=decodeURIComponent(hp.slice(1).join('/'));}catch(e){focusConn='';}document.getElementById('cn-q').value=focusConn;}
    // #plugins/<Eintrag> (Karte im Chat, ab 2.1.0): Details mit „Hinzufügen“ öffnen
    if(h==='#plugins'&&hp.length>1&&/^[A-Za-z0-9._~-]{1,100}$/.test(hp[1]))focusEntry=hp[1];
    show((h==='#plugins'||!h)&&plugins?'plugins':h==='#connectors'&&me.enabled.connector?'connectors':h==='#mine'?'mine':h==='#catalog'&&me.catalog.provider?'catalog':h==='#review'&&reviewer()?'review':h==='#status'&&me.is_admin?'status':h==='#recert'&&me.recert?'recert':first);
  }catch(e){msg(e.message,true);}
})();
})();
</script></body></html>
"""


# ===========================================================================
# Eintrag in der Seitenleiste aus ui/loader.js, src/wss/sidebar.py schreibt ihn in static/loader.js.
# ===========================================================================
_LOADER_JS = """// Eintrag in der Seitenleiste von Open WebUI für das Self-Service-Portal (OpenWebUI-Self-Service, ab 2.0),
// ab 2.0.0-phase1.2 auch Ziel für Links aus Karten im Chat (Valve chat_links).
// Die Function hängt diesen Block an /static/loader.js an und entfernt ihn beim Deaktivieren.
// Sichtbar nur, wenn /api/sidebar des Portals antwortet und der Eintrag eingeschaltet ist.
(() => {
  if (window.__wssSidebar) return;
  window.__wssSidebar = true;
  const CFG = __WSS_CONFIG__;
  const ATTR = "data-wss-entry";
  const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" ' +
    'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
    '<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M4 7.5l8 4.5 8-4.5M12 12v9M8 5.25l8 4.5"/></svg>';
  const state = { allowed: false, embed: true, busy: false, next: 0, miss: 0 };
  const OK_AFTER = 300000, RETRY_AFTER = 10000;  // ms: erneut fragen nach Erfolg bzw. nach einem vorübergehenden Fehler
  const AUTH_RETRY = 2000, AUTH_TRIES = 5;      // 401 beim Laden: Open WebUI erneuert die Sitzung evtl. gerade

  // An- und Abmeldung (ab 2.1.1): Open WebUI legt kein Token im localStorage ab, angemeldet wird per
  // HttpOnly-Cookie. Den Stand verwirft deshalb die Anmeldeseite (/auth) und der Kanal "webui-session", über den
  // Open WebUI An- und Abmeldungen an alle Fenster meldet. Danach wird sofort neu gefragt.
  const onAuthPage = () => location.pathname === "/auth" || location.pathname.startsWith("/auth/");
  function reset() { state.allowed = false; state.next = 0; state.miss = 0; }
  try {
    new BroadcastChannel("webui-session").onmessage = e => {
      if (e.data === "login" || e.data === "logout") { reset(); schedule(); }
    };
  } catch (e) { /* ohne BroadcastChannel: Anmeldeseite und Fünf-Minuten-Takt reichen */ }

  // Darf die Person den Eintrag sehen? Nach jeder Anmeldung, danach alle fünf Minuten (Valves können sich ändern).
  // Vorübergehende Fehler (Netz, 5xx, Neustart) lassen den bisherigen Stand stehen und fragen nach 10 s erneut.
  async function check() {
    if (onAuthPage()) { reset(); return; }
    if (state.busy || Date.now() < state.next) return;
    state.busy = true;
    let wait = OK_AFTER;
    try {
      const r = await fetch(CFG.prefix + "/api/sidebar", { credentials: "same-origin", cache: "no-store" });
      if (r.ok) {
        state.miss = 0;
        state.allowed = (await r.json()).enabled === true;
        // Verbietet Open WebUI das Einbetten (XFRAME_OPTIONS, eigene CSP), öffnet der Eintrag eine eigene Seite.
        const xfo = (r.headers.get("x-frame-options") || "").toUpperCase();
        const csp = r.headers.get("content-security-policy") || "";
        state.embed = xfo !== "DENY" && !/frame-ancestors\\s+'none'/i.test(csp);
      } else if (r.status === 401) {
        state.allowed = false;  // abgemeldet oder Zugangstoken gerade abgelaufen: erst kurz, dann im normalen Takt
        if (state.miss++ < AUTH_TRIES) wait = AUTH_RETRY;
      } else if (r.status === 403 || r.status === 404) {
        state.allowed = false;  // Portal aus oder Function inaktiv: eindeutige Antwort
      } else {
        wait = RETRY_AFTER;
      }
    } catch (e) {
      wait = RETRY_AFTER;
    } finally {
      state.next = Date.now() + wait;
      state.busy = false;
      setTimeout(schedule, wait + 50);
      schedule();
    }
  }

  // Die vorhandene Zeile „Workspace“ (sonst Notizen, Suche, Neuer Chat) als Vorlage nehmen: gleiche Optik in hell und dunkel.
  function anchor() {
    const nav = document.getElementById("sidebar");
    if (!nav) return null;
    const a = nav.querySelector('a[href="/workspace"], a[href^="/workspace/"]') || nav.querySelector('a[href="/notes"]') ||
      nav.querySelector("#sidebar-search-button") || nav.querySelector("#sidebar-new-chat-button");
    return a ? { nav, a } : null;
  }

  function rowOf(el, nav) {
    let row = el;
    while (row.parentElement && row.parentElement !== nav &&
           row.parentElement.querySelectorAll("a[href], button").length <= 1) row = row.parentElement;
    return row;
  }

  function textNode(root, text) {
    const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) if (text && n.nodeValue.trim() === text) return n;
    return null;
  }

  function entry(row, a) {
    const label = (a.textContent || "").trim();
    const node = row.cloneNode(true);
    node.setAttribute(ATTR, "1");
    [node, ...node.querySelectorAll("[id], [aria-current], [data-sveltekit-preload-data]")].forEach(e => {
      e.removeAttribute("id"); e.removeAttribute("aria-current"); e.removeAttribute("data-sveltekit-preload-data");
    });
    const link = node.matches("a, button") ? node : node.querySelector("a[href], button");
    node.querySelectorAll("button").forEach(b => { if (b !== link && !b.contains(link)) b.remove(); });
    if (link) {
      if (link.tagName === "A") link.setAttribute("href", CFG.prefix + "#plugins");
      link.setAttribute("aria-label", CFG.label);
      link.setAttribute("title", CFG.label);
    }
    const svg = node.querySelector("svg");
    if (svg) {
      const box = document.createElement("div");
      box.innerHTML = ICON;
      const icon = box.firstElementChild;
      if (svg.getAttribute("class")) icon.setAttribute("class", svg.getAttribute("class"));
      svg.replaceWith(icon);
    }
    const t = textNode(node, label);
    if (t) t.nodeValue = t.nodeValue.replace(label, CFG.label);
    return node;
  }

  function inject() {
    check();
    const present = document.querySelectorAll("[" + ATTR + "]");
    if (!state.allowed) { present.forEach(n => n.remove()); return; }
    const hit = anchor();
    if (!hit || hit.nav.querySelector("[" + ATTR + "]")) return;
    try {
      const row = rowOf(hit.a, hit.nav);
      row.after(entry(row, hit.a));
    } catch (e) {
      console.warn("[Self-Service] Eintrag in der Seitenleiste nicht möglich", e);
    }
  }

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; inject(); });
  }

  // Overlay mit dem Portal (eigene Route, eigene CSP), schließt mit Esc, Klick daneben oder ×.
  let overlay = null;
  function onKey(e) { if (e.key === "Escape") { e.preventDefault(); close(); } }
  function close() {
    if (!overlay) return;
    overlay.remove();
    overlay = null;
    document.removeEventListener("keydown", onKey, true);
  }
  function open(hash) {
    hash = hash || "#plugins";
    if (!state.embed) { location.href = CFG.prefix + hash; return; }
    if (overlay) return;
    overlay = document.createElement("div");
    overlay.setAttribute("data-wss-overlay", "1");
    overlay.style.cssText = "position:fixed;inset:0;z-index:99999;background:rgba(0,0,0,.45);display:flex;" +
      "align-items:center;justify-content:center;padding:2vh 2vw";
    const box = document.createElement("div");
    box.style.cssText = "position:relative;width:min(1200px,100%);height:100%;border-radius:14px;overflow:hidden;" +
      "box-shadow:0 20px 60px rgba(0,0,0,.35);background:Canvas";
    const frame = document.createElement("iframe");
    frame.src = CFG.prefix + "?embed=1" + hash;
    frame.title = CFG.label;
    frame.style.cssText = "width:100%;height:100%;border:0;display:block";
    const x = document.createElement("button");
    x.type = "button";
    x.textContent = "×";
    x.setAttribute("aria-label", "Schließen");
    x.setAttribute("data-wss-close", "1");
    x.style.cssText = "position:absolute;top:8px;right:12px;width:32px;height:32px;border:0;border-radius:8px;" +
      "font-size:22px;line-height:32px;cursor:pointer;background:rgba(127,127,127,.18);color:CanvasText";
    x.addEventListener("click", close);
    box.append(frame, x);
    overlay.append(box);
    overlay.addEventListener("mousedown", e => { if (e.target === overlay) close(); });
    document.body.append(overlay);
    document.addEventListener("keydown", onKey, true);
    frame.focus();
  }

  // Esc im Portal (iframe) schließt das Overlay
  window.addEventListener("message", e => {
    if (e.origin === location.origin && e.data && e.data.type === "wss-close") close();
  });
  // Karten im Chat (Filter „Konnektor-Hinweis“, ab 2.0.0-phase1.2) laufen in einem abgeschotteten iframe
  // (srcdoc, Herkunft "null"). Ein Link daraus öffnete das Portal in einem ebenso abgeschotteten Tab ohne
  // Anmeldung. Deshalb bittet die Karte per Nachricht um das Overlay. Angenommen nur von iframes in einer
  // Chat-Antwort und nur für feste Ziele im Portal; die Antwort auf "wss-ping" verrät nur Farbschema und Schrift.
  const CARD_TARGET = /^#(connectors|mine|plugins)(\\/[A-Za-z0-9:._~%-]{1,200})?$/;
  // Karten hängen an der Antwort (Filter) oder an einem Tool-Aufruf (Plugin Discovery, ab 2.1.0)
  const CARD_FRAMES = '[id$="-embeds-container"] iframe, [id*="-tool-call-embed-"] iframe';
  window.addEventListener("message", e => {
    const d = e.data;
    if (!d || typeof d !== "object" || (d.type !== "wss-ping" && d.type !== "wss-open")) return;
    const frame = [...document.querySelectorAll(CARD_FRAMES)].find(f => f.contentWindow === e.source);
    if (!frame) return;
    if (d.type === "wss-ping") {
      e.source.postMessage({ type: "wss-pong", dark: document.documentElement.classList.contains("dark"),
                             font: getComputedStyle(document.body).fontFamily }, "*");
    } else if (typeof d.hash === "string" && CARD_TARGET.test(d.hash)) {
      open(d.hash);
    }
  });
  // Ein Klick öffnet das Overlay, mit Strg oder Mittelklick bleibt der Link ein normaler Link.
  const hitOf = e => e.target && e.target.closest && e.target.closest("[" + ATTR + "]");
  window.addEventListener("click", e => {
    if (!hitOf(e) || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    open();
  }, true);
  window.addEventListener("keydown", e => {
    if ((e.key === "Enter" || e.key === " ") && hitOf(e)) { e.preventDefault(); e.stopImmediatePropagation(); open(); }
  }, true);

  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  schedule();
})();
"""
