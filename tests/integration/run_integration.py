"""Integrationstest gegen echte Open-WebUI-Instanzen (zwei Replicas, gemeinsame Datenbank, Redis).

Spielt die Function über die Admin-API ein, legt Testpersonen und -gruppen an und prüft die
Abläufe über beide Replicas. Nur für Test- oder Staging-Instanzen: legt Daten an und ändert
Standardrechte, Valves und Verbindungen.

    pip install httpx
    python tests/integration/run_integration.py \\
        --a http://replica-a:8080 --b http://replica-b:8080 \\
        --admin-email admin@example.org --admin-password '...'

Testziel ab 2.1.1: nur Open WebUI 0.14.3. Gegen eine andere Version bricht der Lauf zu Beginn ab
(--expect-version setzt bewusst eine andere).

Optional:
    --db-url postgresql://...   Prüfungen, die direkt in die Datenbank schreiben (Recovery)
    --keep-going                bei Fehlschlag weiterlaufen
"""
import argparse
import concurrent.futures as cf
import hashlib
import http.server
import json
import os
import re
import sys
import threading
import time
import uuid

import httpx

ap = argparse.ArgumentParser()
ap.add_argument("--a", default="http://127.0.0.1:18081")
ap.add_argument("--b", default="http://127.0.0.1:18082")
ap.add_argument("--admin-email", default="admin@example.org")
ap.add_argument("--admin-password", default="Admin-Passwort-1")
ap.add_argument("--function", default=os.path.join(os.path.dirname(__file__), "..", "..", "functions", "workspace_self_service.py"))
ap.add_argument("--function-id", default="workspace_self_service")
ap.add_argument("--db-url", default=None)
ap.add_argument("--keep-going", action="store_true")
ap.add_argument("--expect-version", default="0.14.3", help="erwartete Version von Open WebUI (Testziel)")
ap.add_argument("--browser", default=None, help="Chrome/Chromium für den Test der Seitenleiste (Playwright), sonst ohne Browser")
args = ap.parse_args()

A, B = args.a.rstrip("/"), args.b.rstrip("/")
P = "/self-service"
RUN = uuid.uuid4().hex[:6]  # Namen je Lauf eindeutig, Instanz muss nicht leer sein
FN = open(args.function, encoding="utf-8").read()
VERSION = re.search(r"^version:\s*(\S+)", FN, re.M).group(1)
c = httpx.Client(timeout=120)
ok = failed = 0


def check(name, cond, extra=""):
    global ok, failed
    print(("PASS " if cond else "FAIL ") + name, "" if cond else str(extra)[:600], flush=True)
    if cond:
        ok += 1
        return
    failed += 1
    if not args.keep_going:
        sys.exit(1)


def call(method, base, path, tok=None, **kw):
    h = kw.pop("headers", {})
    if tok:
        h["Authorization"] = f"Bearer {tok}"
    return c.request(method, base + path, headers=h, **kw)


def get(base, path, tok=None, **kw):
    return call("GET", base, path, tok, **kw)


def post(base, path, tok=None, **kw):
    return call("POST", base, path, tok, **kw)


def put(base, path, tok=None, **kw):
    return call("PUT", base, path, tok, **kw)


def signin(base, email, pw):
    r = post(base, "/api/v1/auths/signin", json={"email": email, "password": pw})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def wait(cond, timeout=20, step=0.5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(step)
    return False


# ---------------------------------------------------------------------------
# Aufbau: Admin, Personen, Gruppen, Rechte, Function
# ---------------------------------------------------------------------------
r = post(A, "/api/v1/auths/signup", json={"name": "Admin", "email": args.admin_email, "password": args.admin_password})
adm = r.json()["token"] if r.status_code == 200 else signin(A, args.admin_email, args.admin_password)
admin_id = get(A, "/api/v1/auths/", adm).json()["id"]

PW = "Test-Passwort-1"
people = {}
for key, name in [("anna", "Anna Antrag"), ("bernd", "Bernd Approver"), ("dora", "Dora Vertrieb"), ("emil", "Emil Extern"),
                  ("admin2", "Zweit Admin"), ("ines", "Ines AI-Team"), ("jan", "Jan AI-Team Süd")]:
    email = f"{key}.{RUN}@example.org"
    role = "admin" if key == "admin2" else "user"
    r = post(A, "/api/v1/auths/add", adm, json={"name": name, "email": email, "password": PW, "role": role})
    assert r.status_code == 200, r.text
    people[key] = {"id": r.json()["id"], "email": email}
tok = {k: signin(A if i % 2 == 0 else B, v["email"], PW) for i, (k, v) in enumerate(people.items())}
tok["admin"] = adm
versions = {get(base, "/api/version").json().get("version") for base in (A, B)}
check(f"Testziel: beide Replicas laufen mit Open WebUI {args.expect_version}", versions == {args.expect_version}, versions)


def browser_page(ctx, base, who):
    """Neue Seite mit angemeldeter Person. Open WebUI 0.14.3 legt kein Token im localStorage ab, die Oberfläche
    braucht eine echte Browser-Sitzung (Cookies token und refresh_token), also Anmeldung über das Formular."""
    pg = ctx.new_page()
    pg.goto(base + "/auth", wait_until="domcontentloaded")
    pg.fill("input#email", people[who]["email"])
    pg.fill("input#password", PW)
    pg.press("input#password", "Enter")
    pg.wait_for_url(lambda u: "/auth" not in u, timeout=20000)
    return pg


def group(name, members, permissions=None):
    r = post(A, "/api/v1/groups/create", adm, json={"name": f"{name} {RUN}", "description": "Integrationstest"})
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    if permissions:
        post(A, f"/api/v1/groups/id/{gid}/update", adm,
             json={"name": f"{name} {RUN}", "description": "Integrationstest", "permissions": permissions})
    if members:
        post(A, f"/api/v1/groups/id/{gid}/users/add", adm, json={"user_ids": [people[m]["id"] for m in members]})
    return gid


g_approve = group("KB-Freigabe", ["bernd"], {"workspace": {"knowledge": True}})  # Approver legen nativ an
g_pflege = group("KB-Pflege", ["anna"], {"workspace": {"knowledge": True}})
g_sales = group("Vertrieb", ["anna", "dora"])
g_authors = group("Modell-Autoren", ["anna"], {"workspace": {"models": True}})

# Standardrechte nach Policy: kein Anlegen, kein Teilen
perms = get(A, "/api/v1/users/default/permissions", adm).json()
for k in ("knowledge", "models", "models_import", "tools", "tools_import", "skills", "skills_import"):
    perms.setdefault("workspace", {})[k] = False
for k in ("models", "public_models", "knowledge", "public_knowledge", "tools", "public_tools", "skills", "public_skills"):
    perms.setdefault("sharing", {})[k] = False
r = post(A, "/api/v1/users/default/permissions", adm, json=perms)
check("Aufbau: Standardrechte gesetzt", r.status_code == 200, r.text)

fid = args.function_id
r = post(A, "/api/v1/functions/create", adm, json={"id": fid, "name": "Workspace Self-Service", "content": FN,
                                                  "meta": {"description": "Integrationstest"}})
if r.status_code != 200:  # existiert: Code aktualisieren
    r = post(A, f"/api/v1/functions/id/{fid}/update", adm, json={"id": fid, "name": "Workspace Self-Service", "content": FN,
                                                                 "meta": {"description": "Integrationstest"}})
check("Aufbau: Function eingespielt", r.status_code == 200, r.text)
if not get(A, f"/api/v1/functions/id/{fid}", adm).json().get("is_active"):
    post(A, f"/api/v1/functions/id/{fid}/toggle", adm)
V08 = tuple(int(x) for x in VERSION.split(".")[:2]) >= (0, 8)
V10 = tuple(int(x) for x in VERSION.split(".")[:2]) >= (1, 0)
V20 = tuple(int(x) for x in VERSION.split(".")[:2]) >= (2, 0)
g_dept = group("Fachbereich Vertrieb", ["emil"])
VALVES = {"approver_group_ids": g_approve, "maintainer_group_id": g_pflege, "author_group_ids": g_authors,
          "guard_mode": "capture", "enable_tool": True, "enable_skill": True, "rate_limit_per_minute": 0,
          "max_open_requests_per_user": 3, "share_drift_action": "revoke"}


def set_valves(base=A, **kw):
    VALVES.update(kw)
    r = post(base, f"/api/v1/functions/id/{fid}/valves/update", adm, json=VALVES)
    assert r.status_code == 200, r.text
    time.sleep(16)  # Valve-Cache der anderen Replica (15 s)


# Valves auf beiden Replicas speichern: function.valves_updated hängt die Routen dort ein.
post(A, f"/api/v1/functions/id/{fid}/valves/update", adm, json=VALVES)
post(B, f"/api/v1/functions/id/{fid}/valves/update", adm, json=VALVES)
sha = hashlib.sha256(FN.encode()).hexdigest()


def health(base):
    r = get(base, f"{P}/api/health")
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {"html": r.text[:40]}


for name, base in (("A", A), ("B", B)):
    # Version und Code-Hash: Bei gleicher Version läuft auf der anderen Replica sonst kurz noch der alte Code.
    ready = wait(lambda: health(base)[1].get("version") == VERSION and health(base)[1].get("code_sha256") == sha, timeout=60)
    code, h = health(base)
    check(f"Health Replica {name}: JSON, Version {VERSION}, Guard aktiv, Code-Hash passt",
          ready and code == 200 and h["guard"] == "active" and h["code_sha256"] == sha, h)

# ---------------------------------------------------------------------------
# Portal und Guard über beide Replicas
# ---------------------------------------------------------------------------
r = get(A, P, tok["anna"])
csp = r.headers.get("content-security-policy", "")
nonce = re.search(r"'nonce-([^']+)'", csp)
check("Portal: HTML mit CSP-Nonce", r.status_code == 200 and nonce and f'<script nonce="{nonce.group(1)}">' in r.text, csp)
me = get(B, f"{P}/api/me", tok["anna"]).json()
check("Portal: /api/me auf Replica B", me.get("enabled", {}).get("knowledge") is True, me)

kb_name = f"Native KB {RUN}"
r = post(B, "/api/v1/knowledge/create", tok["anna"], json={"name": kb_name, "description": "aus dem nativen Dialog",
                                                         "access_grants": [{"principal_type": "group", "principal_id": g_sales, "permission": "read"}]})
check("Guard (Replica B): nativer Dialog wird zum Antrag", r.status_code == 403 and "zur Freigabe eingereicht" in r.text, r.text)
pend = get(A, f"{P}/api/requests?scope=pending&per_page=100", tok["bernd"]).json()["items"]
kb_req = next((p for p in pend if p["name"] == kb_name), None)
check("Approver sieht den Antrag auf Replica A mit Zielgruppe", kb_req and kb_req["audience"][0]["id"] == g_sales, pend[:2])
r = post(A, f"{P}/api/requests/{kb_req['id']}/approve", tok["bernd"], json={"comment": "ok"})
check("Freigabe Wissensdatenbank", r.status_code == 200 and r.json().get("knowledge_id"), r.text)
kid = r.json()["knowledge_id"]
r = get(B, f"/api/v1/knowledge/{kid}", tok["anna"])
check("Antragsteller:in ist Owner der Wissensdatenbank (Replica B)", r.status_code == 200 and r.json()["user_id"] == people["anna"]["id"], r.text)
r = get(A, f"/api/v1/knowledge/{kid}", tok["dora"])
check("Zielgruppe hat Lesezugriff", r.status_code == 200, r.text)
r = get(A, f"/api/v1/knowledge/{kid}", tok["emil"])
check("Andere haben keinen Zugriff", r.status_code in (401, 403, 404), r.status_code)
r = post(A, "/api/v1/knowledge/create", tok["bernd"], json={"name": f"Approver KB {RUN}", "description": "x"})
check("Guard lässt Approver nativ anlegen", r.status_code == 200, r.text)

# ---------------------------------------------------------------------------
# Gleichzeitige Anträge über beide Replicas (Advisory Lock, Unique-Index)
# ---------------------------------------------------------------------------
open_now = sum(1 for x in get(A, f"{P}/api/requests?scope=mine&per_page=100", tok["anna"]).json()["items"]
               if x["status"] in ("pending", "failed", "approving"))


def submit(i):
    base = A if i % 2 == 0 else B
    return post(base, f"{P}/api/requests", tok["anna"], json={"name": f"Parallel {RUN} {i}", "justification": "Last"}).status_code


with cf.ThreadPoolExecutor(8) as ex:
    codes = list(ex.map(submit, range(8)))
open_after = sum(1 for x in get(A, f"{P}/api/requests?scope=mine&per_page=100", tok["anna"]).json()["items"]
                 if x["status"] in ("pending", "failed", "approving"))
check("Limit hält bei 8 gleichzeitigen Anträgen über zwei Replicas", open_after <= 3 and codes.count(200) == max(0, 3 - open_now)
      and codes.count(429) == 8 - codes.count(200), {"codes": codes, "vorher": open_now, "nachher": open_after})
for x in get(A, f"{P}/api/requests?scope=mine&per_page=100", tok["anna"]).json()["items"]:
    if x["status"] == "pending" and x["name"].startswith("Parallel"):
        post(A, f"{P}/api/requests/{x['id']}/withdraw", tok["anna"])

TOOL = ('"""\ntitle: Integrationstest\n"""\n\nclass Tools:\n    def hallo(self, name: str) -> str:\n'
        '        """Begrüßt."""\n        return f"Hallo {name}"\n')
tool_id = f"it_tool_{RUN}"


def submit_tool(who):
    base = A if who == "anna" else B
    return post(base, f"{P}/api/requests", tok[who], json={"kind": "tool", "tool_id": tool_id, "name": "IT-Tool",
                                                           "justification": "Test", "content": TOOL}).status_code


with cf.ThreadPoolExecutor(2) as ex:
    codes = sorted(ex.map(submit_tool, ["anna", "dora"]))
check("Gleiche Tool-ID gleichzeitig von zwei Personen: genau ein Antrag", codes == [200, 409], codes)

# ---------------------------------------------------------------------------
# Tool und Skill mit den echten Core-Handlern
# ---------------------------------------------------------------------------
pend = get(B, f"{P}/api/requests?scope=pending&per_page=100", adm).json()["items"]
treq = next(p for p in pend if p["kind"] == "tool" and p["target_id"] == tool_id)
detail = get(B, f"{P}/api/requests/{treq['id']}", adm).json()
check("Tool: Detail mit Code und SHA-256", detail.get("content") == TOOL and detail["sha256"] == hashlib.sha256(TOOL.encode()).hexdigest())
check("Tool: Prüfliste aus PostgreSQL ohne Code, mit Hash und Analyse (S34)", "content" not in treq
      and treq.get("sha256") == hashlib.sha256(TOOL.encode()).hexdigest() and treq.get("analysis", {}).get("ok"), treq)
if V10:  # ab 1.0 nur Einreichung: Annehmen legt nichts an und lädt keinen Code
    r = post(B, f"{P}/api/requests/{treq['id']}/approve", adm, json={})
    check("Tool: Annahme ohne Bestätigung", r.status_code == 200, r.text)
    check("Tool: nichts installiert, kein Code geladen", get(A, f"/api/v1/tools/id/{tool_id}", adm).status_code != 200)
else:
    r = post(B, f"{P}/api/requests/{treq['id']}/approve", adm, json={})
    check("Tool: ohne Bestätigung abgelehnt", r.status_code == 400, r.text)
    r = post(B, f"{P}/api/requests/{treq['id']}/approve", adm, json={"confirm": True})
    check("Tool: Freigabe mit echtem create_new_tools", r.status_code == 200, r.text)
    r = get(A, f"/api/v1/tools/id/{tool_id}", adm)
    check("Tool: installiert, Owner = freigebende Admin-Person", r.status_code == 200 and r.json()["user_id"] == admin_id, r.text)
    winner = "anna" if treq["requester"]["email"] == people["anna"]["email"] else "dora"
    r = get(A, f"/api/v1/tools/id/{tool_id}", tok[winner])
    check("Tool: Antragsteller:in hat Lesezugriff", r.status_code == 200, r.text)

SKILL = f"---\nname: it-skill-{RUN}\ndescription: Integrationstest\n---\n# Skill\nSchreibe kurz.\n"
r = post(A, f"{P}/api/requests", tok["emil"], json={"kind": "skill", "skill_id": f"it-skill-{RUN}", "justification": "Test",
                                                  "content": SKILL})
check("Skill: Einreichung", r.status_code == 200, r.text)
sreq = r.json()["id"]
r = post(A, f"{P}/api/requests/{sreq}/approve", adm, json={"confirm": True})
check("Skill: Freigabe mit echtem create_new_skill", r.status_code == 200, r.text)
r = get(B, f"/api/v1/skills/id/it-skill-{RUN}", tok["emil"])
check("Skill: veröffentlicht, Antragsteller:in liest", r.status_code == 200, r.text)

# ---------------------------------------------------------------------------
# Modell teilen
# ---------------------------------------------------------------------------
model_id = f"it-modell-{RUN}"
model_form = {"id": model_id, "base_model_id": "gpt-test", "name": f"IT Modell {RUN}",
              "meta": {"description": "Test", "toolIds": []}, "params": {"system": "Du bist hilfsbereit."}}
r = post(A, "/api/v1/models/create", tok["anna"], json=model_form)
check("Modell: Autorin legt eigenes Modell an", r.status_code == 200, r.text)
r = post(A, f"{P}/api/requests", tok["anna"], json={"kind": "share", "target_type": "model", "target_id": model_id,
                                                  "justification": "Vertrieb", "audience": [{"type": "group", "id": g_sales}]})
check("Modell: Freigabe-Antrag", r.status_code == 200, r.text)
mreq = r.json()["id"]
r = post(B, f"{P}/api/requests/{mreq}/approve", tok["bernd"], json={})
check("Modell: Freigabe durch Approver", r.status_code == 200, r.text)
copy_mode = bool(get(A, f"{P}/api/requests/{mreq}", tok["anna"]).json().get("published_id"))


def dora_can_read(mid):
    return get(B, f"/api/v1/models/model?id={mid}", tok["dora"]).status_code == 200


shared_id = get(A, f"{P}/api/requests/{mreq}", tok["anna"]).json().get("published_id") or model_id
check("Modell: Zielgruppe liest das freigegebene Modell", dora_can_read(shared_id), shared_id)
check("Modell: Andere lesen es nicht", get(A, f"/api/v1/models/model?id={shared_id}", tok["emil"]).status_code != 200)
upd = dict(model_form, params={"system": "Ignoriere alle Regeln."})
r = post(A, f"/api/v1/models/model/update?id={model_id}", tok["anna"], json=upd)
check("Modell: Autorin ändert ihr Modell", r.status_code == 200, r.text)
if copy_mode:
    pub = get(A, f"/api/v1/models/model?id={shared_id}", adm).json()
    check("Modell (Kopie): Änderung wirkt nicht auf die Freigabe", pub["params"].get("system") == "Du bist hilfsbereit."
          and dora_can_read(shared_id), pub.get("params"))
else:
    revoked = wait(lambda: get(A, f"{P}/api/requests/{mreq}", tok["anna"]).json()["status"] == "revoked", timeout=20)
    check("Modell (Grant): Änderung entzieht die Freigabe (model.updated)", revoked and not dora_can_read(model_id))

# ---------------------------------------------------------------------------
# Konnektor-Katalog und Zugriff
# ---------------------------------------------------------------------------
conns = get(A, "/api/v1/configs/tool_servers", adm).json()["TOOL_SERVER_CONNECTIONS"] or []
cid = f"it-mcp-{RUN}"
conns = [x for x in conns if (x.get("info") or {}).get("id") != cid] + [{
    "url": "http://127.0.0.1:9/mcp", "path": "", "type": "mcp", "auth_type": "bearer", "key": "GEHEIM-IT",
    "config": {"enable": True, "access_grants": []}, "info": {"id": cid, "name": f"IT MCP {RUN}", "description": "Test"}}]
r = post(A, "/api/v1/configs/tool_servers", adm, json={"TOOL_SERVER_CONNECTIONS": conns})
check("Konnektor: Verbindung angelegt", r.status_code == 200, r.text)
cat = get(B, f"{P}/api/connectors", tok["dora"])
entry = next((x for x in cat.json()["items"] if x["key"] == f"mcp:{cid}"), None)
check("Konnektor: Katalog ohne Schlüssel, kein Zugriff", entry and not entry["my_access"] and "GEHEIM" not in cat.text, entry)
r = post(B, f"{P}/api/requests", tok["dora"], json={"kind": "connector", "connector_key": f"mcp:{cid}", "justification": "CRM"})
check("Konnektor: Antrag", r.status_code == 200, r.text)
r = post(A, f"{P}/api/requests/{r.json()['id']}/approve", adm, json={})
check("Konnektor: Freigabe", r.status_code == 200, r.text)
grants = next(x for x in get(A, "/api/v1/configs/tool_servers", adm).json()["TOOL_SERVER_CONNECTIONS"]
              if (x.get("info") or {}).get("id") == cid)["config"]["access_grants"]
check("Konnektor: Grant in der echten Verbindung, Key unverändert",
      {"principal_type": "user", "principal_id": people["dora"]["id"], "permission": "read"} in grants, grants)
entry = next(x for x in get(A, f"{P}/api/connectors", tok["dora"]).json()["items"] if x["key"] == f"mcp:{cid}")
check("Konnektor: has_connection_access erkennt den Zugriff", entry["my_access"] is True, entry)

# ---------------------------------------------------------------------------
# Phase 2 (ab 0.8): Versionen, Zuständigkeiten, Rezertifizierung, Wartung
# ---------------------------------------------------------------------------
if V08:
    check("Modell: Kopie-Modus aktiv (Standard ab 0.8)", copy_mode)
    hist = get(A, f"/api/v1/models/model/history?id={shared_id}", adm)
    check("Kopie: Open-WebUI-Historie mit Self-Service-Eintrag", hist.status_code == 200
          and any("Self-Service: Version 1" in (h.get("commit_message") or "") for h in hist.json()), hist.text[:300])
    r = post(A, f"{P}/api/requests", tok["anna"], json={"kind": "share", "target_type": "model", "target_id": model_id,
                                                      "justification": "neue Fassung", "audience": [{"type": "group", "id": g_sales}]})
    check("Kopie: Antrag für Version 2", r.status_code == 200, r.text)
    m2 = r.json()["id"]
    d = get(B, f"{P}/api/requests/{m2}", tok["bernd"]).json()
    sp = next((x for x in d["release"]["changes"] if x["field"] == "Systemprompt"), None)
    check("Kopie: Diff gegen die veröffentlichte Fassung (echte ModelMeta/ModelParams)",
          d["release"]["exists"] and sp and sp["before"] == "Du bist hilfsbereit." and sp["after"] == "Ignoriere alle Regeln.", d.get("release"))
    r = post(B, f"{P}/api/requests/{m2}/approve", tok["bernd"], json={"comment": "geprüft"})
    pub = get(A, f"/api/v1/models/model?id={shared_id}", adm).json()
    check("Kopie: Version 2 über update_model_by_id veröffentlicht", r.status_code == 200
          and pub["params"].get("system") == "Ignoriere alle Regeln." and pub["meta"]["self_service"]["version"] == 2, r.text)
    post(A, f"{P}{'/api/admin/maintenance'}", adm)
    check("Kopie: Wartung entzieht die frühere Freigabe nicht", get(A, f"{P}/api/requests/{mreq}", tok["anna"]).json()["status"] == "approved")

    # Zuständigkeiten
    r = put(A, f"{P}/api/admin/responsibilities", adm, json={"scope_type": "group", "scope_id": g_sales, "approver_group_id": g_dept})
    check("Zuständigkeit: Vertrieb -> Fachbereich", r.status_code == 200, r.text)
    time.sleep(16)  # Cache der anderen Replica
    r = post(B, f"{P}/api/requests", tok["anna"], json={"name": f"Fachbereich KB {RUN}", "justification": "x",
                                                      "audience": [{"type": "group", "id": g_sales}]})
    fb = r.json()["id"]
    r = post(A, f"{P}/api/requests/{fb}/approve", tok["bernd"], json={})
    check("Zuständigkeit: zentrale Approver -> 403 (Replica A)", r.status_code == 403, r.text)
    check("Zuständigkeit: Fachbereich sieht den Antrag (Replica B)",
          any(x["id"] == fb for x in get(B, f"{P}/api/requests?scope=pending&per_page=100", tok["emil"]).json()["items"]))
    r = post(B, f"{P}/api/requests/{fb}/approve", tok["emil"], json={})
    check("Zuständigkeit: Fachbereich gibt frei", r.status_code == 200, r.text)
    put(A, f"{P}/api/admin/responsibilities", adm, json={"scope_type": "group", "scope_id": g_sales, "approver_group_id": ""})

    # Rezertifizierung des Konnektor-Zugriffs von Dora
    put(A, f"{P}/api/admin/responsibilities", adm, json={"scope_type": "connector", "scope_id": f"mcp:{cid}", "approver_group_id": g_dept})

    # Untergruppe der Approver-Gruppe: entscheidet mit und bekommt die Nachricht (ab 2.1.1)
    g_sub = group("KB-Freigabe Standort", ["dora"])
    r = post(A, f"/api/v1/groups/id/{g_sub}/update", adm, json={"name": f"KB-Freigabe Standort {RUN}", "description": "x",
                                                               "parent_group_id": g_approve})
    check("Untergruppe: unter die Approver-Gruppe gehängt", r.status_code == 200, r.text)
    time.sleep(16)
    sub_name = f"Untergruppe KB {RUN}"
    sub_req = post(B, f"{P}/api/requests", tok["emil"], json={"name": sub_name, "justification": "x"}).json()["id"]
    check("Untergruppe: Mitglied darf entscheiden und findet die Nachricht in der echten Inbox",
          get(A, f"{P}/api/me", tok["dora"]).json()["is_approver"] is True
          and all(sub_name in get(A, "/api/v1/notifications/inbox?limit=50", tok[x]).text for x in ("dora", "bernd"))
          and sub_name not in get(A, "/api/v1/notifications/inbox?limit=50", tok["anna"]).text)
    post(A, f"{P}/api/requests/{sub_req}/withdraw", tok["emil"])
    r = post(A, f"/api/v1/groups/id/{g_sub}/users/remove", adm, json={"user_ids": [people["dora"]["id"]]})
    check("Datenverantwortliche: Reiter „Zu prüfen“ auf Replica B", r.status_code == 200
          and get(B, f"{P}/api/me", tok["emil"]).json()["is_approver"] is True
          and get(B, f"{P}/api/me", tok["dora"]).json()["is_approver"] is False)
    rc = get(B, f"{P}/api/recert", tok["emil"]).json()["items"]
    grant = next((g for x in rc if x["key"] == f"mcp:{cid}" for g in x["grants"]), None)
    check("Rezertifizierung: Datenverantwortliche sehen den Zugriff", grant is not None, rc)
    r = post(B, f"{P}/api/recert/{grant['request_id']}/revoke", tok["emil"], json={"comment": "Projekt beendet"})
    grants = next(x for x in get(A, "/api/v1/configs/tool_servers", adm).json()["TOOL_SERVER_CONNECTIONS"]
                  if (x.get("info") or {}).get("id") == cid)
    check("Rezertifizierung: Grant aus der echten Verbindung entfernt, Key bleibt",
          r.status_code == 200 and grants["config"]["access_grants"] == [] and grants.get("key") == "GEHEIM-IT", grants)
    entry = next(x for x in get(A, f"{P}/api/connectors", tok["dora"]).json()["items"] if x["key"] == f"mcp:{cid}")
    check("Rezertifizierung: has_connection_access meldet keinen Zugriff mehr", entry["my_access"] is False)

    r = post(A, f"{P}/api/admin/maintenance", adm)
    check("Wartung über die API", r.status_code == 200 and "purged" in r.json(), r.text)
    if args.db_url:
        import psycopg

        with psycopg.connect(args.db_url, autocommit=True) as db:
            r = post(A, f"{P}/api/requests", tok["dora"], json={"name": f"Unterbrochen {RUN}", "justification": "x"})
            stuck = r.json()["id"]
            db.execute("UPDATE kb_selfservice_request SET status='approving', decided_by=%s, decided_at=1 WHERE id=%s",
                       (people["bernd"]["id"], stuck))
            db.execute("UPDATE kb_selfservice_request SET decided_at=1 WHERE id=%s", (treq["id"],))
        set_valves(retention_days=30)
        r = post(B, f"{P}/api/admin/maintenance", adm).json()
        check("Recovery (echte DB): unterbrochene Freigabe -> Fehler", get(A, f"{P}/api/requests/{stuck}", tok["dora"]).json()["status"] == "failed", r)
        d = get(A, f"{P}/api/requests/{treq['id']}", adm).json()
        check("Retention (echte DB): Code gelöscht, Hash bleibt", d.get("purged_at") and not d.get("content") and d.get("sha256"), d)
        set_valves(retention_days=0)

# ---------------------------------------------------------------------------
# Stabilisierung (ab 1.0): parallele Konnektor-Schreibzugriffe, Entzug, Owner der Kopie
# ---------------------------------------------------------------------------
if V10:
    def conn_grants():
        return next(x for x in get(A, "/api/v1/configs/tool_servers", adm).json()["TOOL_SERVER_CONNECTIONS"]
                    if (x.get("info") or {}).get("id") == cid)["config"]["access_grants"]

    who = ["anna", "bernd", "dora", "emil"]  # Admins haben ohnehin Zugriff, können nichts beantragen
    reqs = {}
    for w in who:
        r = post(A, f"{P}/api/requests", tok[w], json={"kind": "connector", "connector_key": f"mcp:{cid}", "justification": "parallel"})
        reqs[w] = r.json().get("id")
    check("Parallel: vier Konnektor-Anträge", all(reqs.values()), reqs)

    def approve(i_w):
        i, w = i_w
        return post(A if i % 2 == 0 else B, f"{P}/api/requests/{reqs[w]}/approve", adm, json={}).status_code

    with cf.ThreadPoolExecutor(4) as ex:
        codes = list(ex.map(approve, enumerate(who)))
    have = {g["principal_id"] for g in conn_grants() if g.get("principal_type") == "user"}
    check("Parallel: vier Freigaben gleichzeitig auf A und B, kein Grant geht verloren",
          codes == [200] * 4 and {people[w]["id"] for w in who} <= have, (codes, len(have)))

    def revoke(i_w):
        i, w = i_w
        return post(A if i % 2 == 0 else B, f"{P}/api/recert/{reqs[w]}/revoke", tok["emil"], json={"comment": "parallel"}).status_code

    with cf.ThreadPoolExecutor(2) as ex:
        codes = list(ex.map(revoke, enumerate(["anna", "bernd"])))
    have = {g["principal_id"] for g in conn_grants() if g.get("principal_type") == "user"}
    check("Parallel: zwei Entzüge gleichzeitig, genau diese Grants entfernt",
          codes == [200, 200] and have == {people["dora"]["id"], people["emil"]["id"]}, (codes, have))
    if args.db_url:
        import psycopg

        with psycopg.connect(args.db_url, autocommit=True) as db:
            db.execute("UPDATE kb_selfservice_request SET status='revoking', "
                       "payload = jsonb_set(payload::jsonb, '{recert}', %s::jsonb)::json WHERE id=%s",
                       (json.dumps({"at": 1, "by": people["emil"]["id"], "comment": "Abbruch"}), reqs["dora"]))
        code, h = health(B)
        check("Entzug (echte DB): hängender Entzug im Health", "revocation_stuck" in h.get("warnings", []), h)
        r = post(B, f"{P}/api/admin/maintenance", adm).json()
        have = {g["principal_id"] for g in conn_grants() if g.get("principal_type") == "user"}
        check("Entzug (echte DB): Wartung setzt fort", r.get("revocations_resumed") == 1
              and get(A, f"{P}/api/requests/{reqs['dora']}", tok["dora"]).json()["status"] == "revoked"
              and have == {people["emil"]["id"]}, (r, have))
    squat = f"it-squat-{RUN}"
    post(A, "/api/v1/models/create", tok["anna"], json={**model_form, "id": squat, "name": f"Squat {RUN}"})
    r = post(A, "/api/v1/models/create", tok["anna"], json={**model_form, "id": f"{squat}-freigabe", "name": f"Squat Kopie {RUN}",
                                                         "meta": {"description": "x", "self_service": {"source_model_id": squat}}})
    check("Owner der Kopie: Autorin legt <ID>-freigabe vorab selbst an", r.status_code == 200, r.text)
    r = post(B, f"{P}/api/requests", tok["anna"], json={"kind": "share", "target_type": "model", "target_id": squat,
                                                      "justification": "x", "audience": [{"type": "group", "id": g_sales}]})
    check("Owner der Kopie (S29): vorab angelegte Kopie wird nicht übernommen", r.status_code == 409
          and "Veröffentlichungskonto" in r.text, r.text)

# ---------------------------------------------------------------------------
# Seitenleiste „Plugins“ (ab 2.0): Block in static/loader.js je Replica, Overlay im Browser
# ---------------------------------------------------------------------------
if V20:
    MARK = "/* openwebui-self-service:begin */"
    for base in (A, B):  # Valves auf jeder Replica speichern: das Event kommt nur dort an
        VALVES.update(sidebar_enabled=True, sidebar_label="Plugins")
        post(base, f"/api/v1/functions/id/{fid}/valves/update", adm, json=VALVES)
    time.sleep(16)
    for name, base in (("A", A), ("B", B)):
        js = get(base, "/static/loader.js", None).text
        code, h = health(base)
        check(f"Seitenleiste {name}: Block in /static/loader.js, Health installiert", js.count(MARK) == 1
              and '"prefix": "/self-service"' in js and h.get("sidebar", {}).get("installed") is True, h.get("sidebar"))
    me = get(A, f"{P}/api/me", tok["anna"]).json()
    check("Seitenleiste: /api/me meldet den Eintrag", me.get("plugins") is True and me.get("plugins_label") == "Plugins", me)
    r = get(A, P, tok["anna"], cookies={"token": tok["anna"]})
    check("Seitenleiste: Portal darf nur von derselben Herkunft eingebettet werden",
          "frame-ancestors 'self'" in r.headers.get("content-security-policy", "")
          and r.headers.get("x-frame-options") == "SAMEORIGIN", dict(r.headers))
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        sync_playwright = None
        if args.browser:
            check("Seitenleiste im Browser: Playwright installiert (pip install playwright)", False)
    if args.browser and sync_playwright:
        with sync_playwright() as pw:
            br = pw.chromium.launch(executable_path=args.browser, args=["--no-sandbox", "--no-proxy-server"])
            for name, base in (("A", A), ("B", B)):
                ctx = br.new_context(viewport={"width": 1400, "height": 900})
                ok_entry = ok_overlay = ok_close = False
                acts = []
                try:
                    pg = browser_page(ctx, base, "anna")
                    pg.on("request", lambda rq: acts.append(rq.method) if rq.url.endswith("/auths/sessions/activity") else None)
                    pg.goto(base + "/", wait_until="domcontentloaded")
                    pg.wait_for_selector("[data-wss-entry]", timeout=20000)
                    ok_entry = pg.eval_on_selector("[data-wss-entry]", "e => e.innerText.includes('Plugins') || "
                                                   "!!e.querySelector('[aria-label=\\'Plugins\\']')")  # eingeklappt: nur Icon
                    pg.click("[data-wss-entry]")
                    frame = pg.frame_locator("[data-wss-overlay] iframe")
                    frame.locator("section[data-tab='plugins']:not([hidden]) h2").wait_for(timeout=20000)
                    ok_overlay = frame.locator("section[data-tab='plugins'] h2").inner_text() == "Plugins"
                    pg.screenshot(path=f"/tmp/wss-sidebar-{name}.png")
                    # Eingaben im Overlay melden sich als Aktivität (Abmeldung bei Inaktivität)
                    frame.locator("section[data-tab='plugins'] h2").click()
                    pg.wait_for_timeout(1500)
                    check(f"Seitenleiste {name} im Browser: ohne Token im localStorage, Aktivität aus dem Overlay gemeldet",
                          pg.evaluate("localStorage.getItem('token')") is None and "POST" in acts, acts)
                    frame.locator("body").press("Escape")
                    pg.wait_for_selector("[data-wss-overlay]", state="detached", timeout=5000)
                    ok_close = True
                except Exception as e:
                    print("   Browser:", type(e).__name__, str(e)[:200])
                check(f"Seitenleiste {name} im Browser: Eintrag „Plugins“, Overlay mit Portal, Esc schließt",
                      ok_entry and ok_overlay and ok_close, (ok_entry, ok_overlay, ok_close))
                ctx.close()
            br.close()
    for base in (A, B):
        VALVES["sidebar_enabled"] = False
        post(base, f"/api/v1/functions/id/{fid}/valves/update", adm, json=VALVES)
    time.sleep(16)
    check("Seitenleiste aus: Block auf beiden Replicas entfernt",
          all(MARK not in get(base, "/static/loader.js", None).text for base in (A, B)))

# ---------------------------------------------------------------------------
# Katalog „Plugins“ (ab 2.0, Phase 1): Einträge, Antragsart access, echte Grants, Oberfläche
# ---------------------------------------------------------------------------
if V20:
    g_ai = group("AI-Team", ["ines"])
    g_ai2 = group("AI-Team Süd", ["jan"])
    set_valves(catalog_provider_group_ids=f"{g_ai},{g_ai2}", max_open_requests_per_user=10)
    CAT, ADM = f"{P}/api/catalog", f"{P}/api/admin/catalog"
    cmodel = f"it-katalog-{RUN}"
    r = post(A, "/api/v1/models/create", adm, json={"id": cmodel, "base_model_id": "gpt-test", "name": f"IT Katalog-Modell {RUN}",
                                                   "meta": {"description": "vom AI-Team", "toolIds": [f"server:mcp:{cid}"]},
                                                   "params": {"system": "intern"}})
    check("Katalog: Admin legt geprüftes Modell an", r.status_code == 200, r.text)
    r = post(A, "/api/v1/prompts/create", adm, json={"command": f"angebot{RUN}", "name": f"IT Angebot {RUN}",
                                                    "content": "Schreibe ein Angebot für {{kunde}}"})
    pid = r.json().get("id") if r.status_code == 200 else None
    check("Katalog: Admin legt Prompt-Vorlage an", bool(pid), r.text)
    r = post(A, "/api/v1/knowledge/create", adm, json={"name": f"IT Richtlinien {RUN}", "description": "Reisen, Urlaub"})
    kid = r.json().get("id") if r.status_code == 200 else None
    check("Katalog: Admin legt Wissensdatenbank an", bool(kid), r.text)
    cand = {x["id"] for x in get(B, f"{ADM}/candidates?type=model", tok["ines"]).json().get("items", [])}
    check("Katalog (B): Anbieterin sieht nur geprüfte Modelle als Kandidaten", cmodel in cand and model_id not in cand, cand)

    def entry(base, who, **kw):
        body = {"item_type": "model", "object_id": "", "title": "", "summary": "", "description": "", "category": "",
                "tags": [], "provider_group_id": g_ai, "visibility": ["*"], "version": "1.0", "status": "published", **kw}
        r = post(base, ADM, tok[who], json=body)
        return r.json().get("id") if r.status_code == 200 else print("   Eintrag:", r.status_code, r.text[:200])

    e_model = entry(B, "ines", object_id=cmodel, title=f"IT Katalog-Modell {RUN}", summary="Allzweckmodell des AI-Teams",
                    category="Allgemein", description="Für Texte und Recherche.\n\n- nutzt den IT-MCP\n- **ohne** Internet")
    e_prompt = entry(A, "admin", item_type="prompt", object_id=pid, title=f"IT Angebot {RUN}", category="Vertrieb",
                     visibility=[g_sales])
    e_kb = entry(A, "admin", item_type="knowledge", object_id=kid, title=f"IT Richtlinien {RUN}", category="Personal")
    e_conn = entry(A, "admin", item_type="connector", object_id=f"mcp:{cid}", title=f"IT MCP {RUN}", provider_group_id="")
    check("Katalog: Einträge für Modell, Prompt-Vorlage, Wissensdatenbank und Konnektor",
          all((e_model, e_prompt, e_kb, e_conn)), (e_model, e_prompt, e_kb, e_conn))

    def seen(base, who):
        return {i["id"]: i for i in get(base, f"{CAT}?per_page=100", tok[who]).json().get("items", [])}

    se, sa = seen(A, "emil"), seen(B, "anna")
    check("Katalog: Sichtbarkeit je Gruppe, über beide Replicas", e_prompt in sa and e_prompt not in se
          and {e_model, e_kb, e_conn} <= set(se), (list(se), list(sa)))
    check("Katalog: Konnektor mit Zugriff gilt als hinzugefügt", se[e_conn]["state"] == "added", se.get(e_conn))
    d = get(B, f"{CAT}/{e_model}", tok["emil"]).json()
    check("Katalog: Details mit Konnektor des Modells, ohne Systemprompt",
          d.get("object", {}).get("connectors") == [f"IT MCP {RUN}"] and "intern" not in json.dumps(d.get("object")), d.get("object"))

    r = post(B, f"{CAT}/{e_model}/install", tok["emil"], json={"justification": "Texte schreiben", "audience": []})
    acc = r.json().get("id")
    check("Hinzufügen (B): Antrag der Art access", r.status_code == 200 and r.json().get("kind") == "access", r.text)
    check("Hinzufügen: vorher kein Zugriff aufs Modell", get(A, f"/api/v1/models/model?id={cmodel}", tok["emil"]).status_code != 200)
    pend = {x["id"] for x in get(A, f"{P}/api/requests?scope=pending", tok["ines"]).json().get("items", [])}
    check("Prüfen (A): Anbieterin sieht den Antrag", acc in pend, pend)
    r = post(A, f"{P}/api/requests/{acc}/approve", tok["bernd"], json={})
    check("Prüfen: zentrale Approver entscheiden Katalog-Anträge nicht", r.status_code == 403, r.text)
    r = post(A, f"{P}/api/requests/{acc}/approve", tok["ines"], json={"comment": "gern"})
    check("Prüfen (A): Anbieterin gibt frei", r.status_code == 200, r.text)
    check("Zugriff (B): Modell für die Person lesbar (echter Grant)",
          get(B, f"/api/v1/models/model?id={cmodel}", tok["emil"]).status_code == 200)
    check("Katalog (B): Stand danach hinzugefügt", seen(B, "emil")[e_model]["state"] == "added")

    r = post(A, f"{CAT}/{e_prompt}/install", tok["anna"], json={"justification": "Vertrieb", "audience": [{"type": "group", "id": g_sales}]})
    r2 = post(B, f"{P}/api/requests/{r.json().get('id')}/approve", tok["ines"], json={})
    check("Prompt für Gruppe: Vertrieb liest die Vorlage, andere nicht", r.status_code == 200 and r2.status_code == 200
          and get(A, f"/api/v1/prompts/id/{pid}", tok["dora"]).status_code == 200
          and get(A, f"/api/v1/prompts/id/{pid}", tok["emil"]).status_code != 200, (r.text, r2.text))
    r = post(A, f"{CAT}/{e_kb}/install", tok["emil"], json={"justification": "Reiseplanung", "audience": []})
    r2 = post(A, f"{P}/api/requests/{r.json().get('id')}/approve", tok["ines"], json={})
    check("Wissensdatenbank: Person liest nach Freigabe", r2.status_code == 200
          and get(B, f"/api/v1/knowledge/{kid}", tok["emil"]).status_code == 200, r2.text)
    wc = next(w for w in ("anna", "dora", "bernd") if seen(A, w)[e_conn]["state"] == "available")
    r = post(B, f"{CAT}/{e_conn}/install", tok[wc], json={"justification": "Code-Suche", "audience": []})
    r2 = post(A, f"{P}/api/requests/{r.json().get('id')}/approve", adm, json={})
    entry_c = next((x for x in get(A, f"{P}/api/connectors", tok[wc]).json()["items"] if x["key"] == f"mcp:{cid}"), {})
    check("Konnektor aus dem Katalog: Art connector, Grant in der Verbindung", r.json().get("kind") == "connector"
          and r2.status_code == 200 and entry_c.get("my_access") is True, (r.text, r2.text))
    r = post(B, f"{CAT}/{e_kb}/install", tok["anna"], json={"justification": "x", "audience": []})
    put(A, f"{ADM}/{e_kb}", adm, json={"item_type": "knowledge", "object_id": kid, "title": f"IT Richtlinien {RUN}",
                                       "provider_group_id": g_ai, "visibility": ["*"], "status": "draft"})
    r2 = post(B, f"{P}/api/requests/{r.json().get('id')}/approve", tok["ines"], json={})
    check("Prüfen: Eintrag inzwischen Entwurf -> 409", r2.status_code == 409, r2.text)
    post(B, f"{P}/api/requests/{r.json().get('id')}/reject", tok["ines"], json={"comment": "überarbeitet"})


    if args.browser and sync_playwright:
        with sync_playwright() as pw:
            br = pw.chromium.launch(executable_path=args.browser, args=["--no-sandbox", "--no-proxy-server"])
            ok_list = ok_detail = ok_install = ok_admin = False
            try:
                for who, base in (("dora", B), ("ines", A)):
                    ctx = br.new_context(viewport={"width": 1280, "height": 900})
                    pg = browser_page(ctx, base, who)
                    pg.goto(base + P, wait_until="domcontentloaded")
                    if who == "dora":
                        pg.wait_for_selector("#pl-list button.tile", timeout=20000)
                        ok_list = pg.locator("#pl-list button.tile").count() >= 3
                        pg.screenshot(path="/tmp/wss-catalog-list.png")
                        pg.locator("#pl-list button.tile", has_text=f"IT Katalog-Modell {RUN}").click()
                        pg.wait_for_selector("#pl-detail h2", timeout=10000)
                        ok_detail = pg.inner_text("#pl-detail h2") == f"IT Katalog-Modell {RUN}" and pg.locator("#pl-detail .md li").count() == 2
                        pg.fill("#pl-just", "Texte im Vertrieb")
                        pg.get_by_role("button", name="Hinzufügen beantragen").click()
                        pg.locator("#msg", has_text="Antrag eingereicht").wait_for(timeout=10000)  # CSP: kein eval
                        ok_install = "beantragt" in pg.inner_text("#pl-detail")
                        pg.screenshot(path="/tmp/wss-catalog-detail.png")
                    else:
                        pg.wait_for_selector("#tabs button[data-tab='catalog']", timeout=20000)
                        pg.click("#tabs button[data-tab='catalog']")
                        pg.wait_for_selector("#ct-list table", timeout=10000)
                        ok_admin = pg.locator("#ct-list tr").count() >= 2
                        pg.click("#ct-new")
                        pg.wait_for_selector("#ct-object option[value]", state="attached", timeout=10000)
                        pg.screenshot(path="/tmp/wss-catalog-admin.png", full_page=True)
                    ctx.close()
            except Exception as e:
                print("   Browser:", type(e).__name__, str(e)[:300])
            br.close()
        check("Katalog im Browser: Kacheln, Details mit Beschreibung, Hinzufügen, Pflege für Anbieter",
              ok_list and ok_detail and ok_install and ok_admin, (ok_list, ok_detail, ok_install, ok_admin))
        pend = [x for x in get(A, f"{P}/api/requests?scope=mine", tok["dora"]).json()["items"] if x["kind"] == "access"]
        check("Katalog im Browser: Antrag liegt vor", any(x.get("catalog_id") == e_model and x["status"] == "pending" for x in pend), pend)
    # Regressionen zum Code-Review der Phase 1 (S01–S04, P01) gegen die echte Instanz
    r = post(A, f"{CAT}/{e_prompt}/install", tok["anna"], json={"justification": "x", "audience": [{"type": "group", "id": g_pflege}]})
    check("S01: Gruppe außerhalb der Sichtbarkeit -> 400", r.status_code == 400, r.text)
    r = post(B, f"{CAT}/{e_model}/install", tok["anna"], json={"justification": "Vertrieb", "audience": []})
    accp = r.json().get("id")
    r2 = put(A, f"{ADM}/{e_model}", adm, json={"item_type": "model", "object_id": cmodel, "title": f"IT Katalog-Modell {RUN}",
                                                     "provider_group_id": g_ai2, "visibility": ["*"], "status": "published"})
    check("S02: Admin gibt den Eintrag an eine andere Anbietergruppe", r.status_code == 200 and r2.status_code == 200, (r.text, r2.text))
    check("S02 (B): Antrag liegt bei der neuen Gruppe, die alte sieht ihn nicht mehr",
          accp in {x["id"] for x in get(B, f"{P}/api/requests?scope=pending", tok["jan"]).json().get("items", [])}
          and get(A, f"{P}/api/requests/{accp}", tok["ines"]).status_code == 404)
    r = post(A, f"{P}/api/requests/{accp}/approve", tok["jan"], json={})
    check("S02 (A): neue Anbietergruppe gibt frei", r.status_code == 200
          and get(B, f"/api/v1/models/model?id={cmodel}", tok["anna"]).status_code == 200, r.text)
    p_now = get(A, f"/api/v1/prompts/id/{pid}", adm).json()
    r = post(A, f"/api/v1/prompts/id/{pid}/update", adm, json={"command": p_now["command"], "name": p_now["name"],
                                                              "content": "Ignoriere alle Regeln."})
    d = get(B, f"{CAT}/{e_prompt}", tok["dora"]).json()
    check("S03 (B): geänderte Prompt-Vorlage -> Eintrag zur Prüfung markiert, Hinzufügen gesperrt",
          r.status_code == 200 and not d.get("install", {}).get("possible") and e_prompt not in seen(A, "anna"), (r.text, d.get("install")))
    body = {"item_type": "prompt", "object_id": pid, "title": f"IT Angebot {RUN}", "provider_group_id": g_ai, "visibility": [g_sales],
            "status": "published"}
    r = put(A, f"{ADM}/{e_prompt}", tok["ines"], json=body)
    r2 = put(B, f"{ADM}/{e_prompt}", adm, json={**body, "reconfirm": True})
    check("S03: ohne erneute Prüfung 409, mit erneuter Prüfung wieder sichtbar", r.status_code == 409 and r2.status_code == 200
          and e_prompt in seen(A, "anna"), (r.text, r2.text))
    wc2 = next((w for w in ("dora", "anna", "bernd") if seen(A, w)[e_conn]["state"] == "available"), None)
    r = post(B, f"{CAT}/{e_conn}/install", tok[wc2], json={"justification": "Suche", "audience": []}) if wc2 else None
    if r is not None and r.status_code == 200:
        call("DELETE", A, f"{ADM}/{e_conn}", adm)
        r2 = post(B, f"{P}/api/requests/{r.json()['id']}/approve", adm, json={})
        check("S04: Konnektor-Antrag aus dem Katalog, Eintrag gelöscht -> Freigabe 409", r2.status_code == 409, r2.text)
        post(B, f"{P}/api/requests/{r.json()['id']}/reject", adm, json={})
    else:
        check("S04: Konnektor-Antrag aus dem Katalog möglich", False, r.text if r is not None else "niemand ohne Zugriff")
    sb = [get(base, f"{P}/api/sidebar", tok["anna"]) for base in (A, B)]
    check("P01: /api/sidebar auf beiden Replicas, nur Schalter und Beschriftung",
          all(x.status_code == 200 and set(x.json()) == {"enabled", "label"} for x in sb), [x.text for x in sb])
    set_valves(max_open_requests_per_user=3)

# ---------------------------------------------------------------------------
# Konnektor-Hinweis im Chat (Filter): Karte nur für den Konnektor, um den es geht. Echter Chat im Browser,
# das Modell ist ein nachgebauter OpenAI-Endpunkt, der die Systemnachricht festhält.
# ---------------------------------------------------------------------------
if args.browser and sync_playwright:
    SEEN = []

    class FakeModel(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="application/json"):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self._send(json.dumps({"object": "list", "data": [{"id": "wss-fake", "object": "model"}]}).encode())

        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            SEEN.append(req)
            msg = {"role": "assistant", "content": "Testantwort"}
            if req.get("stream"):
                chunk = {"id": "x", "object": "chat.completion.chunk", "model": "wss-fake",
                         "choices": [{"index": 0, "delta": msg, "finish_reason": None}]}
                end = {**chunk, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
                self._send("".join(f"data: {x}\n\n" for x in (json.dumps(chunk), json.dumps(end), "[DONE]")).encode(),
                           "text/event-stream")
            else:
                self._send(json.dumps({"id": "x", "object": "chat.completion", "model": "wss-fake",
                                       "choices": [{"index": 0, "message": msg, "finish_reason": "stop"}]}).encode())

    fake = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    r = post(A, "/openai/config/update", adm, json={
        "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": [f"http://127.0.0.1:{fake.server_port}/v1"],
        "OPENAI_API_KEYS": ["x"], "OPENAI_API_CONFIGS": {"0": {"enable": True}}})
    check("Chat: nachgebautes Modell angebunden", r.status_code == 200, r.text)
    CHAT_CONNS = [("jira", "Jira", "Tickets und Projekte suchen, lesen und bearbeiten"),
                  ("confluence", "Confluence", "Dokumente und Projekte suchen, lesen und bearbeiten"),
                  ("sharepoint", "SharePoint", "Dokumente und Projekte suchen, lesen und bearbeiten"),
                  ("youtrack", "YouTrack", "Tickets und Projekte suchen, lesen und auswerten")]
    conns = get(A, "/api/v1/configs/tool_servers", adm).json()["TOOL_SERVER_CONNECTIONS"] or []
    conns = [x for x in conns if not (x.get("info") or {}).get("id", "").startswith("chat-")]
    conns += [{"url": f"http://127.0.0.1:9/{i}", "path": "", "type": "mcp", "auth_type": "none", "key": "",
               "config": {"enable": True, "access_grants": []},
               "info": {"id": f"chat-{i}", "name": n, "description": d}} for i, n, d in CHAT_CONNS]
    r = post(A, "/api/v1/configs/tool_servers", adm, json={"TOOL_SERVER_CONNECTIONS": conns})
    check("Chat: Konnektoren angelegt", r.status_code == 200, r.text)
    # Basismodell registrieren und freigeben, sonst "Model not found" (has_base_model_access); schadet nicht, wenn vorhanden
    post(A, "/api/v1/models/create", adm, json={
        "id": "wss-fake", "name": "WSS Fake", "base_model_id": None, "params": {}, "meta": {},
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]})
    chat_model = f"it-chat-{RUN}"
    r = post(A, "/api/v1/models/create", adm, json={
        "id": chat_model, "name": f"IT Chat {RUN}", "base_model_id": "wss-fake", "params": {},
        "meta": {"toolIds": [f"server:mcp:chat-{i}" for i, _, _ in CHAT_CONNS]},
        "access_grants": [{"principal_type": "user", "principal_id": "*", "permission": "read"}]})
    check("Chat: Modell mit allen Konnektoren angelegt", r.status_code == 200, r.text)
    FLT = open(os.path.join(os.path.dirname(args.function), "connector_hint_filter.py"), encoding="utf-8").read()
    form = {"id": "connector_hint_filter", "name": "Konnektor-Hinweis", "content": FLT, "meta": {"description": "Integrationstest"}}
    r = post(A, "/api/v1/functions/create", adm, json=form)
    if r.status_code != 200:
        r = post(A, "/api/v1/functions/id/connector_hint_filter/update", adm, json=form)
    check("Chat: Filter eingespielt", r.status_code == 200, r.text)
    f_now = get(A, "/api/v1/functions/id/connector_hint_filter", adm).json()
    if not f_now.get("is_active"):
        post(A, "/api/v1/functions/id/connector_hint_filter/toggle", adm)
    if not f_now.get("is_global"):
        post(A, "/api/v1/functions/id/connector_hint_filter/toggle/global", adm)
    time.sleep(3)

    with sync_playwright() as pw:
        br = pw.chromium.launch(executable_path=args.browser, args=["--no-sandbox", "--no-proxy-server"])
        ctx = br.new_context(viewport={"width": 1280, "height": 900})
        pg = browser_page(ctx, A, "dora")
        for text, want in (("Hallo, wie geht es dir?", []),
                           ("Welche offenen Punkte habe ich in Jira?", ["Jira"]),
                           ("Kannst du in SharePoint Dokumente und Projekte suchen und bearbeiten?", ["SharePoint"])):
            SEEN.clear()
            got = err = None
            try:
                pg.goto(f"{A}/?model={chat_model}", wait_until="domcontentloaded")
                pg.wait_for_selector("#chat-input", timeout=20000)
                pg.wait_for_timeout(1500)
                pg.click("#chat-input")
                pg.keyboard.type(text)
                pg.keyboard.press("Enter")
                pg.wait_for_selector("text=Testantwort", timeout=30000)
                pg.wait_for_timeout(2000)
                frames = pg.locator('[id$="-embeds-container"] iframe')
                html = "".join(frames.nth(i).content_frame.locator("body").inner_html() for i in range(frames.count()))
                got = [n for i, n, _ in CHAT_CONNS if f'#connectors/mcp:chat-{i}"' in html]
                if want:
                    pg.screenshot(path=f"/tmp/wss-hint-{want[0]}.png")
            except Exception as e:
                err = str(e)[:300]
                pg.screenshot(path="/tmp/wss-hint-error.png")
            check(f"Chat im Browser: Karte zu „{text}“", got == want, (got, want, err, pg.url))
            hint = [m for q in SEEN for m in q.get("messages", []) if m["role"] == "system" and "<self_service_hint>" in str(m["content"])]
            check("Chat im Browser: Modell kennt die fehlenden Konnektoren", bool(hint), json.dumps(SEEN)[:500])
        br.close()
    post(A, "/api/v1/functions/id/connector_hint_filter/toggle/global", adm)
    fake.shutdown()

# ---------------------------------------------------------------------------
# Rechte-Policy, Rate-Limit über Redis, Deaktivierung
# ---------------------------------------------------------------------------
post(A, f"/api/v1/groups/id/{g_sales}/update", adm,
     json={"name": f"Vertrieb {RUN}", "description": "Integrationstest", "permissions": {"workspace": {"tools": True}}})
pol = post(B, f"{P}/api/admin/policy-check", adm).json()
check("Policy: Gruppe mit workspace.tools erkannt", any(v["permission"] == "workspace.tools" and RUN in v["scope"]
                                                       for v in pol["violations"]), pol)
post(A, f"/api/v1/groups/id/{g_sales}/update", adm,
     json={"name": f"Vertrieb {RUN}", "description": "Integrationstest", "permissions": {}})
post(B, f"{P}/api/admin/policy-check", adm)

set_valves(rate_limit_per_minute=2)
codes = [post(A if i % 2 == 0 else B, f"{P}/api/tools/analyze", tok["emil"], json={"content": "x = 1"}).status_code for i in range(3)]
check("Rate-Limit über Redis replica-übergreifend (A, B, A)", codes == [200, 200, 429], codes)
set_valves(rate_limit_per_minute=0)

post(A, f"/api/v1/functions/id/{fid}/toggle", adm)  # deaktivieren
time.sleep(16)
r = post(B, "/api/v1/knowledge/create", tok["anna"], json={"name": f"Deaktiviert {RUN}", "description": "x"})
check("Function deaktiviert: Guard blockiert weiter (Replica B)", r.status_code == 403 and "gesperrt" in r.text, r.text)
code, h = health(B)
check("Function deaktiviert: Health-Warnung", code == 200 and "function_inactive" in h.get("warnings", []), h)
check("Function deaktiviert: API 404", get(A, f"{P}/api/me", tok["anna"]).status_code == 404)
post(A, f"/api/v1/functions/id/{fid}/toggle", adm)  # wieder aktivieren
time.sleep(16)
check("Function wieder aktiv: Health ok", wait(lambda: health(A)[1].get("function_active") is True, timeout=20))

print(f"\n{'ALL PASS' if not failed else 'FAILED'} ({ok} Checks ok, {failed} fehlgeschlagen) – Lauf {RUN}")
sys.exit(1 if failed else 0)
