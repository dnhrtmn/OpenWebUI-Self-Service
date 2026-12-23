# API

Alle Pfade gelten für den Standard-`route_prefix` `/self-service`. Authentifizierung wie bei Open WebUI (Cookie der Browser-Sitzung bzw. `Authorization: Bearer <token>` oder API-Key). Schreibende Aufrufe (`POST`, `PUT`, `DELETE`) verlangen den Bearer-Header oder kommen aus einer Seite derselben Herkunft (ab 2.1.1, Fetch Metadata), sonst `403 Invalid request origin`. Ist die Function deaktiviert oder `portal_enabled` aus, antworten alle API-Pfade außer `/api/health` mit `404`. Der Guard bleibt aktiv.

## Übersicht

| Methode | Pfad | Wer | Zweck |
|---|---|---|---|
| GET | `/self-service` | angemeldete Nutzer:innen | Portal (HTML), sonst Redirect auf `/`. `#review` öffnet direkt „Zu prüfen“. |
| GET | `/kb-antrag` | alle | Weiterleitung aufs Portal (nur wenn `route_prefix` abweicht) |
| GET | `/self-service/api/me` | angemeldete Nutzer:innen | Rollen, wählbare Zielgruppen, aktive Antragsarten, Limits |
| GET | `/self-service/api/my-items` | angemeldete Nutzer:innen | eigene Workspace-Modelle und Skills mit aktueller Freigabe und Kennzeichen `shareable` |
| GET | `/self-service/api/health` | alle, ohne Anmeldung | Zustand für Readiness und Monitoring, siehe [sicherheit.md](sicherheit.md#health-endpunkt-und-readiness) |
| GET | `/self-service/api/admin/status` | Admins | Health plus Valve-Fehler, Policy-Abweichungen, Anzahl `approving` |
| POST | `/self-service/api/admin/policy-check` | Admins | Compliance-Check der Rechte sofort ausführen |
| GET | `/self-service/api/requests?scope=mine&page=1&per_page=20` | angemeldete Nutzer:innen | eigene Anträge, seitenweise, ohne Inhalte |
| GET | `/self-service/api/requests?scope=pending&page=1&per_page=20` | alle, die etwas entscheiden: Approver (zentral, Fachbereich), Datenverantwortliche, Anbietergruppe, Admins; sonst `403` | offene und fehlgeschlagene Anträge der Arten, die die Person entscheiden darf, seitenweise, ohne Inhalte |
| GET | `/self-service/api/requests/{id}` | Antragsteller:in, Prüfende | ein Antrag mit Tool-Code bzw. Skill-Dateien |
| POST | `/self-service/api/tools/analyze` | angemeldete Nutzer:innen | Tool-Code prüfen, ohne ihn auszuführen |
| POST | `/self-service/api/skills/analyze` | angemeldete Nutzer:innen | Skill prüfen (eigener Skill oder `SKILL.md`), ohne ihn auszuführen |
| GET | `/self-service/api/connectors` | angemeldete Nutzer:innen | Konnektor-Katalog mit Status je Person (ohne Zugangsdaten) |
| PUT | `/self-service/api/connectors/meta` | Admins | Katalogangaben eines Konnektors speichern |
| POST | `/self-service/api/requests` | angemeldete Nutzer:innen | Antrag stellen (`kind`: `knowledge`, `share`, `tool`, `skill`, `connector`) |
| POST | `/self-service/api/requests/{id}/approve` | Zuständige: zentrale oder Fachbereichs-Approver (Wissensdatenbank, Freigabe), Admins (Tool, Skill), Datenverantwortliche bzw. `connector_reviewers` (Konnektor), Anbietergruppe des Eintrags (Katalog) | freigeben und ausführen |
| POST | `/self-service/api/requests/{id}/reject` | wie `approve` | ablehnen |
| POST | `/self-service/api/requests/{id}/withdraw` | Antragsteller:in | offenen oder fehlgeschlagenen Antrag zurückziehen |
| GET, PUT | `/self-service/api/admin/responsibilities` | Admins | Zuständigkeiten lesen bzw. eine setzen (ab 0.8) |
| POST | `/self-service/api/admin/maintenance` | Admins | Wartung sofort: Abgleich, Entzüge, Drift, Konnektoren, Rezertifizierung, Policy, Retention, archivierte Konten, Katalog (ab 0.8) |
| GET | `/self-service/api/recert` | Datenverantwortliche, Admins | aktive Konnektor-Zugriffe über den Self-Service (ab 0.8) |
| POST | `/self-service/api/recert/{id}/revoke` | Datenverantwortliche, Admins | Zugriff entziehen (ab 0.8) |
| POST | `/api/v1/knowledge/create` | alle | Guard vor dem nativen Endpunkt, siehe [architektur.md](architektur.md#guard) |

## `GET /self-service/api/me`

```json
{
  "is_approver": false,
  "is_admin_reviewer": false,
  "audiences": [
    {"type": "group", "id": "…", "name": "Vertrieb"},
    {"type": "team", "id": "…", "name": "Projekt Alpha"}
  ],
  "max_open": 3,
  "enabled": {"knowledge": true, "share": true, "tool": true, "skill": true, "connector": true, "access": true},
  "share_types": ["model"],
  "share_mode": "copy",
  "connector_reviewers": "admins",
  "confirm_kinds": ["skill"],
  "is_admin": false,
  "recert": false,
  "tool_max_kb": 256,
  "skill_max_kb": 1024,
  "plugins": false,
  "plugins_label": "Plugins",
  "catalog": {"enabled": true, "provider": false, "visible": 12}
}
```

`is_approver` heißt: Die Person entscheidet mindestens eine Antragsart, das Portal zeigt „Zu prüfen“. Ab 2.1.1 gilt das auch für Datenverantwortliche eines Konnektors. `recert` steuert den Reiter „Rezertifizierung“, `confirm_kinds` nennt die Arten mit Bestätigungspflicht. `plugins` (ab 2.0) zeigt, ob der Eintrag in der Seitenleiste eingeschaltet ist; das Skript in `loader.js` fragt dafür `GET /self-service/api/sidebar`.

## `GET /self-service/api/my-items`

```json
{"items": [
  {"type": "model", "id": "vertriebsassistent", "name": "Vertriebsassistent", "audience": [], "public": false, "shareable": true},
  {"type": "skill", "id": "angebot", "name": "Angebotsvorlage", "audience": [], "public": false, "shareable": false}
]}
```

`shareable` folgt dem Valve `share_types`. Skills dienen im Portal als Quelle für die Skill-Einreichung.

## `POST /self-service/api/requests`

Gemeinsame Felder: `justification` (Pflicht, max. 2000), `description` (max. 2000), `audience` (nur `group`/`team`; Einträge, in denen die Person nicht Mitglied ist, werden verworfen). Antwort: `{"ok": true, "id": "<antrags-id>"}`.

**Wissensdatenbank** (`kind` kann entfallen):

```json
{"kind": "knowledge", "name": "Vertrieb FAQ", "description": "…", "justification": "…",
 "audience": [{"type": "group", "id": "…"}]}
```

**Freigabe Modell/Skill:**

```json
{"kind": "share", "target_type": "model", "target_id": "vertriebsassistent",
 "justification": "Team nutzt das Modell täglich", "audience": [{"type": "group", "id": "…"}]}
```

Nur eigene Objekte (Owner) und nur Typen aus `share_types` (sonst `403`, bei Skills mit Hinweis auf die Einreichung). Mindestens eine Zielgruppe. Pro Objekt höchstens ein offener Antrag.

**Tool:**

```json
{"kind": "tool", "tool_id": "wetter_abfrage", "name": "Wetter", "description": "…",
 "justification": "Außendienst", "content": "\"\"\"\ntitle: Wetter\n\"\"\"\nclass Tools:\n    …",
 "audience": [{"type": "group", "id": "…"}]}
```

- `tool_id`: gültiger Python-Bezeichner, wird kleingeschrieben. Ab 1.0 ein Vorschlag, der auch ein vorhandenes Tool meinen darf; nur eine zweite offene oder fehlgeschlagene Einreichung mit derselben ID ergibt `409`.
- `content`: höchstens `tool_max_kb`, muss sich parsen lassen und eine Klasse `Tools` enthalten.

**Skill** (aus eigenem Skill):

```json
{"kind": "skill", "skill_id": "angebotsvorlage-freigabe", "name": "Angebotsvorlage (freigegeben)",
 "justification": "Vertrieb", "source_skill_id": "angebotsvorlage", "audience": [{"type": "group", "id": "…"}]}
```

**Skill** (eingefügte `SKILL.md`):

```json
{"kind": "skill", "skill_id": "protokoll", "justification": "Team",
 "content": "---\nname: protokoll\ndescription: Schreibt Protokolle.\n---\n# Protokoll …"}
```

- `skill_id`: wird kleingeschrieben, Leerzeichen werden zu `-`, erlaubt sind `[a-z0-9_-]`. Darf weder vergeben noch in einer offenen oder fehlgeschlagenen Einreichung belegt sein.
- `name`: leer = `name` aus dem Frontmatter, sonst die ID. Muss in Open WebUI eindeutig sein.
- `description`: leer = `description` aus dem Frontmatter.
- `source_skill_id`: nur eigene Skills, übernimmt alle Dateien (Stand zum Zeitpunkt der Einreichung). Ohne Quelle ist `content` Pflicht.
- Gesamtgröße höchstens `skill_max_kb`. `SKILL.md` muss vorhanden und nicht leer sein.

**Konnektor-Zugriff:**

```json
{"kind": "connector", "connector_key": "mcp:crm", "justification": "Angebote im Chat", "audience": []}
```

- `connector_key`: Katalog-Schlüssel aus `GET /api/connectors`.
- `audience` leer = Zugriff nur für die antragstellende Person. Sonst nur `group`, und nur Gruppen, in denen die Person Mitglied ist (Teams: `400`).
- `409`, wenn die Person schon Zugriff hat (ohne Gruppen) oder schon ein eigener Antrag für den Konnektor offen ist. `403`, wenn Anträge für den Konnektor abgeschaltet sind. `404` für unbekannte, deaktivierte oder verborgene Konnektoren.

## `GET /self-service/api/connectors`

```json
{"persistent": true, "items": [{
  "key": "mcp:crm", "tool_id": "server:mcp:crm", "name": "CRM", "description": "…",
  "type": "mcp", "auth_type": "bearer", "auth_label": "API-Key (gemeinsam)", "personal_login": false,
  "enabled": true,
  "access": {"public": false, "groups": ["Vertrieb"], "other_groups": 0, "persons": 2, "admins_only": false},
  "my_access": true, "pending": false,
  "models": [{"id": "vertriebsassistent", "name": "Vertriebsassistent", "base": false}], "hidden_models": 1,
  "meta": {"route": "direct", "route_label": "direkt", "owner": "Team CRM", "data_class": "intern",
           "notes": "", "requestable": true, "hidden": false, "keywords": "Kundendaten", "chat_hint": true},
  "requestable": true, "not_requestable_reason": null,
  "url": "nur für Admins", "path": "nur für Admins", "has_function_filter": "nur für Admins"
}]}
```

- Quelle: `tool_server.connections` und `meta.toolIds` der Modelle. `key`, `headers` und OAuth-Daten der Verbindung werden nie ausgegeben.
- `pending`: ein eigener Antrag ist offen, in Bearbeitung oder fehlgeschlagen (dann `409` bei einem weiteren).
- `models` enthält nur Modelle, die die Person sehen darf. Die übrigen zählt `hidden_models`.
- Nicht-Admins sehen keine deaktivierten Konnektoren und verborgene nur mit Zugriff.
- `persistent: false` heißt: `ENABLE_PERSISTENT_CONFIG` ist aus, Anträge sind gesperrt.
- `403`, wenn `enable_connector` aus ist.

## `PUT /self-service/api/connectors/meta`

```json
{"key": "mcp:crm", "route": "litellm", "owner": "Team CRM", "data_class": "intern",
 "notes": "Nur Lesezugriff", "requestable": true, "hidden": false,
 "keywords": "Kundendaten, Angebote", "chat_hint": true}
```

`route`: `direct`, `litellm`, `other` oder leer. Ersetzt alle Angaben des Konnektors. `404` für unbekannte Schlüssel.

## `POST /self-service/api/tools/analyze`

```json
{"content": "…"}
```

Antwort (Prüfung per `ast.parse`, der Code wird nicht ausgeführt):

```json
{
  "ok": true, "error": null, "has_tools_class": true, "methods": ["wetter"],
  "imports": ["subprocess"], "lines": 11,
  "flags": [{"line": 5, "text": "import subprocess – startet Prozesse", "high": true}],
  "flag_count": 1, "high_count": 1,
  "frontmatter": {"title": "Wetter", "requirements": "pyowm"}
}
```

`flags` sind Hinweise für die Prüfung, kein Sicherheitsurteil.

## `POST /self-service/api/skills/analyze`

```json
{"source_skill_id": "angebotsvorlage"}
```

oder `{"content": "<SKILL.md>"}`. Antwort:

```json
{
  "ok": true, "error": null, "errors": [], "scripts": 1,
  "frontmatter": {"name": "angebotsvorlage", "description": "Erstellt Angebote."},
  "files": [{"path": "SKILL.md", "bytes": 209, "binary": false, "script": false},
            {"path": "scripts/calc.py", "bytes": 58, "binary": false, "script": true}],
  "flags": [{"file": "SKILL.md", "line": 8, "text": "Netzwerkzugriff: curl", "high": true},
            {"file": "scripts/calc.py", "line": 0, "text": "Skript – kann über Code Interpreter oder Terminal ausgeführt werden", "high": true}],
  "flag_count": 2, "high_count": 2, "truncated": false
}
```

## `GET /self-service/api/requests`

```json
{"items": [{
  "id": "…", "kind": "tool", "name": "Wetter", "description": "…", "justification": "…",
  "status": "pending", "source": "portal", "target_type": "tool", "target_id": "wetter_abfrage",
  "audience": [{"type": "group", "id": "…", "name": "Vertrieb"}],
  "requester": {"id": "…", "name": "…", "email": "…"},
  "decided_by": null, "decision_comment": null, "knowledge_id": null,
  "created_at": 1765440000, "decided_at": null,
  "analysis": {"ok": true, "flag_count": 3, "high_count": 1, "truncated": false, "…": "…"},
  "sha256": "Tool/Skill: Hash des eingereichten Inhalts",
  "source_skill_id": "Skill: Quelle oder null",
  "drift": "Freigabe: {at, hash, action} nach Änderung des Objekts, sonst null",
  "mode": "Freigabe: copy oder grant", "published_id": "Freigabe: ID der Kopie", "version": "Freigabe: Version der Kopie",
  "recert": "Konnektor: {at, by, comment} nach einem Entzug bei der Rezertifizierung",
  "purged_at": "nach Ablauf von retention_days: Zeitpunkt der Löschung der Inhalte",
  "missing": "Konnektor: {at, grants}, wenn der Grant extern entfernt wurde",
  "personal": "Konnektor: true = Zugriff nur für die antragstellende Person",
  "connector_type": "Konnektor: mcp oder openapi",
  "interrupted": "ab 1.0, nur bei status failed: Zeitpunkt, zu dem der Abgleich eine unterbrochene Freigabe gefunden hat"
}], "total": 57, "page": 1, "per_page": 20}
```

Neueste zuerst, `per_page` höchstens 100. Listen enthalten nie Tool-Code, Skill-Dateien oder Schnappschüsse; ab 1.0 liest die Function für Listen nur die nötigen Felder aus der Datenbank. `scope=pending` prüft ab 1.0 zuerst die Rolle: Wer nichts entscheidet, bekommt `403` ohne Datenbankabfrage. Status ab 0.7 zusätzlich `revoked` (Freigabe entzogen), ab 1.0 `revoking` (Entzug läuft). Für Tools heißt `approved` ab 1.0 „angenommen“.

## `GET /self-service/api/requests/{id}`

Ein Antrag wie oben, dazu `content` (Tool) bzw. `files` (Skill, `[{path, content, encoding?}]`). Nur für die antragstellende Person und für Personen, die die Antragsart entscheiden dürfen, sonst `404`.

Bei Freigaben im Kopie-Modus (ab 0.8) zusätzlich:

```json
"release": {"published_id": "vertriebsassistent-freigabe", "exists": true, "version": 2,
            "audience_now": [{"type": "group", "id": "…", "name": "Vertrieb"}],
            "changes": [{"field": "Systemprompt", "before": "…", "after": "…", "diff": "--- bisher\n+++ neu\n…"}]}
```

`changes` vergleicht die veröffentlichte Fassung mit dem Schnappschuss des Antrags je Feld (`Name`, `Basismodell`, `Systemprompt`, `Parameter …`, `meta.…`). Ab 1.0 sind `before` und `after` vollständig; für lange oder mehrzeilige Werte kommt `diff` dazu (Unified Diff), damit auch Änderungen weit hinten auffallen. Ist die Ziel-ID fremd belegt oder gehört die Kopie nicht dem Veröffentlichungskonto, steht der Grund in `release_error`.

## `PUT /self-service/api/admin/responsibilities`

```json
{"scope_type": "group", "scope_id": "<Gruppen-ID>", "approver_group_id": "<Gruppen-ID>"}
{"scope_type": "connector", "scope_id": "mcp:crm", "approver_group_id": ""}
```

Leere `approver_group_id` entfernt die Zuordnung (zentrale Regel). `404` für unbekannte Gruppen.

## `GET /self-service/api/recert`

```json
{"items": [{"key": "mcp:crm", "name": "CRM", "grants": [
  {"request_id": "…", "requester": {"id": "…", "name": "…", "email": "…"}, "personal": true, "audience": [],
   "approved_at": 1765530000, "decided_by": {"id": "…", "name": "…", "email": "…"}}]}]}
```

`POST /self-service/api/recert/{id}/revoke` mit `{"comment": "…"}` entfernt die damals gesetzten Grants aus der Verbindung und setzt den Antrag auf `revoked`. `409`, wenn der Zugriff nicht mehr aktiv ist. Ab 1.0 in drei Schritten: `revoking`, Grants entfernen, `revoked`. Grants, die ein anderer aktiver Antrag auf denselben Konnektor trägt, bleiben. Bei einem Schreibfehler kommt `500` und der Antrag steht wieder auf `approved`. Bricht die Replica mittendrin ab, setzt die Wartung den Entzug nach 10 Minuten fort.

## Katalog (ab 2.0)

Alle Pfade unter `/self-service/api`, mit `enable_access` aus antworten sie `403`. Schreibende Aufrufe brauchen den Bearer-Header oder die gleiche Herkunft.

| Methode und Pfad | Zweck |
|---|---|
| `GET /catalog?q=&type=&category=&page=&per_page=` | Suche über veröffentlichte, für die Person sichtbare Einträge. Je Eintrag `state`: `available`, `requested` oder `added`. Dazu `categories` und `types` (mit Anzahl) für die Filter. Ohne Beschreibung. |
| `GET /catalog/{id}` | Details mit `description`, `object` (Modell: Basismodell, Konnektoren, Wissensdatenbanken; Prompt-Vorlage: Befehl; Konnektor: Anmeldung, Katalogangaben), `effect` und `install` (`possible`, `reason`, `groups_only`, `groups_limited`, `audiences`). Anbieter sehen zusätzlich Entwürfe und die Pflegeangaben. |
| `POST /catalog/{id}/install` | Body `{"justification", "audience": []}`. Ohne Zielgruppe für sich, sonst für eigene Gruppen aus der Sichtbarkeit des Eintrags, Teams nur bei Einträgen für alle (Konnektoren nur Gruppen); die zulässigen stehen in den Details unter `install.audiences`. Antwort `{"ok", "id", "kind"}` mit `kind` `access` oder `connector` (dann mit `catalog_id` im Antrag). `409` bei vorhandenem Zugriff, offenem Antrag oder einem Eintrag, der neu geprüft werden muss. |
| `GET /admin/catalog` | Pflegbare Einträge (Admins alle, Anbieter die ihrer Gruppe), wählbare Anbietergruppen, alle Gruppen für die Sichtbarkeit, Inhaltstypen, Kategorien. |
| `GET /admin/catalog/candidates?type=` | Objekte, die die Person aufnehmen darf und die noch nicht im Katalog stehen. |
| `POST /admin/catalog` | Eintrag anlegen: `item_type`, `object_id`, `title`, `summary`, `description`, `category`, `tags`, `provider_group_id`, `visibility` (`["*"]` = alle), `version`, `status` (`draft`, `published`, `deprecated`). `403` für nicht geprüfte Objekte, `409` wenn das Objekt schon im Katalog steht. |
| `PUT /admin/catalog/{id}` | Eintrag ändern, gleicher Body. Art und Objekt bleiben fest (`400`). Weicht das Objekt vom geprüften Stand ab, `409`, außer mit `"reconfirm": true` durch jemanden, der das Objekt aufnehmen darf (setzt den geprüften Stand neu). Pflegeangaben enthalten `review_reason` und `checked_at`. |
| `DELETE /admin/catalog/{id}` | Eintrag löschen. Erteilte Zugriffe bleiben. |

`GET /self-service/api/sidebar` (ab 2.0.0-phase1.1) liefert für `loader.js` nur `{"enabled", "label"}`.

Zugriffsanträge aus dem Katalog erscheinen in `GET /requests` mit `kind: "access"`, `target_type` = Inhaltstyp, `target_id` = Eintrag, dazu `catalog_id`, `object_id`, `item_label`, `personal`, `version`. Freigeben und Ablehnen wie bei allen Anträgen.

## `GET /self-service/api/health`

Ohne Anmeldung. Antwort und Felder: [sicherheit.md](sicherheit.md#health-endpunkt-und-readiness). HTTP `200` bei `ok` und `warning`, `503` bei `error`. Ab 2.0 zusätzlich `sidebar` mit `enabled`, `installed` und `sha256` des Blocks in `loader.js` (je Replica), ohne Pfade. Ab 2.0.0-phase1.2 `chat` mit `registered` (Schnittstelle `app.state.wss_chat` auf dieser Replica) und `api` (ab 2.1.1: 3). `sidebar` meldet ab dann zusätzlich `entry` (Eintrag in der Seitenleiste an) und `chat_links` (Skript für Links aus Karten im Chat); `enabled` heißt: Block in `loader.js` gewünscht. Details mit Fehlergrund und Static-Verzeichnis stehen im Admin-Status (`GET /self-service/api/admin/status`, Feld `sidebar`).

## `POST /self-service/api/requests/{id}/approve`

```json
{"comment": "geprüft", "audience": [{"type": "group", "id": "…"}], "confirm": true}
```

- `audience` ist optional. Fehlt es, gelten die beantragten Zielgruppen; existiert eine davon nicht mehr, kommt `409`. Ist es gesetzt, ersetzt es sie. Approver dürfen nur streichen (`403` bei Erweiterung), Admins auch ergänzen.
- `confirm` ist bei Skills Pflicht (`400` ohne). Bei Tools entfällt es ab 1.0, weil die Annahme nichts anlegt.
- Vor dem Statuswechsel prüft die Function erneut: Antragsart aktiv, `share_types`, antragstellende Person existiert und ist nicht gesperrt, Mitgliedschaft in den beantragten Zielgruppen, Konnektor beantragbar, Inhalt unverändert (SHA-256), Skill-Regeln. Abweichung = `403` oder `409`, der Antrag bleibt offen.
- Wirkung je Art: Wissensdatenbank anlegen, Lesezugriffe ergänzen bzw. Modellkopie veröffentlichen, Skill über den nativen Handler anlegen (Owner = freigebende Admin-Person), beim Konnektor Lese-Grants in `tool_server.connections` ergänzen (ab 1.0 in einer Transaktion mit Zeilensperre). Tools: nur Annahme, es wird nichts angelegt.
- Modellkopien (ab 1.0): Erreicht die Kopie nach der Freigabe mehr als einen Fachbereich (bisherige und neue Zielgruppen), entscheidet die zentrale Freigabe (`403` für Fachbereichs-Approver).
- Antwort: `{"ok": true, "knowledge_id": "…" | null, "target_id": "…" | null}`

## `POST /self-service/api/requests/{id}/reject`

```json
{"comment": "Bitte ohne subprocess"}
```

## Fehlercodes

| Code | Bedeutung |
|---|---|
| 400 | Pflichtfeld fehlt, ungültige Tool- oder Skill-ID, Code bzw. Skill nicht einreichbar, Anlage bei der Freigabe fehlgeschlagen (Antrag dann `failed`) |
| 401 | nicht angemeldet oder Rolle nicht freigeschaltet |
| 403 | nicht zuständig für eine Zielgruppe oder den Konnektor (ab 0.8), keine Berechtigung für diese Antragsart, weder Bearer-Header noch gleiche Herkunft, Vier-Augen-Prinzip, Antragsart oder Freigabetyp deaktiviert (auch bei der Freigabe), Approver erweitert Zielgruppen, Guard hat den nativen Aufruf abgefangen |
| 404 | Antrag nicht gefunden, fremdes Modell/Skill (auch als Skill-Quelle), Function deaktiviert oder `portal_enabled` aus |
| 409 | Ziel-ID der Modellkopie fremd belegt oder Schnappschuss verändert (ab 0.8); Prüfung zum Freigabezeitpunkt: Person gesperrt, nicht mehr Mitglied einer Zielgruppe, Zielgruppe gelöscht, Inhalt verändert, Skill verletzt die Regeln (Antrag bleibt offen); Konnektor bei der Freigabe nicht mehr vorhanden oder Config nicht persistent (Antrag dann `failed`), schon Zugriff, eigener Konnektor-Antrag offen, Antrag nicht mehr offen, Skill-ID vergeben, Tool- oder Skill-ID schon eingereicht, Skill-Name vergeben, Freigabe-Antrag für das Objekt läuft schon, Objekt bei der Freigabe gelöscht oder Owner gewechselt (Antrag dann `failed`) |
| 413 | Tool-Code größer als `tool_max_kb`, Skill größer als `skill_max_kb` oder mit mehr als `skill_max_files` Dateien |
| 422 | ungültige Eingabe, z. B. unbekannter Zielgruppen-Typ |
| 429 | zu viele offene Anträge (inklusive fehlgeschlagener) oder Rate-Limit `rate_limit_per_minute` |
| 500 | unerwarteter Fehler bei der Freigabe, Antrag steht auf `failed` und kann erneut freigegeben werden |
| 503 | Guard kann Valves oder Gruppen nicht lesen (nur Nicht-Admins), Prüfung dauert länger als 10 Sekunden, Health mit `problems` |
