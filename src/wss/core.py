"""Gemeinsame Konstanten, Labels und der Zustand je Replica.

_STATE und _RATE gelten je Replica und Prozess. Was über Replicas hinweg gelten muss, liegt in
der Datenbank (db.py) oder in Redis (security._rate_limit)."""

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
