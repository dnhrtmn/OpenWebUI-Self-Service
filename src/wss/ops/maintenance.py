"""Hintergrund-Task je Replica.

Jede Minute (SIDEBAR_INTERVAL): Eintrag in der Seitenleiste prüfen. Alle MAINT_INTERVAL Sekunden:
Abgleich hängender Freigaben, Fortsetzen abgebrochener Entzüge.
Stündlich zusätzlich Drift, Konnektor-Grants, Erinnerungen zur Rezertifizierung, Compliance-Check,
Aufbewahrung, (ab 2.0) der geprüfte Stand der Katalogeinträge und (ab 2.1.1) offene Anträge archivierter Konten."""

import asyncio
import time

from ..core import MAINT_HOURLY, MAINT_INTERVAL, MAINT_START_DELAY, MAINTENANCE_ENABLED, SIDEBAR_INTERVAL, _STATE, log, _now
from ..settings import _kind_enabled, _settings
from ..sidebar import _sidebar_sync
from ..recert import _recert_remind, _resume_revocations
from .recovery import _reconcile
from .drift import _check_connector_grants, _sweep_share_drift
from .policy import _policy_check
from .archived import _close_archived_requests
from .retention import _purge
from ..catalog import _catalog_sweep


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
