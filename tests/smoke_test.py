"""Smoke-Test für functions/kb_self_service.py gegen nachgebaute Open-WebUI-Schnittstellen.

Aufruf (aus dem Repo-Root):
    python tests/smoke_test.py --profile 0.13   # FastAPI 0.136.3, ohne Teams, function.enable_started
    python tests/smoke_test.py --profile 0.14   # FastAPI 0.163.2, mit Teams, function.enabling

Die Stubs unter tests/stubs/open_webui bilden nur die Signaturen nach, die die
Function nutzt. Der Test ersetzt keinen Test gegen eine echte Instanz.
"""

import argparse
import asyncio
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FUNCTION = ROOT / "functions" / "kb_self_service.py"

parser = argparse.ArgumentParser()
parser.add_argument("--profile", choices=["0.13", "0.14"], default="0.14")
args = parser.parse_args()
WITH_TEAMS = args.profile == "0.14"
ENABLE_EVENT = "function.enabling" if WITH_TEAMS else "function.enable_started"

os.environ["TEST_DB"] = str(Path(tempfile.mkdtemp()) / "kbss_test.db")
sys.path.insert(0, str(ROOT / "tests" / "stubs"))
if not WITH_TEAMS:
    sys.modules["open_webui.models.teams"] = None  # Import schlägt fehl wie in 0.13

import fastapi  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from open_webui.models import functions as F  # noqa: E402
from open_webui.models import groups as G  # noqa: E402
from open_webui.models import knowledge as K  # noqa: E402
from open_webui.models import notifications as N  # noqa: E402
from open_webui.routers import knowledge as core  # noqa: E402

print(f"Profil {args.profile} | FastAPI {fastapi.__version__} | Teams: {WITH_TEAMS} | Enable-Event: {ENABLE_EVENT}")

# App wie in Open WebUI: Core-Router + SPA-Catch-all
app = FastAPI()
app.include_router(core.router, prefix="/api/v1/knowledge")


@app.get("/{path:path}", name="spa-static-files")
async def spa(path: str):
    return {"spa": path}


spec = importlib.util.spec_from_file_location("function_kb_self_service", FUNCTION)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
ev = mod.Event()
F.VALVES.update(approver_group_ids="g-approve", maintainer_group_id="g-pflege", guard_mode="capture")
ev.valves = ev.Valves(**F.VALVES)
asyncio.run(ev.event({}, __event_name__="system.startup.completed", __app__=app, __id__="kb_self_service"))

c = TestClient(app)
ok = 0


def H(user_id):
    return {"Authorization": f"Bearer {user_id}"}


def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    if not cond:
        sys.exit(1)
    ok += 1


def ids(items):
    return {(a["type"], a["id"]) for a in items}


exp = {("group", "g-sales")} | ({("team", "t-proj")} if WITH_TEAMS else set())

check("Teams-Modul erkannt" if WITH_TEAMS else "Ohne Teams-Modul lauffähig", (mod.Teams is not None) == WITH_TEAMS)
r = c.get("/kb-antrag", follow_redirects=False)
check("Seite ohne Login -> Redirect", r.status_code == 302)
r = c.get("/kb-antrag", headers=H("u-1"))
check("Seite mit Login -> HTML", r.status_code == 200 and "const P='/kb-antrag'" in r.text)
r = c.get("/irgendwas")
check("SPA-Catch-all weiter erreichbar", r.json() == {"spa": "irgendwas"})

me = c.get("/kb-antrag/api/me", headers=H("u-1")).json()
check("me: Zielgruppen", ids(me["audiences"]) == exp, me)
aud = [
    {"type": "group", "id": "g-sales"},
    {"type": "group", "id": "g-approve"},  # nicht Mitglied -> wird verworfen
    {"type": "team", "id": "t-proj"},
    {"type": "team", "id": "t-fremd"},  # existiert nicht -> wird verworfen
]
r = c.post("/kb-antrag/api/requests", headers=H("u-1"),
           json={"name": "Vertrieb FAQ", "description": "FAQ", "justification": "Kundenanfragen", "audience": aud})
check("Antrag anlegen", r.status_code == 200, r.text)
rid = r.json()["id"]
check("Approver per Inbox benachrichtigt", N.SENT and "u-appr" in N.SENT[-1][0])

grants = [
    {"principal_type": "group", "principal_id": "g-sales", "permission": "read"},
    {"principal_type": "team", "principal_id": "t-proj", "permission": "read"},
]
r = c.post("/api/v1/knowledge/create", headers=H("u-1"), json={"name": "Nativ", "description": "x", "access_grants": grants})
check("Guard fängt nativen Create ab (capture)", r.status_code == 403 and "zur Freigabe eingereicht" in r.json()["detail"], r.text)
r = c.post("/api/v1/knowledge/create", headers=H("u-appr"), json={"name": "Direkt", "description": "x"})
check("Approver darf nativ anlegen", r.json().get("core") is True, r.text)

mine = c.get("/kb-antrag/api/requests?scope=mine", headers=H("u-1")).json()["items"]
check("Meine Anträge: Portal + nativ", len(mine) == 2 and {m["source"] for m in mine} == {"portal", "native"})
portal = next(m for m in mine if m["id"] == rid)
native = next(m for m in mine if m["source"] == "native")
check("Zielgruppen gefiltert (nur eigene)", ids(portal["audience"]) == exp, portal["audience"])
check("Nativer Dialog: Zielgruppen übernommen", ids(native["audience"]) == exp, native["audience"])
r = c.get("/kb-antrag/api/requests?scope=pending", headers=H("u-1"))
check("Offene Anträge für User gesperrt", r.status_code == 403)
pend = c.get("/kb-antrag/api/requests?scope=pending", headers=H("u-appr")).json()["items"]
check("Offene Anträge für Approver", len(pend) == 2)

r = c.post(f"/kb-antrag/api/requests/{rid}/approve", headers=H("u-1"), json={})
check("User kann nicht freigeben", r.status_code == 403)
r = c.post(f"/kb-antrag/api/requests/{rid}/approve", headers=H("u-appr"), json={"comment": "ok"})
check("Freigabe", r.status_code == 200, r.text)
kb = K.CREATED[-1]
check("KB: Owner = Antragsteller, Grants je Zielgruppe",
      kb.user_id == "u-1" and {(g["principal_type"], g["principal_id"]) for g in kb.access_grants} == exp, kb.access_grants)
check("Antragsteller in Pflege-Gruppe", "u-1" in G.GROUPS["g-pflege"][1])
r = c.post(f"/kb-antrag/api/requests/{rid}/approve", headers=H("u-appr"), json={})
check("Doppelte Freigabe -> 409", r.status_code == 409)

r = c.post(f"/kb-antrag/api/requests/{native['id']}/approve", headers=H("u-adm"),
           json={"audience": [{"type": "group", "id": "g-approve"}, {"type": "group", "id": "gibtsnicht"}]})
check("Approver passt Zielgruppe an (unbekannte verworfen)",
      r.status_code == 200 and K.CREATED[-1].access_grants == [{"principal_type": "group", "principal_id": "g-approve", "permission": "read"}],
      K.CREATED[-1].access_grants)

rj = c.post("/kb-antrag/api/requests", headers=H("u-1"), json={"name": "abzulehnen", "justification": "x"}).json()["id"]
r = c.post(f"/kb-antrag/api/requests/{rj}/reject", headers=H("u-adm"), json={"comment": "Zweck fehlt"})
check("Ablehnung", r.status_code == 200)
check("Antragsteller über Ablehnung informiert",
      N.SENT[-1][0] == {"u-1": "system.announcement"} and "abgelehnt" in N.SENT[-1][2]["message"])

own = c.post("/kb-antrag/api/requests", headers=H("u-appr"), json={"name": "Eigen", "justification": "x"}).json()["id"]
r = c.post(f"/kb-antrag/api/requests/{own}/approve", headers=H("u-appr"), json={})
check("Vier-Augen: Selbstfreigabe blockiert", r.status_code == 403)
r = c.post("/kb-antrag/api/requests", headers=H("u-1"),
           json={"name": "bad", "justification": "x", "audience": [{"type": "anyone", "id": "*"}]})
check("Ungültiger Principal-Typ -> 422", r.status_code == 422)

for i in range(3):
    c.post("/kb-antrag/api/requests", headers=H("u-1"), json={"name": f"n{i}", "justification": "x"})
r = c.post("/kb-antrag/api/requests", headers=H("u-1"), json={"name": "zuviel", "justification": "x"})
check("Limit offener Anträge -> 429", r.status_code == 429)

F.VALVES["admins_can_approve"] = False
mod._STATE["cache"] = {}
r = c.post("/api/v1/knowledge/create", headers=H("u-adm"), json={"name": "Admin", "description": "x"})
check("Admin passiert Guard auch ohne admins_can_approve", r.json().get("core") is True, r.text)
F.VALVES["admins_can_approve"] = True

F.ACTIVE["v"] = False
mod._STATE["cache"] = {}
r = c.get("/kb-antrag/api/me", headers=H("u-1"))
check("Function deaktiviert -> API 404", r.status_code == 404)
r = c.post("/api/v1/knowledge/create", headers=H("u-1"), json={"name": "x", "description": "y"})
check("Function deaktiviert -> Guard durchlässig", r.json().get("core") is True)
F.ACTIVE["v"] = True
mod._STATE["cache"] = {}

# In-place-Code-Update: Modul neu laden und über das Enable-Event neu mounten
mod2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod2)
asyncio.run(mod2.Event().event({"subject": {"id": "kb_self_service"}}, __event_name__=ENABLE_EVENT,
                               __app__=app, __id__="kb_self_service"))
n = sum(1 for r in mod2._iter_routes(app.router.routes)
        if getattr(getattr(r, "endpoint", None), "__name__", "") == "guarded_create")
check(f"Remount über {ENABLE_EVENT}: genau 1 Guard", n == 1, n)
r = c.post("/api/v1/knowledge/create", headers=H("u-1"), json={"name": "nach Remount", "description": "y"})
check("Guard nach Remount aktiv", r.status_code in (403, 429), r.text)

print(f"ALL PASS ({ok} Checks)")
