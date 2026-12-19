"""Routen einhängen nach dem Prune-Muster (Classic298).

Alte eigene Routen entfernen (In-place-Code-Update), die neuen an Index 0 vor den
SPA-Catch-all und den Core-Router setzen, danach prüfen, ob der Core-Handler hinter dem Guard
noch existiert."""

from fastapi import APIRouter

from ..core import ROUTE_MARK, _STATE, log
from .page import _routes_page
from .api_portal import _routes_portal
from .api_requests import _routes_requests
from .api_admin import _routes_admin
from .api_recert import _routes_recert
from .api_catalog import _routes_catalog
from .guard import _routes_guard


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
