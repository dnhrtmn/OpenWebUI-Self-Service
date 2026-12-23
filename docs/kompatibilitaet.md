# Kompatibilität

Mindestversion und einziges Testziel ab 2.1.1: Open WebUI 0.14.3 (Smoke-Test, CI und Integrationstest mit zwei Replicas, PostgreSQL, Redis und Browser), siehe [integrationstests.md](integrationstests.md). Ältere Versionen werden nicht mehr unterstützt, die Rückfälle für 0.13 und 0.14.0 sind ausgebaut. Bis 2.1.0 waren 0.13.x und 0.14.0 unterstützt.

Geprüft gegen den Quellcode des Tags `v0.14.3` von Open WebUI und gegen eine laufende Instanz.

## Änderungen von 0.14.0 zu 0.14.3

Grund für 2.1.1. Wer eine Testumgebung mit 2.1.0 auf Open WebUI 0.14.0 betreibt, aktualisiert beides gemeinsam ([betrieb.md](betrieb.md#update-auf-211-open-webui-0143)).

| Thema | 0.14.0 | 0.14.3 | Folge für die Function |
|---|---|---|---|
| Token im Browser | `localStorage.token`, dazu HttpOnly-Cookie `token` | kein Token im localStorage (wird beim Laden gelöscht), Zugangstoken im Speicher, HttpOnly-Cookies `token` und `refresh_token` | ab 2.1.1 melden sich Portal und Seitenleiste per Cookie an; 2.1.0 leitet das Portal auf `/` um, der Eintrag in der Seitenleiste fehlt |
| Lebensdauer Zugangstoken | wie `JWT_EXPIRES_IN` | 15 Minuten (`ACCESS_TOKEN_MAX_AGE`), Erneuerung im Browser über `/api/v1/auths/sessions/refresh/browser` mit Browser-Schlüssel | Portal im Overlay lässt bei `401` über `window.parent.fetch` erneuern und wiederholt einmal; als eigene Seite über die Startseite |
| CSRF | keine Prüfung durch Open WebUI | Middleware: Schreibaufrufe mit Session-Cookie nur von derselben Herkunft | eigene Prüfung `_require_write_auth` (Bearer oder gleiche Herkunft) passt dazu |
| Abmeldung bei Inaktivität | gibt es nicht | `BROWSER_SESSION_IDLE_TIMEOUT`, Aktivität über `POST /api/v1/auths/sessions/activity` und Kanal `webui-session` | Portal meldet eigene Eingaben (Eingaben im iframe sieht Open WebUI nicht) |
| Archivieren | gibt es nicht | `archived_at` am Konto, Events `user.archived`, `user.restored` | offene Anträge archivierter Konten werden zurückgezogen, Archivierte zählen nicht als Prüfende |
| Neue Rechte | | `features.canvas`, `features.artifacts`, `features.tether`, `sharing.canvas`, `sharing.public_canvas`, `sharing.artifacts`, `sharing.public_artifacts` | Compliance-Check prüft Tether und das Teilen von Canvas und Artifacts, sobald die Funktion global an ist |
| Chat-Built-in Tools | `create_tool` | `manage_tool` (über `create_new_tools`, prüft weiter `workspace.tools`) | kein Einfluss: „Tools nur einreichen“ bleibt dicht |
| Genutzte interne Schnittstellen | | Signaturen unverändert, `Skills.get_skills` mit neuem optionalem `defer_content` | kein Einfluss, Aufruf ohne Argumente |
| FastAPI | 0.163.2 | 0.163.2 | |

## Verhalten von Open WebUI 0.14.3, auf das sich die Function stützt

| Thema | Verhalten in 0.14.3 | Folge für die Function |
|---|---|---|
| Events beim Aktivieren und Deaktivieren | `function.enabling`, `function.disabling` | Init bzw. Abbau der Routen und des Seitenleisten-Eintrags |
| Teams | Access-Grant-Typ `team` (`ENABLE_TEAMS`), Modul `open_webui.models.teams` | Teams werden als Zielgruppe angeboten |
| FastAPI | 0.163.2, eingebundene Router werden gekapselt (`_IncludedRouter`) | Routensuche durchläuft auch gekapselte Router |
| Ort der Functions im UI | Admin-Panel → Functions (`/admin/functions`) | nur Installationsanleitung |
| Chat-Built-ins legen Modelle und Skills an | über die Router-Funktionen `create_new_model` und `create_new_skill` in Python (`tools/builtin.py`), also mit deren Rechteprüfung, aber ohne HTTP-Route | kein Einfluss: ohne `workspace.models`/`workspace.skills` scheitern sie, ohne Sharing-Recht bleiben die Objekte privat; Tools über `manage_tool` scheitern ohne `workspace.tools` |
| `POST /api/v1/knowledge/create` | einziger Weg für Nicht-Admins, eine Wissensdatenbank anzulegen; `/external/knowledge/create` und `/external/source/create` nur für Admins | Guard greift |
| `create_new_tools(request, form_data, user, db)` | unverändert | bis 0.9 von der Tool-Freigabe genutzt, ab 1.0 nicht mehr |
| `Config.get(key, default)` | mit optionalem `db` | die Function liest die Zeile `tool_server.connections` selbst (`SELECT … FOR UPDATE`) und schreibt mit `Config.upsert(…, db=…)` |
| `create_new_skill(request, form_data, user, db)` | unverändert | Skill-Freigabe ruft ihn mit `db=None` auf, wie das Chat-Built-in |
| Skills im Chat | bei aktiven Skill-Built-ins bekommt das Modell alle zugänglichen Skills als verstecktes Tool-Ergebnis (`<available_skills>`, `utils/middleware.py`) | Grund für die Skill-Einreichung mit Admin-Prüfung |
| eigene Event-Namen in `publish_event` | abgelehnt | Benachrichtigung über die Inbox |
| Konnektoren (`tool_server.connections`) | `config.access_grants`, Prüfung per `has_connection_access` | Katalog und Freigabe |
| Modell mit Konnektor speichern | nur mit Zugriff auf alle hinterlegten Konnektoren | Autorengruppen brauchen selbst Zugriff |

## Genutzte interne Schnittstellen

| Modul | Verwendet |
|---|---|
| `open_webui.env` | `DATABASE_SCHEMA` |
| `app.state` (ab 2.0.0-phase1.2) | `wss_chat`: Schnittstelle für Filter, Action und Tool, erreichbar über `__request__.app.state` |
| Filter-Inlet (ab 2.0.0-phase1.2) | `__user__`, `__request__`, `__model__` (`info.meta.toolIds`), `__metadata__` (`task`), `__event_emitter__` (`embeds` mit HTML-Text, `notification`) |
| Tool (ab 2.1.0) | Rückgabe `(HTMLResponse inline, Kontext)`, Karten in `[id*="-tool-call-embed-"] iframe`; `tool_ids` im Body wertet Open WebUI erst nach den Filtern aus |
| Chat-Seite (ab 2.0.0-phase1.2) | Einbettungen in `[id$="-embeds-container"] iframe` mit `sandbox` ohne `allow-same-origin`; Nachricht `iframe:height` setzt die Höhe |
| Action (ab 2.0.0-phase1.2) | `body.messages` bis zur Antwort, `body.id`, `__request__`, `__model__`, `__event_call__` mit `request:elicitation` (`mode`, `message`, `requestedSchema`, `server_name`, `timeout_ms`; Antwort `action`, `content`) bzw. `input` mit `input.type = select`, `__event_emitter__` (`notification`, `status`) |
| `open_webui.config` (ab 2.0) | `STATIC_DIR`: Static-Verzeichnis, in dem `loader.js` liegt |
| `AccessGrants` (ab 2.0) | `get_accessible_resource_ids(user_id, resource_type, ids, permission, user_group_ids)`: Stand je Katalogeintrag in einer Abfrage je Typ |
| `Prompts`, `Tools`, `Knowledges`, `Models`, `Skills` (ab 2.0) | `get_prompt_by_id`, `get_prompts`, `get_tool_by_id`, `get_tools(defer_content=True)`, `get_knowledge_by_id`, `get_knowledge_bases`, `get_model_by_id`, `get_all_models`, `get_skill_by_id`, `get_skills`: Objekte zum Katalog. Ressourcentypen der Grants: `model`, `skill`, `prompt`, `knowledge`, `tool` |
| `open_webui.events` | `publish_event` mit `EVENTS.KNOWLEDGE_CREATED`, `MODEL_CREATED`, `MODEL_ACCESS_UPDATED`, `SKILL_UPDATED`, `CONFIG_TOOL_SERVERS_UPDATED`, für Katalogzugriffe auch `PROMPT_ACCESS_UPDATED`, `KNOWLEDGE_ACCESS_UPDATED`, `TOOL_ACCESS_UPDATED`; empfangen (Namen aus `EVENTS`): `function.enabling`, `function.disabling`, `function.valves_updated`, `function.updated`, `model.updated`, `skill.updated`, `config.tool_servers.updated`, `user.permissions_updated`, `group.updated`, `group.created`, `user.archived` |
| `open_webui.config` (optional) | `DEFAULT_USER_PERMISSIONS` (Compliance-Check) |
| `open_webui.internal.db` | `get_async_db_context`, `engine` |
| `open_webui.models.access_grants` | `AccessGrants.grant_access`, `AccessGrants.revoke_access` (ab 0.7; `set_access_grants` wird nicht mehr genutzt) |
| `open_webui.models.config` | `Config.get`, `Config.upsert` (Schlüssel `tool_server.connections`, lesend `user.permissions`), `Config.persistent_enabled_for` |
| `open_webui.models.functions` | `Functions.get_function_by_id`, `Functions.get_function_valves_by_id` |
| `open_webui.models.groups` | `Groups.get_groups_by_member_id`, `get_group_user_ids_by_id` (beide mit `include_inherited=True`), `get_all_groups`, `add_users_to_group` |
| `open_webui.models.knowledge` | `KnowledgeForm`, `Knowledges.insert_new_knowledge`, `Knowledges.get_knowledge_by_id`, ORM-Klasse `Knowledge` (Abgleich, optional) |
| `open_webui.models.models` | `Models.get_models`, `get_all_models`, `get_model_by_id`, `update_model_updated_at_by_id`; ab 0.8 `ModelForm`, `Models.insert_new_model`, `Models.update_model_by_id` (legt einen Historien-Eintrag an) |
| `open_webui.models.notifications` | `insert_notifications`, `emit_changes` |
| `open_webui.models.skills` | `SkillForm`, `Skills.get_skills`, `get_skill_by_id`, `get_skill_by_name` |
| `open_webui.models.teams` | `Teams.get_teams_by_member_id`, `Teams.get_all_teams` |
| `open_webui.models.users` | `Users.get_user_by_id`, `Users.get_users` (Filter `roles` und `archived`), `Users.get_users_by_user_ids`, Feld `archived_at` |
| `open_webui.routers.knowledge` | `create_new_knowledge` (Guard), `embed_knowledge_base_metadata` |
| `open_webui.routers.skills` | `create_new_skill` (Skill-Freigabe) |
| `open_webui.utils.access_control` | `has_access`, `has_connection_access`, `migrate_access_control`, `fill_missing_permissions` (optional) |
| `app.state.redis` (optional) | Rate-Limit über alle Replicas |
| `open_webui.utils.auth` | `bearer_security`, `get_current_user`, `get_verified_user` (lesen ohne Header das Cookie `token`) |
| `open_webui.models.config` (ab 2.1.1) | `Config.get` für `tether.enable`, `canvas.enable`, `artifacts.enable` (Compliance-Check) |
| Browser (ab 2.1.1) | Cookie `token` (HttpOnly), `POST /api/v1/auths/sessions/activity`, `BroadcastChannel("webui-session")` mit `activity`, `login`, `logout`, `window.parent.fetch` von Open WebUI (erneuert die Sitzung) |
| `open_webui.utils.plugin` | `extract_frontmatter` (reiner Textparser, optional) |
| `open_webui.utils.skill_files` | `frontmatter` (YAML-Frontmatter per `safe_load`, optional, sonst eigener Parser) |

## Upgrade-Checkliste

Vor jedem Upgrade von Open WebUI:

1. **Create-Endpunkt Wissensdatenbanken:** Heißt er noch `POST /api/v1/knowledge/create`, und ist er weiterhin der einzige Weg für Nicht-Admins, eine Wissensdatenbank anzulegen? (`grep -rn "insert_new_knowledge\|create_new_knowledge" backend/open_webui`, auch in `tools/builtin.py`; die Routen unter `/external/` müssen Admins vorbehalten bleiben)
2. **Berechtigungen:** Gibt es inzwischen eigene „Anlegen“-Rechte? Hängt das Anlegen von Tools und Skills weiterhin an `workspace.tools`/`workspace.tools_import` bzw. `workspace.skills`/`workspace.skills_import`, auch in den Chat-Built-ins? Gelten die Sharing-Rechte weiterhin beim Anlegen, Importieren und Ändern von Modellen?
3. **Skills:** Bekommt das Modell weiterhin alle zugänglichen Skills automatisch angeboten (verstecktes Tool-Ergebnis `<available_skills>`, `utils/middleware.py`)? Hat sich das Dateiformat (`SkillFile`: `path`, `content`, `encoding`) oder die Eindeutigkeit von ID und Name geändert?
4. **Signaturen:** Die Schnittstellen aus der Tabelle oben auf geänderte Parameter prüfen, besonders `create_new_skill`, `AccessGrants.grant_access`, `AccessGrants.revoke_access` und `Config.upsert(…, db=…)`. Die Tabelle `config` muss weiterhin eine Zeile je Schlüssel (`key`, `value`) haben, sonst greift die Zeilensperre für Konnektor-Freigaben nicht.
5. **Konnektoren:** Liegen Verbindungen weiterhin unter `tool_server.connections` mit `config.access_grants` und `info.id`? Lesen die Zugriffsprüfungen in `utils/tools.py` und `routers/tools.py` die Config weiterhin bei jedem Aufruf? Bilden Modelle Konnektoren weiterhin als `server:mcp:<id>` bzw. `server:<id>` in `meta.toolIds` ab?
6. **Event-Namen und Rechte:** Gibt es die empfangenen Events noch unter denselben Attributen in `EVENTS` (Tabelle oben)? Ein fehlendes Attribut bricht die Event-Verarbeitung ab. Gibt es neue Rechte unter `workspace.*` oder `sharing.*`, die in die Policy gehören?
7. **Event-Namen (Katalog):** Katalog in `backend/open_webui/events.py` auf Umbenennungen prüfen (`function.*`, `system.startup.completed`, `model.*`, `skill.*`).
8. **FastAPI-Version:** In `pyproject.toml` nachsehen und den Smoke-Test mit genau dieser Version ausführen.
9. **Frontend:** Fehlermeldung von `createNewKnowledge` wird weiterhin als Toast angezeigt (`KnowledgeEditor.svelte`)?
10. **Anmeldung im Browser (ab 2.1.1):** Setzt Open WebUI weiterhin das HttpOnly-Cookie `token` bei jeder Erneuerung (`utils/sessions.py`, `set_browser_cookies`), und liest `get_current_user` es ohne Authorization-Header? Gibt es `POST /api/v1/auths/sessions/activity`, den Kanal `webui-session` mit `activity`/`login`/`logout` und den fetch-Wrapper im Root-Layout, der bei `401` erneuert? Lässt die CSRF-Middleware (`utils/asgi_middleware.py`) Schreibaufrufe mit `Sec-Fetch-Site: same-origin` durch?
11. **Seitenleiste (ab 2.0):** Lädt `index.html` weiterhin `/static/loader.js`, und kopiert `config.py` die Datei beim Start neu? Gibt es in der Seitenleiste noch `#sidebar`, den Link `a[href="/workspace"]` (sonst `/notes`, `#sidebar-search-button`, `#sidebar-new-chat-button`) und den Schalter `button[aria-label^="Open Sidebar"]`? Der Integrationstest mit `--browser` prüft das eingeklappt und ausgeklappt.
12. **Katalog (ab 2.0):** Heißen die Ressourcentypen in `access_grant` weiterhin `model`, `skill`, `prompt`, `knowledge`, `tool`? Gibt es `get_accessible_resource_ids` noch mit derselben Signatur? Reicht ein Lese-Grant weiterhin, damit Modell, Skill, Prompt-Vorlage, Wissensdatenbank und Tool im Chat erscheinen?
13. **Chat-Hinweis (ab 2.0.0-phase1.2):** Erscheint die Karte aus dem Ereignis `embeds` weiterhin an der Antwort (Container-ID endet auf `-embeds-container`), und öffnet „Zugriff beantragen“ das Overlay? Bekommen Filter weiterhin `__request__`, `__model__` und `__metadata__.task`, Actions weiterhin `__request__` und `__event_call__`? Zeigt `Chat.svelte` das Ereignis `request:elicitation` weiterhin mit `ElicitationDialog` an, liest es `requestedSchema` (camelCase) mit `oneOf`, und liefert es `{action, content}` zurück? Sonst Action-Valve `form = simple`. Wird der Systemprompt des Modells weiterhin vor eine vorhandene Systemnachricht gesetzt (`add_or_update_system_message`), statt sie zu ersetzen?
14. **Integrationstest:** `tests/integration/run_integration.py` gegen die neue Version in der Testumgebung, siehe [integrationstests.md](integrationstests.md).
15. **Dev-System:** Upgrade einspielen, Log auf `bereit unter` und auf die Meldung `Core-Handler create_new_knowledge nicht gefunden` prüfen, Health-Endpunkt muss `ok` liefern, Abnahmetest aus [installation.md](installation.md#5-abnahmetest) durchführen.
