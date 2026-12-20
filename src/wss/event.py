"""Event-Function: Valves, Start und Neu-Mounten auf jeder Replica, Reaktion auf fremde Änderungen."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

from open_webui.events import EVENTS

from .core import KINDS, _STATE, log
from .db import _ensure_table
from .settings import _clean_prefix, _kind_enabled, _settings
from .sidebar import _sidebar_sync
from .chat import _chat_register, _chat_reset
from .ops.drift import _check_connector_grants, _check_share_drift
from .ops.policy import _policy_check
from .ops.archived import _close_archived_requests
from .ops.maintenance import _start_maintenance
from .web.mount import _mount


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
        sidebar_enabled: bool = Field(default=False, description="Ab 2.0 (Spike): Eintrag in der Seitenleiste von Open WebUI, öffnet das Portal als Overlay. Schreibt einen Block in static/loader.js.")
        sidebar_label: str = Field(default="Plugins", description="Beschriftung des Eintrags in der Seitenleiste, höchstens 40 Zeichen.")
        chat_links: bool = Field(default=False, description="Ab 2.0.0-phase1.2: Links aus Karten im Chat (Filter „Konnektor-Hinweis“) öffnen das Portal als Overlay. Schreibt dafür den Block in static/loader.js, auch ohne Eintrag in der Seitenleiste.")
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
        # 0.13.x: function.enable_started; 0.14: function.enabling
        if own and name in ("function.enable_started", "function.enabling", "function.valves_updated", "function.updated"):
            _STATE["cache"] = {}
            await _init(__app__, valves, force=True)
            return
        if own and name in ("function.disable_started", "function.disabling"):
            _STATE["cache"] = {}
            _sidebar_sync(valves, active=False)  # andere Replicas: das Skript blendet den Eintrag aus, die Wartung räumt auf
            return
        if not _STATE["mounted"]:  # Code-Update ohne Neustart
            await _init(__app__, valves)
        await _on_event(name, subject_id)


async def _on_event(name: str, subject_id: Optional[str]) -> None:
    """Fremde Änderungen sofort prüfen. Events kommen ohne Wiederholung, der stündliche Abgleich fängt Lücken."""
    def ev(attr: str, fallback: str) -> str:  # Namen aus dem Katalog, damit Umbenennungen auffallen
        return getattr(getattr(EVENTS, attr, None), "name", fallback)

    model_upd, skill_upd = ev("MODEL_UPDATED", "model.updated"), ev("SKILL_UPDATED", "skill.updated")
    servers_upd = ev("CONFIG_TOOL_SERVERS_UPDATED", "config.tool_servers.updated")
    policy_events = {ev("USER_PERMISSIONS_UPDATED", "user.permissions_updated"), ev("GROUP_UPDATED", "group.updated"),
                     ev("GROUP_CREATED", "group.created")}
    user_archived = ev("USER_ARCHIVED", "user.archived")  # ab Open WebUI 0.14.1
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
