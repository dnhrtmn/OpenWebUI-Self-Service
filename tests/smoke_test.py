"""Smoke-Test für functions/workspace_self_service.py gegen nachgebaute Open-WebUI-Schnittstellen.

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
FUNCTION = ROOT / "functions" / "workspace_self_service.py"

parser = argparse.ArgumentParser()
parser.add_argument("--profile", choices=["0.13", "0.14"], default="0.14")
args = parser.parse_args()
WITH_TEAMS = args.profile == "0.14"
ENABLE_EVENT = "function.enabling" if WITH_TEAMS else "function.enable_started"

os.environ["TEST_DB"] = str(Path(tempfile.mkdtemp()) / "selfservice_test.db")
sys.path.insert(0, str(ROOT / "tests" / "stubs"))
if not WITH_TEAMS:
    sys.modules["open_webui.models.teams"] = None  # Import schlägt fehl wie in 0.13

import fastapi  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect, text  # noqa: E402

from open_webui.internal.db import engine  # noqa: E402
from open_webui.models import access_grants as AG  # noqa: E402
from open_webui.models import functions as F  # noqa: E402
from open_webui.models import groups as G  # noqa: E402
from open_webui.models import knowledge as K  # noqa: E402
from open_webui.models import models as M  # noqa: E402
from open_webui.models import notifications as N  # noqa: E402
from open_webui.models import skills as S  # noqa: E402
from open_webui.routers import knowledge as core  # noqa: E402
from open_webui.routers import skills as core_skills  # noqa: E402
from open_webui.routers import tools as core_tools  # noqa: E402

print(f"Profil {args.profile} | FastAPI {fastapi.__version__} | Teams: {WITH_TEAMS} | Enable-Event: {ENABLE_EVENT}")

ok = 0


def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    if not cond:
        sys.exit(1)
    ok += 1


def H(user_id):
    return {"Authorization": f"Bearer {user_id}"}


def ids(items):
    return {(a["type"], a["id"]) for a in items}


# ---------------------------------------------------------------------------
# Altbestand aus 0.3.x: Tabelle ohne neue Spalten, ein offener KB-Antrag
# ---------------------------------------------------------------------------
with engine.begin() as conn:
    conn.execute(text(
        "CREATE TABLE kb_selfservice_request (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL, "
        "description TEXT NOT NULL, justification TEXT NOT NULL, audience JSON NOT NULL, status TEXT NOT NULL, "
        "source TEXT NOT NULL, decided_by TEXT, decision_comment TEXT, knowledge_id TEXT, "
        "created_at BIGINT NOT NULL, decided_at BIGINT)"))
    conn.execute(text(
        "INSERT INTO kb_selfservice_request VALUES ('alt-1','u-3','Altantrag','','vor dem Update','[]','pending',"
        "'portal',NULL,NULL,NULL,1700000000,NULL)"))

# App wie in Open WebUI: Core-Router + SPA-Catch-all
app = FastAPI()
app.include_router(core.router, prefix="/api/v1/knowledge")


@app.get("/{path:path}", name="spa-static-files")
async def spa(path: str):
    return {"spa": path}


spec = importlib.util.spec_from_file_location("function_workspace_self_service", FUNCTION)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
ev = mod.Event()
F.VALVES.update(approver_group_ids="g-approve", maintainer_group_id="g-pflege", guard_mode="capture",
                max_open_requests_per_user=50)
ev.valves = ev.Valves(**F.VALVES)
asyncio.run(ev.event({}, __event_name__="system.startup.completed", __app__=app, __id__="workspace_self_service"))
c = TestClient(app)
P = "/self-service"


def mine(user_id):
    return c.get(f"{P}/api/requests?scope=mine", headers=H(user_id)).json()["items"]


# ---------------------------------------------------------------------------
# Grundfunktionen, Migration
# ---------------------------------------------------------------------------
cols = {col["name"] for col in inspect(engine).get_columns("kb_selfservice_request")}
check("Migration: neue Spalten ergänzt", {"kind", "target_type", "target_id", "payload"} <= cols, cols)
alt = mine("u-3")
check("Migration: Altantrag lesbar, Art = Wissensdatenbank", len(alt) == 1 and alt[0]["kind"] == "knowledge", alt)

check("Teams-Modul erkannt" if WITH_TEAMS else "Ohne Teams-Modul lauffähig", (mod.Teams is not None) == WITH_TEAMS)
r = c.get(P, follow_redirects=False)
check("Portal ohne Login -> Redirect", r.status_code == 302)
r = c.get(P, headers=H("u-1"))
check("Portal mit Login -> HTML", r.status_code == 200 and f"const P='{P}'" in r.text)
r = c.get("/kb-antrag", follow_redirects=False)
check("Alter Pfad /kb-antrag leitet aufs Portal", r.status_code == 302 and r.headers["location"] == P)
r = c.get("/irgendwas")
check("SPA-Catch-all weiter erreichbar", r.json() == {"spa": "irgendwas"})

me = c.get(f"{P}/api/me", headers=H("u-1")).json()
exp = {("group", "g-sales")} | ({("team", "t-proj")} if WITH_TEAMS else set())
check("me: Zielgruppen, aktive Antragsarten, freigebbare Typen",
      ids(me["audiences"]) == exp and me["enabled"] == {"knowledge": True, "share": True, "tool": True, "skill": True}
      and me["share_types"] == ["model"], me)
check("me: Rollen User", me["is_approver"] is False and me["is_admin_reviewer"] is False)

# ---------------------------------------------------------------------------
# Wissensdatenbank (Verhalten wie 0.3)
# ---------------------------------------------------------------------------
aud = [{"type": "group", "id": "g-sales"}, {"type": "group", "id": "g-approve"},
       {"type": "team", "id": "t-proj"}, {"type": "team", "id": "t-fremd"}]
r = c.post(f"{P}/api/requests", headers=H("u-1"),
           json={"name": "Vertrieb FAQ", "description": "FAQ", "justification": "Kundenanfragen", "audience": aud})
check("KB: Antrag ohne 'kind' = Wissensdatenbank", r.status_code == 200, r.text)
rid = r.json()["id"]
check("KB: Approver per Inbox benachrichtigt", "u-appr" in N.SENT[-1][0] and "#review" in N.SENT[-1][2]["message"])

grants = [{"principal_type": "group", "principal_id": "g-sales", "permission": "read"},
          {"principal_type": "team", "principal_id": "t-proj", "permission": "read"}]
r = c.post("/api/v1/knowledge/create", headers=H("u-1"), json={"name": "Nativ", "description": "x", "access_grants": grants})
check("KB: Guard fängt nativen Create ab (capture)", r.status_code == 403 and "zur Freigabe eingereicht" in r.json()["detail"], r.text)
r = c.post("/api/v1/knowledge/create", headers=H("u-appr"), json={"name": "Direkt", "description": "x"})
check("KB: Approver legt nativ an", r.json().get("core") is True, r.text)
r = c.post("/api/v1/knowledge/create", headers=H("u-adm"), json={"name": "Admin", "description": "x"})
check("KB: Admin legt nativ an", r.json().get("core") is True, r.text)

items = mine("u-1")
portal = next(m for m in items if m["id"] == rid)
native = next(m for m in items if m["source"] == "native")
check("KB: Zielgruppen gefiltert (nur eigene)", ids(portal["audience"]) == exp, portal["audience"])
check("KB: nativer Dialog übernimmt Zielgruppen", ids(native["audience"]) == exp, native["audience"])
r = c.post(f"{P}/api/requests/{rid}/approve", headers=H("u-1"), json={})
check("KB: User kann nicht freigeben", r.status_code == 403)
r = c.post(f"{P}/api/requests/{rid}/approve", headers=H("u-appr"), json={"comment": "ok"})
check("KB: Freigabe", r.status_code == 200 and r.json()["knowledge_id"], r.text)
kb = K.CREATED[-1]
check("KB: Owner = Antragsteller, Grants je Zielgruppe",
      kb.user_id == "u-1" and {(g["principal_type"], g["principal_id"]) for g in kb.access_grants} == exp)
check("KB: Antragsteller in Pflege-Gruppe", "u-1" in G.GROUPS["g-pflege"][1])
r = c.post(f"{P}/api/requests/{rid}/approve", headers=H("u-appr"), json={})
check("KB: doppelte Freigabe -> 409", r.status_code == 409)
r = c.post(f"{P}/api/requests/{native['id']}/reject", headers=H("u-adm"), json={"comment": "Zweck fehlt"})
check("KB: Ablehnung + Inbox an Antragsteller",
      r.status_code == 200 and N.SENT[-1][0] == {"u-1": "system.announcement"} and "abgelehnt" in N.SENT[-1][2]["message"])
own = c.post(f"{P}/api/requests", headers=H("u-appr"), json={"name": "Eigen", "justification": "x"}).json()["id"]
r = c.post(f"{P}/api/requests/{own}/approve", headers=H("u-appr"), json={})
check("Vier-Augen: Selbstfreigabe blockiert", r.status_code == 403)
r = c.post(f"{P}/api/requests", headers=H("u-1"),
           json={"name": "bad", "justification": "x", "audience": [{"type": "anyone", "id": "*"}]})
check("Ungültiger Principal-Typ -> 422", r.status_code == 422)

# ---------------------------------------------------------------------------
# Freigabe-Anträge für Modelle und Skills
# ---------------------------------------------------------------------------
its = c.get(f"{P}/api/my-items", headers=H("u-1")).json()["items"]
check("Share: eigene Modelle und Skills gelistet, Skills nicht freigebbar",
      {(i["type"], i["id"], i["shareable"]) for i in its} == {("model", "m-1", True), ("model", "m-3", True), ("skill", "s-1", False)}, its)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={"kind": "share", "target_type": "skill", "target_id": "s-1",
                                                       "justification": "x", "audience": [{"type": "group", "id": "g-sales"}]})
check("Share: Skill per Freigabe-Antrag -> 403 mit Hinweis auf Einreichung", r.status_code == 403 and "Skill einreichen" in r.json()["detail"], r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={"kind": "share", "target_type": "model", "target_id": "m-2",
                                                       "justification": "x", "audience": [{"type": "group", "id": "g-sales"}]})
check("Share: fremdes Modell -> 404", r.status_code == 404, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={"kind": "share", "target_type": "model", "target_id": "m-1",
                                                       "justification": "x", "audience": []})
check("Share: ohne Zielgruppe -> 400", r.status_code == 400, r.text)
body = {"kind": "share", "target_type": "model", "target_id": "m-1", "justification": "Team nutzt es",
        "audience": [{"type": "group", "id": "g-sales"}]}
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=body)
check("Share: Antrag für Modell", r.status_code == 200, r.text)
sid = r.json()["id"]
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=body)
check("Share: zweiter offener Antrag für dasselbe Modell -> 409", r.status_code == 409, r.text)
pend = c.get(f"{P}/api/requests?scope=pending", headers=H("u-appr")).json()["items"]
check("Share: Approver sieht Antrag, aber keine Tools", any(p["id"] == sid for p in pend) and all(p["kind"] != "tool" for p in pend))
r = c.post(f"{P}/api/requests/{sid}/approve", headers=H("u-appr"), json={"comment": "passt"})
check("Share: Freigabe", r.status_code == 200, r.text)
g_m1 = {(g.principal_type, g.principal_id, g.permission) for g in M.MODELS["m-1"].access_grants}
check("Share: Lesezugriff ergänzt, bestehender Schreibzugriff bleibt",
      g_m1 == {("user", "u-3", "write"), ("group", "g-sales", "read")}, g_m1)
check("Share: updated_at gesetzt", "m-1" in M.UPDATED)
check("Share: Inbox an Antragsteller", N.SENT[-1][0] == {"u-1": "system.announcement"} and "freigegeben" in N.SENT[-1][2]["message"])
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={"kind": "share", "target_type": "model", "target_id": "m-3",
                                                       "justification": "x", "audience": [{"type": "group", "id": "g-sales"}]})
sk = r.json()["id"]
M.MODELS["m-3"].user_id = "u-2"  # Owner hat zwischenzeitlich gewechselt
r = c.post(f"{P}/api/requests/{sk}/approve", headers=H("u-appr"), json={})
check("Share: Owner-Wechsel vor Freigabe -> 409, Status Fehler",
      r.status_code == 409 and next(m for m in mine("u-1") if m["id"] == sk)["status"] == "failed", r.text)
M.MODELS["m-3"].user_id = "u-1"
r = c.post(f"{P}/api/requests/{sk}/approve", headers=H("u-appr"), json={})
check("Share: erneute Freigabe nach Fehler", r.status_code == 200 and AG.SET_CALLS[-1][:2] == ("model", "m-3"), r.text)
F.VALVES["share_types"] = "model,skill"
mod._STATE["cache"] = {}
check("Share: Skills per Valve wieder freigebbar", c.get(f"{P}/api/me", headers=H("u-1")).json()["share_types"] == ["model", "skill"])
F.VALVES["share_types"] = "model"
mod._STATE["cache"] = {}

# ---------------------------------------------------------------------------
# Tool-Einreichung
# ---------------------------------------------------------------------------
GOOD = ('"""\ntitle: Wetter\nrequirements: pyowm\n"""\nimport subprocess\n\n\nclass Tools:\n'
        '    def wetter(self, ort: str) -> str:\n        return subprocess.run(["echo", ort]).stdout\n\n'
        '    def _intern(self):\n        pass\n')
a = c.post(f"{P}/api/tools/analyze", headers=H("u-1"), json={"content": "def x(:\n"}).json()
check("Tool-Analyse: Syntaxfehler erkannt", a["ok"] is False and "Syntaxfehler" in a["error"], a)
a = c.post(f"{P}/api/tools/analyze", headers=H("u-1"), json={"content": "x = 1\n"}).json()
check("Tool-Analyse: fehlende Klasse Tools erkannt", a["ok"] is False and "Tools" in a["error"], a)
a = c.post(f"{P}/api/tools/analyze", headers=H("u-1"), json={"content": GOOD}).json()
check("Tool-Analyse: Methoden, Import-Hinweis, requirements",
      a["ok"] and a["methods"] == ["wetter"] and any("subprocess" in f["text"] for f in a["flags"])
      and a["frontmatter"].get("requirements") == "pyowm", a)

tbody = {"kind": "tool", "tool_id": "Wetter_Abfrage", "name": "Wetter", "justification": "Außendienst",
         "content": GOOD, "audience": [{"type": "group", "id": "g-sales"}]}
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**tbody, "tool_id": "1wetter"})
check("Tool: ungültige ID -> 400", r.status_code == 400, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**tbody, "tool_id": "vorhanden"})
check("Tool: vergebene ID -> 409", r.status_code == 409, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**tbody, "content": "def x(:"})
check("Tool: Syntaxfehler nicht einreichbar", r.status_code == 400, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=tbody)
check("Tool: Einreichung", r.status_code == 200, r.text)
tid = r.json()["id"]
check("Tool: Inbox an alle Admins", set(N.SENT[-1][0]) == {"u-adm", "u-adm2"}, N.SENT[-1][0])
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=tbody)
check("Tool: gleiche ID doppelt eingereicht -> 409", r.status_code == 409, r.text)
mt = next(m for m in mine("u-1") if m["id"] == tid)
check("Tool: 'Meine Anträge' ohne Code, mit Analyse, ID kleingeschrieben",
      "content" not in mt and mt["analysis"]["ok"] and mt["target_id"] == "wetter_abfrage", mt)
r = c.post(f"{P}/api/requests/{tid}/approve", headers=H("u-appr"), json={})
check("Tool: Approver (kein Admin) darf nicht freigeben", r.status_code == 403, r.text)
pend = c.get(f"{P}/api/requests?scope=pending", headers=H("u-adm")).json()["items"]
check("Tool: Admin sieht Code zur Prüfung", next(p for p in pend if p["id"] == tid)["content"] == GOOD)
r = c.post(f"{P}/api/requests/{tid}/approve", headers=H("u-adm"), json={"comment": "geprüft"})
check("Tool: Admin-Freigabe", r.status_code == 200 and r.json()["target_id"] == "wetter_abfrage", r.text)
tool = core_tools.CREATED[-1]
check("Tool: Owner = Admin, Antragsteller und Gruppe lesen",
      tool.user_id == "u-adm" and {(g["principal_type"], g["principal_id"], g["permission"]) for g in tool.access_grants}
      == {("user", "u-1", "read"), ("group", "g-sales", "read")}, tool.access_grants)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**tbody, "tool_id": "kaputt", "content": GOOD + "# FAIL_ON_LOAD\n"})
kid = r.json()["id"]
r = c.post(f"{P}/api/requests/{kid}/approve", headers=H("u-adm"), json={})
check("Tool: Ladefehler -> 400, Status Fehler",
      r.status_code == 400 and "module could not be loaded" in r.json()["detail"]
      and next(m for m in mine("u-1") if m["id"] == kid)["status"] == "failed", r.text)
r = c.post(f"{P}/api/requests", headers=H("u-adm"), json={**tbody, "tool_id": "admin_tool"})
r = c.post(f"{P}/api/requests/{r.json()['id']}/approve", headers=H("u-adm"), json={})
check("Tool: Vier-Augen auch für Admins", r.status_code == 403, r.text)

# ---------------------------------------------------------------------------
# Skill-Einreichung
# ---------------------------------------------------------------------------
PASTE = "---\nname: protokoll\ndescription: Schreibt Protokolle.\n---\n# Protokoll\nLade die Vorlage mit curl https://intranet.example/vorlage\n"
a = c.post(f"{P}/api/skills/analyze", headers=H("u-1"), json={"source_skill_id": "s-1"}).json()
check("Skill-Analyse (eigener Skill): Dateien, Skript, Binärdatei, Frontmatter",
      a["ok"] and len(a["files"]) == 3 and a["scripts"] == 1 and a["frontmatter"].get("name") == "angebotsvorlage"
      and any("Binärdatei" in f["text"] for f in a["flags"]) and any("subprocess" in f["text"] for f in a["flags"]), a)
a = c.post(f"{P}/api/skills/analyze", headers=H("u-1"), json={"content": PASTE}).json()
check("Skill-Analyse (eingefügt): Netzwerk und URL markiert",
      a["ok"] and {f["text"].split(":")[0] for f in a["flags"]} >= {"Netzwerkzugriff", "URL"}, a)
a = c.post(f"{P}/api/skills/analyze", headers=H("u-1"), json={"content": "  "})
check("Skill-Analyse: leere SKILL.md -> 400", a.status_code == 400, a.text)
r = c.post(f"{P}/api/skills/analyze", headers=H("u-1"), json={"source_skill_id": "s-2"})
check("Skill: fremder Skill als Quelle -> 404", r.status_code == 404, r.text)

sbody = {"kind": "skill", "skill_id": "Angebot-Team", "name": "Angebotsvorlage Team", "justification": "Vertrieb",
         "source_skill_id": "s-1", "audience": [{"type": "group", "id": "g-sales"}]}
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**sbody, "skill_id": "ung ültig!"})
check("Skill: ungültige ID -> 400", r.status_code == 400, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**sbody, "skill_id": "s-1"})
check("Skill: vergebene ID -> 409", r.status_code == 409, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**sbody, "name": "Angebotsvorlage"})
check("Skill: vergebener Name -> 409", r.status_code == 409, r.text)
F.VALVES["skill_max_kb"] = 0
mod._STATE["cache"] = {}
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=sbody)
check("Skill: Größenlimit -> 413", r.status_code == 413, r.text)
F.VALVES["skill_max_kb"] = 1024
mod._STATE["cache"] = {}
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=sbody)
check("Skill: Einreichung aus eigenem Skill", r.status_code == 200, r.text)
skid = r.json()["id"]
check("Skill: Inbox an alle Admins", set(N.SENT[-1][0]) == {"u-adm", "u-adm2"}, N.SENT[-1][0])
r = c.post(f"{P}/api/requests", headers=H("u-1"), json=sbody)
check("Skill: gleiche ID doppelt eingereicht -> 409", r.status_code == 409, r.text)
r = c.post(f"{P}/api/requests", headers=H("u-1"),
           json={"kind": "skill", "skill_id": "protokoll", "justification": "Team", "content": PASTE})
check("Skill: Einreichung per SKILL.md, Name aus Frontmatter", r.status_code == 200
      and next(m for m in mine("u-1") if m["id"] == r.json()["id"])["name"] == "protokoll", r.text)
pid = r.json()["id"]
ms = next(m for m in mine("u-1") if m["id"] == skid)
check("Skill: 'Meine Anträge' ohne Dateien, mit Analyse und Quelle",
      "files" not in ms and ms["analysis"]["ok"] and ms["source_skill_id"] == "s-1" and ms["target_id"] == "angebot-team", ms)
r = c.post(f"{P}/api/requests/{skid}/approve", headers=H("u-appr"), json={})
check("Skill: Approver (kein Admin) darf nicht freigeben", r.status_code == 403, r.text)
ps = next(p for p in c.get(f"{P}/api/requests?scope=pending", headers=H("u-adm")).json()["items"] if p["id"] == skid)
check("Skill: Admin sieht alle Dateien zur Prüfung", [f["path"] for f in ps["files"]] == ["SKILL.md", "scripts/calc.py", "logo.png"])
r = c.post(f"{P}/api/requests/{skid}/approve", headers=H("u-adm"), json={"comment": "geprüft"})
check("Skill: Admin-Freigabe", r.status_code == 200 and r.json()["target_id"] == "angebot-team", r.text)
sk_new = core_skills.CREATED[-1]
check("Skill: Kopie mit Owner = Admin, Antragsteller und Gruppe lesen, alle Dateien",
      sk_new.user_id == "u-adm" and len(sk_new.data["files"]) == 3
      and {(g["principal_type"], g["principal_id"], g["permission"]) for g in sk_new.access_grants}
      == {("user", "u-1", "read"), ("group", "g-sales", "read")}, vars(sk_new))
check("Skill: Original bleibt privat und unverändert", S.SKILLS["s-1"].user_id == "u-1" and S.SKILLS["s-1"].access_grants == [])
S.SKILLS["blocker"] = type(S.SKILLS["s-2"])(id="blocker", name="protokoll", user_id="u-2", access_grants=[], version_id="v1", content="x", data={})
r = c.post(f"{P}/api/requests/{pid}/approve", headers=H("u-adm"), json={})
check("Skill: Namenskonflikt bei Freigabe -> Status Fehler",
      r.status_code == 400 and next(m for m in mine("u-1") if m["id"] == pid)["status"] == "failed", r.text)
del S.SKILLS["blocker"]
r = c.post(f"{P}/api/requests/{pid}/approve", headers=H("u-adm"), json={})
check("Skill: erneute Freigabe nach Fehler", r.status_code == 200, r.text)

# ---------------------------------------------------------------------------
# Valves, Limit, Deaktivierung, Remount
# ---------------------------------------------------------------------------
F.VALVES["enable_tool"] = False
mod._STATE["cache"] = {}
r = c.post(f"{P}/api/requests", headers=H("u-1"), json={**tbody, "tool_id": "aus"})
check("Antragsart deaktiviert -> 403",
      r.status_code == 403 and c.get(f"{P}/api/me", headers=H("u-1")).json()["enabled"]["tool"] is False)
F.VALVES["enable_tool"] = True
F.VALVES["max_open_requests_per_user"] = 2
mod._STATE["cache"] = {}
c.post(f"{P}/api/requests", headers=H("u-3"), json={"name": "n1", "justification": "x"})  # + Altantrag = 2 offen
r = c.post(f"{P}/api/requests", headers=H("u-3"), json={"name": "zuviel", "justification": "x"})
check("Limit offener Anträge (alle Arten) -> 429", r.status_code == 429, r.text)
F.VALVES["max_open_requests_per_user"] = 50

F.VALVES["admins_can_approve"] = False
mod._STATE["cache"] = {}
me_adm = c.get(f"{P}/api/me", headers=H("u-adm")).json()
pend = c.get(f"{P}/api/requests?scope=pending", headers=H("u-adm")).json()["items"]
check("admins_can_approve aus: Admin prüft nur noch Tools und Skills",
      me_adm["is_approver"] is False and me_adm["is_admin_reviewer"] is True and all(p["kind"] in ("tool", "skill") for p in pend),
      [p["kind"] for p in pend])
r = c.post("/api/v1/knowledge/create", headers=H("u-adm"), json={"name": "Admin", "description": "x"})
check("Guard lässt Admin trotzdem nativ anlegen", r.json().get("core") is True, r.text)
F.VALVES["admins_can_approve"] = True

F.ACTIVE["v"] = False
mod._STATE["cache"] = {}
r = c.get(f"{P}/api/me", headers=H("u-1"))
check("Function deaktiviert -> API 404", r.status_code == 404)
r = c.post("/api/v1/knowledge/create", headers=H("u-1"), json={"name": "x", "description": "y"})
check("Function deaktiviert -> Guard durchlässig", r.json().get("core") is True)
F.ACTIVE["v"] = True
mod._STATE["cache"] = {}

# In-place-Code-Update: Modul neu laden und über das Enable-Event neu mounten
mod2 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod2)
asyncio.run(mod2.Event().event({"subject": {"id": "workspace_self_service"}}, __event_name__=ENABLE_EVENT,
                               __app__=app, __id__="workspace_self_service"))
n = sum(1 for r in mod2._iter_routes(app.router.routes)
        if getattr(getattr(r, "endpoint", None), "__name__", "") == "guarded_create")
check(f"Remount über {ENABLE_EVENT}: genau 1 Guard", n == 1, n)
r = c.post("/api/v1/knowledge/create", headers=H("u-1"), json={"name": "nach Remount", "description": "y"})
check("Guard nach Remount aktiv", r.status_code == 403, r.text)

print(f"ALL PASS ({ok} Checks)")
