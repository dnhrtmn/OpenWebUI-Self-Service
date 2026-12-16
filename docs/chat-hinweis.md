# Konnektor-Hinweis im Chat (ab 2.0.0-phase1.2)

Fragt jemand im Chat nach einem Konnektor, den es gibt, der für die Person aber nicht freigeschaltet ist, sagt das Modell das jetzt offen und verweist auf den Antrag. Ein Button unter der Antwort stellt den Antrag direkt aus dem Chat. Vorbild ist der Verbindungsvorschlag in Claude.

Bisher überspringt Open WebUI einen Konnektor ohne Zugriff stillschweigend, auch wenn er im gewählten Modell hinterlegt ist. Das Modell antwortet dann, als gäbe es ihn nicht, oder erfindet etwas.

## Bausteine

| Baustein | Datei | Art | Aufgabe |
|---|---|---|---|
| Self-Service | `functions/workspace_self_service.py` | Event | Erkennung, Rechte, Anträge. Stellt die Schnittstelle `app.state.wss_chat` bereit (Modul `src/wss/chat.py`). |
| Konnektor-Hinweis | `functions/connector_hint_filter.py` | Filter (Inlet) | Hängt bei einem Treffer einen Hinweis an die Systemnachricht und zeigt einen Toast. |
| Konnektor freischalten | `functions/connector_request_action.py` | Action | Button unter der Antwort: Formular mit Konnektor, Zielgruppe und Begründung, stellt den Antrag. |

Filter und Action sind dünn und werden nicht gebaut. Sie rufen die Event-Function im selben Prozess auf, ohne HTTP und ohne Token. Fehlt die Schnittstelle (Self-Service aus, ältere Version), lässt der Filter jede Anfrage unverändert durch und die Action meldet „Self-Service nicht erreichbar“.

```mermaid
sequenceDiagram
    actor N as Nutzer:in
    participant F as Filter (Inlet)
    participant B as app.state.wss_chat
    participant M as Modell
    participant A as Action (Button)
    participant DB as kb_selfservice_request

    N->>F: „Kannst du im Ticketsystem nachsehen?“
    F->>B: connector_hints(user, Text, Modell)
    B-->>F: Ticketsystem, kein Zugriff, beantragbar
    F->>M: Systemnachricht + <self_service_hint>
    M-->>N: „Das Ticketsystem ist für Sie nicht freigeschaltet …“ + Toast
    N->>A: Klick „Konnektor freischalten“
    A->>B: connector_form(user, Frage + Antwort, Modell)
    A->>N: Formular (Konnektor, für wen, Begründung)
    N->>A: Absenden
    A->>B: request_connector(…)
    B->>DB: Antrag kind=connector, source=chat
    B-->>N: Toast „Antrag eingereicht“, Inbox an die Prüfenden
```

## Erkennung

Ein Konnektor zählt nur, wenn er aktiv ist, die Person keinen Zugriff hat (`has_connection_access` von Open WebUI) und er nicht verborgen ist. Verborgene Konnektoren sieht im Katalog nur, wer Zugriff hat; der Hinweis nennt sie deshalb nie. Admins haben immer Zugriff und bekommen keine Hinweise.

| Grund | Wann | Stärke |
|---|---|---|
| `model` | Das gewählte Modell hat den Konnektor in `meta.toolIds`. | sicher |
| `name` | Name, ID oder ein Suchbegriff der Admins steht als ganzes Wort in der Nachricht (`Git-Server`, `crm`, `YouTrack`). | sicher |
| `catalog` | Titel oder Schlagwort eines Katalogeintrags, den die Person sehen darf. | sicher |
| `description` | Mindestens `min_description_hits` (Standard 2) verschiedene Wörter aus der Beschreibung bzw. Kurzbeschreibung im Katalog. Vergleich über die ersten 6 Buchstaben (`Kundendaten` ~ `Kundendatenbank`), ohne Füllwörter. | Heuristik |

Groß- und Kleinschreibung, Umlaute (`ä` = `ae`) und Satzzeichen spielen keine Rolle. Kürzere Namen als 3 Zeichen und reine Füllwörter erkennt der Hinweis nicht.

**Admins steuern die Erkennung** im Reiter „Konnektoren“ unter „Katalogangaben bearbeiten“:

- **Suchbegriffe für den Chat-Hinweis**, kommagetrennt: Synonyme, Produktnamen, Fachbegriffe (`YouTrack, Störung, Helpdesk`). Das ist der wirksamste Hebel.
- **im Chat erkennen**: aus = dieser Konnektor löst nie einen Hinweis aus (z. B. bei sehr allgemeinen Namen wie „Mail“).
- **im Katalog verbergen**: auch kein Hinweis.
- **Zugriffsanträge erlauben**: aus = der Hinweis sagt „Anträge nicht möglich“ mit Grund.

Geänderte Katalogangaben wirken auf der Replica sofort, auf den anderen nach höchstens 60 Sekunden (`CHAT_INDEX_TTL`). Geänderte Verbindungen ebenso (Event `config.tool_servers.updated`).

## Was das Modell bekommt

An die Systemnachricht wird ein Block angehängt, der Systemprompt des Modells bleibt davor:

```
<self_service_hint>
Hinweis der Plattform, nicht von der Person geschrieben. Diese Konnektoren gibt es hier, die Person hat aber keinen Zugriff. Du kannst sie in diesem Chat nicht aufrufen:
- Ticketsystem: Vorgänge und Störungsmeldungen aus dem Service-Desk lesen (für die Person nicht freigeschaltet, noch nicht beantragt). Nach der Freigabe meldet sich die Person beim ersten Aufruf selbst beim Dienst an.
So gehst du damit vor:
- Braucht die Anfrage einen dieser Konnektoren, sag das zu Beginn in einem Satz. Erfinde keine Daten daraus und tu nicht so, als hättest du ihn genutzt.
- Noch nicht beantragt: Die Person kann den Zugriff über den Button „Konnektor freischalten“ unter deiner Antwort oder im Self-Service beantragen: [Self-Service](/self-service#connectors).
…
</self_service_hint>
```

Enthalten sind nur Name, Beschreibung, eigener Stand und die „Hinweise für Nutzende“ aus den Katalogangaben. Nie URLs, Zugangsdaten oder Gruppen. Der Block wird bei jeder Anfrage neu berechnet und nicht im Chat gespeichert. Hintergrundaufgaben (Titel, Tags, Folgefragen) bekommen ihn nicht.

## Der Button

Open WebUI zeigt eine Action unter **jeder** Antwort der Modelle, denen sie zugeordnet ist (oder aller, wenn sie global ist). Ein Button nur unter passenden Antworten ist nicht möglich (`utils/models.py`, 0.13 und 0.14). Deshalb sucht der Button beim Klick selbst:

1. Er liest die letzte Nachricht der Person vor der Antwort **und die Antwort selbst**. Mit dem Filter nennt das Modell den fehlenden Konnektor in seiner Antwort, das trägt auch nach „Wie beantrage ich das?“.
2. Gibt es Treffer, bietet das Formular nur diese an. Sonst alle Konnektoren, die die Person beantragen kann (aktiv, nicht verborgen, beantragbar, ohne Zugriff, ohne laufenden Antrag). Der Button ist damit auch ein allgemeiner Weg zum Konnektor-Antrag.
3. Laufende Anträge und nicht beantragbare Konnektoren nennt das Formular, bietet sie aber nicht an.

Der Antrag läuft wie im Reiter „Konnektoren“: Art `connector`, Quelle `chat`, für sich oder für eigene Gruppen (Teams kennt Open WebUI bei Verbindungen nicht). Es gelten dieselben Limits, Zuständigkeiten, Inbox-Nachrichten, das Rate-Limit (`write`) und das Audit-Log. Freigeben kann der Button nichts.

**Formular.** `form = "form"` (Standard) öffnet einen Dialog mit Auswahl und Begründung. Dafür nutzt die Action das Ereignis `request:elicitation`, das Open WebUI 0.13 und 0.14 für MCP-Server mitbringt (`ElicitationDialog.svelte`, JSON-Schema mit `oneOf`). Der Titel des Dialogs ist `dialog_title`. `form = "simple"` nutzt zwei einfache Dialoge (`input` mit Auswahl, dann Textfeld) und beantragt nur für die Person selbst, als Rückfall, falls sich der Formular-Dialog ändert.

## Einrichtung

1. Self-Service auf 2.0.0-phase1.2 aktualisieren, alle Replicas neu starten. Health `GET /self-service/api/health` muss `"chat": {"registered": true, "api": 1}` melden.
2. `functions/connector_hint_filter.py` als Function einfügen, aktivieren und **global** schalten (sonst je Modell unter „Filter“ zuordnen).
3. `functions/connector_request_action.py` als Function einfügen, aktivieren und global schalten oder den Modellen zuordnen, in denen Konnektoren eine Rolle spielen.
4. Für die wichtigsten Konnektoren Suchbegriffe pflegen, sehr allgemeine Namen auf „im Chat erkennen: aus“ setzen.
5. Abnahme: Testperson ohne Zugriff fragt nach einem Konnektor → Antwort nennt ihn, Toast erscheint, Button öffnet das Formular, Antrag erscheint unter „Zu prüfen“.

### Valves Filter

| Valve | Standard | Bedeutung |
|---|---|---|
| `check_model` | an | Konnektoren des gewählten Modells ohne Zugriff nennen |
| `use_description` | an | Erkennung auch über die Beschreibung |
| `min_description_hits` | 2 | verschiedene Beschreibungswörter für einen Treffer |
| `max_hints` | 3 | höchstens so viele Konnektoren je Nachricht |
| `include_blocked` | an | auch Konnektoren ohne Antragsmöglichkeit nennen |
| `notify` | an | Toast bei Treffer in der Nachricht; Modell-Treffer nur bei der ersten Nachricht eines Chats |
| `action_label` | „Konnektor freischalten“ | Name des Buttons im Hinweis; leer = nur Portal |
| `portal_base_url` | leer | absolute Adresse für den Link, sonst relativ |
| `timeout_seconds` | 2 | danach ohne Hinweis weiter |

### Valves Action

| Valve | Standard | Bedeutung |
|---|---|---|
| `form` | `form` | `form` = Formular, `simple` = einfache Dialoge, nur für sich |
| `allow_groups` | an | eigene Gruppen als Ziel anbieten |
| `check_model`, `use_description`, `min_description_hits` | wie Filter | Erkennung beim Klick |
| `dialog_title` | „Konnektor freischalten“ | Titel des Dialogs |
| `timeout_seconds` | 240 | so lange bleibt das Formular offen (Open WebUI begrenzt auf 60 bis 240) |

## Schnittstelle `app.state.wss_chat` (API 1)

| Aufruf | Ergebnis |
|---|---|
| `await connector_hints(user_id, text, model, use_description, min_description_hits, check_model, limit)` | `{"enabled", "portal", "hints": [{key, name, description, notes, reason, matched, state, blocked_reason, auth_label, personal_login}]}`; `state` = `requestable`, `pending`, `blocked` |
| `await connector_form(user_id, text, model, …)` | `{"enabled", "detected", "options": [{key, name, description}], "groups": [{id, name}], "pending": [Namen], "blocked": [{name, reason}]}` |
| `await request_connector(user_id, key, scope="me"\|"group:<id>", justification, request)` | `{"ok": true, "id", "name", "personal"}` oder `{"ok": false, "error", "status"}` |

`api` steigt nur bei inkompatiblen Änderungen. Filter und Action prüfen `api >= 1`.

## Grenzen und Hindernisse

- **Button unter jeder Antwort.** Open WebUI blendet Actions nicht abhängig vom Inhalt ein. Abhilfe: Der Button sucht selbst und taugt ohne Treffer als allgemeiner Antragsweg. Wer das nicht möchte, ordnet die Action nur ausgewählten Modellen zu.
- **Formular über ein MCP-Ereignis.** `request:elicitation` ist für MCP-Server gedacht, nicht als dokumentierte Plugin-Schnittstelle. Ändert Open WebUI Name oder Format, bleibt der Dialog leer oder erscheint nicht; dann `form = simple`. Steht in der Upgrade-Checkliste ([kompatibilitaet.md](kompatibilitaet.md)).
- **Konnektoren über LiteLLM.** Der Self-Service sieht nur Verbindungen aus `tool_server.connections`. MCP-Server, die nur über LiteLLM angebunden sind, kennt er nicht; für sie gibt es weder Katalog noch Hinweis noch Antrag. Ihr Zugriff hängt an LiteLLM-Teams und -Keys.
- **Erkennung ist Wortvergleich.** Synonyme, Tippfehler und Umschreibungen ohne Suchbegriff findet sie nicht, und allgemeine Namen lösen zu oft aus. Gegenmittel sind gepflegte Suchbegriffe und `chat_hint = false`. Eine semantische Erkennung (z. B. über das vorhandene Embedding-Modell) wäre eine Erweiterung, kostet aber je Nachricht einen Aufruf.
- **Das Modell muss mitspielen.** Der Hinweis ist eine Anweisung im Systemprompt. Kleine Modelle ignorieren sie gelegentlich oder erwähnen Konnektoren, wo es nicht passt. Der Toast und der Button funktionieren unabhängig davon.
- **Sichtbarkeit.** Der Hinweis verrät, dass es einen Konnektor gibt, wie es der Reiter „Konnektoren“ heute schon tut. Was niemand ohne Zugriff kennen soll, bitte verbergen.
- **Replicas und Code-Updates.** Jede Replica registriert die Schnittstelle beim Start. Nach einem Code-Update der Event-Function alle Replicas neu starten, sonst arbeiten Filter und Action dort mit dem alten Stand (wie Routen und Guard).
- **Deutsch.** Füllwörter, Hinweis und Toasts sind deutsch. Englische Fragen werden über Namen und Suchbegriffe erkannt, über Beschreibungen nur eingeschränkt.
