# API

Alle Pfade gelten für den Standard-`route_prefix` `/self-service`. Authentifizierung wie bei Open WebUI (Sitzung bzw. `Authorization: Bearer <token>`). Alle `POST`-Aufrufe verlangen zwingend den Bearer-Header. Ist die Function deaktiviert, antworten alle API-Pfade mit `404`.

## Übersicht

| Methode | Pfad | Wer | Zweck |
|---|---|---|---|
| GET | `/self-service` | angemeldete Nutzer:innen | Portal (HTML), sonst Redirect auf `/`. `#review` öffnet direkt „Zu prüfen“. |
| GET | `/kb-antrag` | alle | Weiterleitung aufs Portal (nur wenn `route_prefix` abweicht) |
| GET | `/self-service/api/me` | angemeldete Nutzer:innen | Rollen, wählbare Zielgruppen, aktive Antragsarten, Limits |
| GET | `/self-service/api/my-items` | angemeldete Nutzer:innen | eigene Workspace-Modelle und Skills mit aktueller Freigabe |
| GET | `/self-service/api/requests?scope=mine` | angemeldete Nutzer:innen | eigene Anträge (ohne Tool-Code) |
| GET | `/self-service/api/requests?scope=pending` | Approver, Admins | offene und fehlgeschlagene Anträge der Arten, die die Person entscheiden darf (mit Tool-Code) |
| POST | `/self-service/api/tools/analyze` | angemeldete Nutzer:innen | Tool-Code prüfen, ohne ihn auszuführen |
| POST | `/self-service/api/requests` | angemeldete Nutzer:innen | Antrag stellen (`kind`: `knowledge`, `share`, `tool`) |
| POST | `/self-service/api/requests/{id}/approve` | Approver (Wissensdatenbank, Freigabe), Admins (Tool) | freigeben und ausführen |
| POST | `/self-service/api/requests/{id}/reject` | wie `approve` | ablehnen |
| POST | `/self-service/api/requests/{id}/withdraw` | Antragsteller:in | offenen Antrag zurückziehen |
| POST | `/api/v1/knowledge/create` | alle | Guard vor dem nativen Endpunkt, siehe [architektur.md](architektur.md#guard) |

## `GET /self-service/api/me`

```json
{
  "is_approver": false,
  "is_tool_reviewer": false,
  "audiences": [
    {"type": "group", "id": "…", "name": "Vertrieb"},
    {"type": "team", "id": "…", "name": "Projekt Alpha"}
  ],
  "max_open": 3,
  "enabled": {"knowledge": true, "share": true, "tool": true},
  "tool_max_kb": 256
}
```

Teams erscheinen erst ab Open WebUI 0.14.

## `GET /self-service/api/my-items`

```json
{"items": [
  {"type": "model", "id": "vertriebsassistent", "name": "Vertriebsassistent", "audience": [], "public": false},
  {"type": "skill", "id": "angebot", "name": "Angebotsvorlage", "audience": [{"type": "group", "id": "…", "name": "Vertrieb"}], "public": false}
]}
```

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

Nur eigene Objekte (Owner). Mindestens eine Zielgruppe. Pro Objekt höchstens ein offener Antrag.

**Tool:**

```json
{"kind": "tool", "tool_id": "wetter_abfrage", "name": "Wetter", "description": "…",
 "justification": "Außendienst", "content": "\"\"\"\ntitle: Wetter\n\"\"\"\nclass Tools:\n    …",
 "audience": [{"type": "group", "id": "…"}]}
```

- `tool_id`: gültiger Python-Bezeichner, wird kleingeschrieben, darf weder vergeben noch in einer offenen oder fehlgeschlagenen Einreichung belegt sein.
- `content`: höchstens `tool_max_kb`, muss sich parsen lassen und eine Klasse `Tools` enthalten.

## `POST /self-service/api/tools/analyze`

```json
{"content": "…"}
```

Antwort (Prüfung per `ast.parse`, der Code wird nicht ausgeführt):

```json
{
  "ok": true, "error": null, "has_tools_class": true, "methods": ["wetter"],
  "imports": ["subprocess"], "lines": 11,
  "flags": [{"line": 5, "text": "import subprocess – startet Prozesse"}],
  "frontmatter": {"title": "Wetter", "requirements": "pyowm"}
}
```

`flags` sind Hinweise für die Prüfung, kein Sicherheitsurteil.

## `GET /self-service/api/requests`

```json
{"items": [{
  "id": "…", "kind": "tool", "name": "Wetter", "description": "…", "justification": "…",
  "status": "pending", "source": "portal", "target_type": "tool", "target_id": "wetter_abfrage",
  "audience": [{"type": "group", "id": "…", "name": "Vertrieb"}],
  "requester": {"id": "…", "name": "…", "email": "…"},
  "decided_by": null, "decision_comment": null, "knowledge_id": null,
  "created_at": 1765440000, "decided_at": null,
  "analysis": {"ok": true, "…": "…"},
  "content": "nur bei scope=pending"
}]}
```

Maximal 200 Einträge, neueste zuerst.

## `POST /self-service/api/requests/{id}/approve`

```json
{"comment": "geprüft", "audience": [{"type": "group", "id": "…"}]}
```

- `audience` ist optional. Fehlt es, gelten die beantragten Zielgruppen. Ist es gesetzt, ersetzt es sie; unbekannte Gruppen/Teams werden verworfen.
- Wirkung je Art: Wissensdatenbank anlegen, Lesezugriffe ergänzen bzw. Tool über den nativen Handler installieren (Owner = freigebende Admin-Person).
- Antwort: `{"ok": true, "knowledge_id": "…" | null, "target_id": "…" | null}`

## `POST /self-service/api/requests/{id}/reject`

```json
{"comment": "Bitte ohne subprocess"}
```

## Fehlercodes

| Code | Bedeutung |
|---|---|
| 400 | Pflichtfeld fehlt, ungültige Tool-ID, Code nicht einreichbar, Tool-Anlage fehlgeschlagen (Antrag dann `failed`) |
| 401 | nicht angemeldet oder Rolle nicht freigeschaltet |
| 403 | keine Berechtigung für diese Antragsart, Bearer-Header fehlt, Vier-Augen-Prinzip, Antragsart deaktiviert, Guard hat den nativen Aufruf abgefangen |
| 404 | Antrag nicht gefunden, fremdes Modell/Skill oder Function deaktiviert |
| 409 | Antrag nicht mehr offen, Tool-ID vergeben oder schon eingereicht, Freigabe-Antrag für das Objekt läuft schon, Objekt bei der Freigabe gelöscht oder Owner gewechselt (Antrag dann `failed`) |
| 413 | Tool-Code größer als `tool_max_kb` |
| 422 | ungültige Eingabe, z. B. unbekannter Zielgruppen-Typ |
| 429 | zu viele offene Anträge |
| 500 | unerwarteter Fehler bei der Freigabe, Antrag steht auf `failed` und kann erneut freigegeben werden |
