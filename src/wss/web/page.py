"""Portal-Seite mit strikter CSP (S14), Health-Endpunkt, Weiterleitung vom alten Pfad /kb-antrag.

_PAGE_HTML erzeugt tools/build.py aus ui/index.html, ui/style.css und ui/app.js."""

import json

from fastapi import BackgroundTasks, Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse

from open_webui.utils.auth import bearer_security, get_current_user

from ..core import LEGACY_PREFIX, VERIFIED_ROLES
from ..settings import _settings
from ..ops.health import _health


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
