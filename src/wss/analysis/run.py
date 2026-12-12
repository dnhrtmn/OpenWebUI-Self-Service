"""Prüfungen im Thread-Pool mit Zeitlimit ausführen, damit der Event-Loop frei bleibt (S05)."""

import asyncio

from fastapi import HTTPException

from ..core import ANALYZE_TIMEOUT


async def _run_analysis(fn, *args):
    """Statische Prüfung im Thread-Pool mit Zeitlimit, damit der Event-Loop frei bleibt (S05)."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn, *args), timeout=ANALYZE_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=503, detail="Prüfung dauert zu lange. Bitte Inhalt verkleinern.")
