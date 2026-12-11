# API

Alle Pfade gelten für den Standard-`route_prefix` `/kb-antrag`. Authentifizierung wie bei Open WebUI (Sitzung bzw. `Authorization: Bearer <token>`). Zustandsändernde Aufrufe (`POST`) verlangen zwingend den Bearer-Header. Ist die Function deaktiviert, antworten alle API-Pfade mit `404`.

## Übersicht

| Methode | Pfad | Wer | Zweck |
|---|---|---|---|
| GET | `/kb-antrag` | angemeldete Nutzer:innen | Seite (HTML), sonst Redirect auf `/` |
| GET | `/kb-antrag/api/me` | angemeldete Nutzer:innen | Approver-Status, wählbare Zielgruppen, Limit |
| GET | `/kb-antrag/api/requests?scope=mine` | angemeldete Nutzer:innen | eigene Anträge |
| GET | `/kb-antrag/api/requests?scope=pending` | Approver | offene und fehlgeschlagene Anträge |
| POST | `/kb-antrag/api/requests` | angemeldete Nutzer:innen | Antrag stellen |
| POST | `/kb-antrag/api/requests/{id}/approve` | Approver | freigeben und anlegen |
| POST | `/kb-antrag/api/requests/{id}/reject` | Approver | ablehnen |
| POST | `/kb-antrag/api/requests/{id}/withdraw` | Antragsteller:in | offenen Antrag zurückziehen |
| POST | `/api/v1/knowledge/create` | alle | Guard vor dem nativen Endpunkt, siehe [architektur.md](architektur.md#guard) |

## `GET /kb-antrag/api/me`

```json
{
  "is_approver": false,
  "audiences": [
    {"type": "group", "id": "…", "name": "Vertrieb"},
    {"type": "team", "id": "…", "name": "Projekt Alpha"}
  ],
  "max_open": 3
}
```

Teams erscheinen erst ab Open WebUI 0.14.

## `POST /kb-antrag/api/requests`

```json
{
  "name": "Vertrieb FAQ",
  "description": "Antworten auf häufige Kundenfragen",
  "justification": "Entlastung des Innendiensts",
  "audience": [{"type": "group", "id": "…"}]
}
```

- `name` (max. 120) und `justification` (max. 2000) sind Pflicht, `description` max. 2000.
- `audience`: nur `group` und `team`. Einträge, in denen die Person nicht Mitglied ist, werden stillschweigend verworfen.
- Antwort: `{"ok": true, "id": "<antrags-id>"}`

## `GET /kb-antrag/api/requests`

```json
{
  "items": [{
    "id": "…", "name": "Vertrieb FAQ", "description": "…", "justification": "…",
    "status": "pending", "source": "portal",
    "audience": [{"type": "group", "id": "…", "name": "Vertrieb"}],
    "requester": {"id": "…", "name": "…", "email": "…"},
    "decided_by": null, "decision_comment": null, "knowledge_id": null,
    "created_at": 1765440000, "decided_at": null
  }]
}
```

Maximal 200 Einträge, neueste zuerst.

## `POST /kb-antrag/api/requests/{id}/approve`

```json
{"comment": "passt", "audience": [{"type": "group", "id": "…"}]}
```

- `audience` ist optional. Fehlt es, gelten die beantragten Zielgruppen. Ist es gesetzt, ersetzt es sie; unbekannte Gruppen/Teams werden verworfen.
- Antwort: `{"ok": true, "knowledge_id": "…"}`

## `POST /kb-antrag/api/requests/{id}/reject`

```json
{"comment": "Zweck bitte konkretisieren"}
```

## Fehlercodes

| Code | Bedeutung |
|---|---|
| 400 | Name oder Begründung fehlt |
| 401 | nicht angemeldet oder Rolle nicht freigeschaltet |
| 403 | keine Approver-Rechte, Bearer-Header fehlt, Vier-Augen-Prinzip, Guard hat den nativen Aufruf abgefangen |
| 404 | Antrag nicht gefunden oder Function deaktiviert |
| 409 | Antrag nicht mehr offen (bereits entschieden oder zurückgezogen) |
| 422 | ungültige Eingabe, z. B. unbekannter Zielgruppen-Typ |
| 429 | zu viele offene Anträge |
| 500 | Anlage fehlgeschlagen, Antrag steht auf `failed` und kann erneut freigegeben werden |
