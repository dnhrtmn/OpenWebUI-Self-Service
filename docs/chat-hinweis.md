# Konnektor-Hinweis im Chat (ab 2.0.0-phase1.2)

Fragt jemand im Chat nach einem Konnektor, den es gibt, der für die Person aber nicht freigeschaltet ist, sagt das Modell das jetzt offen und verweist auf den Antrag. An genau diese Antwort hängt eine Karte mit dem Konnektor und dem Link „Zugriff beantragen“, der den Antrag im Self-Service öffnet. Vorbild ist der Verbindungsvorschlag in Claude.

Bisher überspringt Open WebUI einen Konnektor ohne Zugriff stillschweigend, auch wenn er im gewählten Modell hinterlegt ist. Das Modell antwortet dann, als gäbe es ihn nicht, oder erfindet etwas.

## Bausteine

| Baustein | Datei | Art | Aufgabe |
|---|---|---|---|
| Self-Service | `functions/workspace_self_service.py` | Event | Erkennung, Rechte, Anträge. Stellt die Schnittstelle `app.state.wss_chat` bereit (Modul `src/wss/chat.py`). |
| Konnektor-Hinweis | `functions/connector_hint_filter.py` | Filter (Inlet) | Hängt bei einem Treffer einen Hinweis an die Systemnachricht und eine Karte an die Antwort (optional Toast). |
| Skript in der Seite | Block in `static/loader.js` | von der Event-Function geschrieben (Valve `chat_links` oder `sidebar_enabled`) | Öffnet auf Klick in der Karte das Portal als Overlay. |
| Konnektor freischalten | `functions/connector_request_action.py` | Action, **optional** | Button unter jeder Antwort: Formular mit Konnektor, Zielgruppe und Begründung, stellt den Antrag direkt. Mit der Karte nicht nötig. |

Filter und Action sind dünn und werden nicht gebaut. Sie rufen die Event-Function im selben Prozess auf, ohne HTTP und ohne Token. Fehlt die Schnittstelle (Self-Service aus, ältere Version), lässt der Filter jede Anfrage unverändert durch und die Action meldet „Der Self-Service ist nicht erreichbar“.

```mermaid
sequenceDiagram
    actor N as Nutzer:in
    participant F as Filter (Inlet)
    participant B as app.state.wss_chat
    participant M as Modell
    participant K as Karte (iframe)
    participant L as loader.js (Seite)
    participant P as Portal (Overlay)

    N->>F: „Kannst du im Ticketsystem nachsehen?“
    F->>B: connector_hints(user, Text, Modell)
    B-->>F: Ticketsystem, kein Zugriff, beantragbar
    F->>K: Ereignis embeds an diese Antwort
    F->>M: Systemnachricht + <self_service_hint>
    M-->>N: „Das Ticketsystem ist für Sie nicht freigeschaltet …“
    K->>L: wss-ping
    L-->>K: wss-pong (Farbschema)
    N->>K: Klick „Zugriff beantragen“
    K->>L: wss-open #connectors/mcp:tickets
    L->>P: Overlay, Antrag zu diesem Konnektor aufgeklappt
    N->>P: Begründung, „Antrag stellen“ (source portal)
```

## Erkennung

Ein Konnektor zählt nur, wenn er aktiv ist, die Person keinen Zugriff hat (`has_connection_access` von Open WebUI) und er nicht verborgen ist. Verborgene Konnektoren sieht im Katalog nur, wer Zugriff hat; der Hinweis nennt sie deshalb nie. Admins haben immer Zugriff und bekommen keine Hinweise.

| Grund | Wann | Stärke |
|---|---|---|
| `name` | Name, ID oder ein Suchbegriff der Admins steht als ganzes Wort in der Nachricht (`Git-Server`, `crm`, `YouTrack`). | sicher |
| `catalog` | Titel oder Schlagwort eines Katalogeintrags, den die Person sehen darf. | sicher |
| `description` | Mindestens `min_description_hits` (Standard 2) verschiedene Wörter aus der Beschreibung bzw. Kurzbeschreibung im Katalog. Vergleich über die ersten 6 Buchstaben (`Kundendaten` ~ `Kundendatenbank`), ohne Füllwörter. Entfällt, wenn ein anderer Konnektor beim Namen genannt ist. | Heuristik |
| `model` | Das gewählte Modell hat den Konnektor in `meta.toolIds`, die Nachricht hat aber keinen Bezug zu ihm. | nur Hinweis an das Modell, **nie Karte** |

**Gemeinsame Begriffe zählen nicht (ab 2.1.1).** Suchbegriffe und Beschreibungswörter, die mehr als zwei aktive Konnektoren teilen (`CHAT_COMMON`), und Katalog-Schlagworte an mehr als einem Konnektor unterscheiden nichts und lösen keinen Hinweis aus. Name, ID und Katalogtitel gelten immer.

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
Hinweis der Plattform, nicht von der Person geschrieben.
Diese Konnektoren gibt es hier, die Person hat aber keinen Zugriff. Du kannst sie in diesem Chat nicht aufrufen:
- Ticketsystem: Vorgänge und Störungsmeldungen aus dem Service-Desk lesen (für die Person nicht freigeschaltet, noch nicht beantragt). Nach der Freigabe meldet sich die Person beim ersten Aufruf selbst beim Dienst an.
So gehst du damit vor:
- Braucht die Anfrage einen dieser Konnektoren, sag das zu Beginn in einem Satz. Erfinde keine Daten daraus und tu nicht so, als hättest du ihn genutzt.
- Noch nicht beantragt: Die Person kann den Zugriff über die Karte, die zu deiner Antwort angezeigt wird oder im Self-Service: [Self-Service](/self-service#connectors) beantragen.
…
</self_service_hint>
```

Enthalten sind nur Name, Beschreibung, eigener Stand und die „Hinweise für Nutzende“ aus den Katalogangaben. Nie URLs, Zugangsdaten oder Gruppen. Der Block wird bei jeder Anfrage neu berechnet und nicht im Chat gespeichert. Hintergrundaufgaben (Titel, Tags, Folgefragen) bekommen ihn nicht.

## Die Karte

Der Filter hängt die Karte mit dem Ereignis `embeds` an die Antwort, zu der die Nachricht gehört. Open WebUI speichert sie mit der Nachricht, sie bleibt nach dem Neuladen und erscheint **über** dem Antworttext (Position gibt Open WebUI vor). Karten gibt es nur für Konnektoren mit Bezug zur aktuellen Nachricht. Konnektoren, die nur im Modell hinterlegt sind, kennt allein das Modell (bis 2.1.0 standen sie bei der ersten Nachricht auf der Karte). Je Konnektor zeigt sie Name, Beschreibung und Stand: „Zugriff beantragen“, „Antrag läuft“ mit Link auf „Meine Anträge“ oder „Nicht beantragbar“ mit Grund.

**Warum ein Skript in der Seite?** Open WebUI rendert die Karte in einem abgeschotteten iframe (`sandbox` ohne `allow-same-origin` und ohne `allow-popups-to-escape-sandbox`). Ein normaler Link daraus öffnet einen Tab, der ebenfalls abgeschottet ist: Dort kann das Portal die Anmeldung nicht lesen und bleibt leer. Deshalb schickt die Karte beim Klick eine Nachricht (`wss-open` mit festem Ziel wie `#connectors/mcp:tickets`) an das Skript, das die Event-Function in `static/loader.js` schreibt. Das Skript öffnet das Portal als Overlay mit aufgeklapptem Antrag, genau wie der Eintrag in der Seitenleiste. Es nimmt nur Nachrichten von iframes in einer Chat-Antwort oder einem Tool-Aufruf an und nur Ziele `#connectors[/Schlüssel]`, `#plugins[/Eintrag]` und `#mine`. Auf `wss-ping` antwortet es mit Farbschema und Schrift, damit die Karte zu Open WebUI passt.

Das Skript schreibt die Event-Function, wenn `chat_links` **oder** `sidebar_enabled` an ist. `chat_links` allein schreibt den Block, ohne den Eintrag in der Seitenleiste zu zeigen. Ohne Skript zeigt die Karte beim Klick den Hinweis, den Link mit Strg- bzw. ⌘-Klick zu öffnen (vom Nutzer geöffnete Tabs sind nicht abgeschottet).

## Der Button (optional)

Mit der Karte ist der Button nicht nötig. Er stellt den Antrag ohne Umweg über das Portal und bleibt als Option für ausgewählte Modelle. Open WebUI zeigt eine Action unter **jeder** Antwort der Modelle, denen sie zugeordnet ist (oder aller, wenn sie global ist). Ein Button nur unter passenden Antworten ist nicht möglich (`utils/models.py`, 0.14.3). Deshalb sucht der Button beim Klick selbst:

1. Er liest die letzte Nachricht der Person vor der Antwort **und die Antwort selbst**. Mit dem Filter nennt das Modell den fehlenden Konnektor in seiner Antwort, das trägt auch nach „Wie beantrage ich das?“.
2. Gibt es Treffer, bietet das Formular nur diese an. Sonst alle Konnektoren, die die Person beantragen kann (aktiv, nicht verborgen, beantragbar, ohne Zugriff, ohne laufenden Antrag). Der Button ist damit auch ein allgemeiner Weg zum Konnektor-Antrag.
3. Laufende Anträge und nicht beantragbare Konnektoren nennt das Formular, bietet sie aber nicht an.

Der Antrag läuft wie im Reiter „Konnektoren“: Art `connector`, Quelle `chat`, für sich oder für eigene Gruppen (Teams kennt Open WebUI bei Verbindungen nicht). Es gelten dieselben Limits, Zuständigkeiten, Inbox-Nachrichten, das Rate-Limit (`write`) und das Audit-Log. Freigeben kann der Button nichts.

**Formular.** `form = "form"` (Standard) öffnet einen Dialog mit Auswahl und Begründung. Dafür nutzt die Action das Ereignis `request:elicitation`, das Open WebUI für MCP-Server mitbringt (`ElicitationDialog.svelte`, JSON-Schema mit `oneOf`). Der Titel des Dialogs ist `dialog_title`. `form = "simple"` nutzt zwei einfache Dialoge (`input` mit Auswahl, dann Textfeld) und beantragt nur für die Person selbst, als Rückfall, falls sich der Formular-Dialog ändert.

## Einrichtung

1. Self-Service auf 2.1.1 aktualisieren, alle Replicas neu starten. Health `GET /self-service/api/health` muss `"chat": {"registered": true, "api": 3}` melden.
2. In den Valves der Event-Function `chat_links` einschalten (oder `sidebar_enabled`). Health meldet danach `sidebar.installed: true`, `sidebar.chat_links: true`. Das Static-Verzeichnis muss beschreibbar sein, wie für die Seitenleiste.
3. `functions/connector_hint_filter.py` als Function einfügen, aktivieren und **global** schalten (sonst je Modell unter „Filter“ zuordnen).
4. Optional `functions/connector_request_action.py` für ausgewählte Modelle; im Filter dann `action_label` setzen, damit das Modell den Button nennt.
5. Für die wichtigsten Konnektoren Suchbegriffe pflegen, sehr allgemeine Namen auf „im Chat erkennen: aus“ setzen.
6. Abnahme: Testperson ohne Zugriff fragt nach einem Konnektor → Antwort nennt ihn, Karte hängt an der Antwort, „Zugriff beantragen“ öffnet das Overlay mit aufgeklapptem Antrag, Antrag erscheint unter „Zu prüfen“. Browser-Konsole ohne Fehler.

### Valves Filter

| Valve | Standard | Bedeutung |
|---|---|---|
| `priority` | 0 | Reihenfolge unter den Filtern |
| `check_model` | an | Konnektoren des gewählten Modells ohne Zugriff nennen |
| `use_description` | an | Erkennung auch über die Beschreibung |
| `min_description_hits` | 2 | verschiedene Beschreibungswörter für einen Treffer |
| `max_hints` | 3 | höchstens so viele Konnektoren je Nachricht |
| `include_blocked` | an | auch Konnektoren ohne Antragsmöglichkeit nennen |
| `suggest_catalog` | an | Katalogeinträge vorschlagen, deren Titel in der Nachricht steht ([discovery.md](discovery.md)) |
| `max_suggestions` | 3 | höchstens so viele Katalogvorschläge je Nachricht |
| `card` | an | Karte an der Antwort, nur für Treffer in der Nachricht |
| `notify` | aus | zusätzlich ein Toast, gleiche Regeln |
| `action_label` | leer | nur mit der Action: Name des Buttons, den der Hinweis nennt |
| `portal_base_url` | leer | absolute Adresse für Links, sonst relativ |
| `timeout_seconds` | 2 | danach ohne Hinweis weiter |
| `discovery_tool_id` | leer | ID des Tools „Plugin Discovery“, das der Filter in jedem Chat zuschaltet ([discovery.md](discovery.md#einrichtung)) |

### Valves Action

| Valve | Standard | Bedeutung |
|---|---|---|
| `priority` | 0 | Reihenfolge der Buttons |
| `form` | `form` | `form` = Formular, `simple` = einfache Dialoge, nur für sich |
| `allow_groups` | an | eigene Gruppen als Ziel anbieten |
| `check_model`, `use_description`, `min_description_hits` | wie Filter | Erkennung beim Klick |
| `dialog_title` | „Konnektor freischalten“ | Titel des Dialogs |
| `timeout_seconds` | 240 | so lange bleibt das Formular offen (Open WebUI begrenzt auf 60 bis 240) |

## Schnittstelle `app.state.wss_chat` (API 3)

| Aufruf | Ergebnis |
|---|---|
| `await connector_hints(user_id, text, model, use_description, min_description_hits, check_model, limit)` | `{"enabled", "portal", "hints": [{key, name, description, display_name, display_description, notes, reason, matched, model, state, blocked_reason, auth_label, personal_login, target}]}`; `state` = `requestable`, `pending`, `blocked`; `reason` siehe [Erkennung](#erkennung); `model` = Name des Modells, wenn der Konnektor daran hinterlegt ist, sonst leer |
| `await connector_form(user_id, text, model, …)` | `{"enabled", "detected", "options": [{key, name, description}], "groups": [{id, name}], "pending": [Namen], "blocked": [{name, reason}]}` |
| `await request_connector(user_id, key, scope="me"\|"group:<id>", justification, request)` | `{"ok": true, "id", "name", "personal", "portal"}` oder `{"ok": false, "error", "status"}` |

Weitere Aufrufe (Discovery, eigene Konnektoren und Anträge, `hint_card`): [discovery.md](discovery.md#schnittstelle-appstatewss_chat).

`api` steigt nur bei inkompatiblen Änderungen: 2 (ab 2.1.0) mit Discovery und Karten, 3 (ab 2.1.1), weil der Grund `model` seitdem nur noch „ohne Bezug zur Nachricht“ heißt. Filter, Action und Tool prüfen `api >= 3`; alle vier Dateien gehören zusammen.

## Grenzen und Hindernisse

- **Karte im abgeschotteten iframe.** Die Karte kommt nicht an die Anmeldung und kann den Antrag nicht selbst stellen. Der Link braucht das Skript in `static/loader.js` (Valve `chat_links`), sonst nur Strg-Klick. Das Skript hängt am Static-Verzeichnis von Open WebUI und an dessen Seitenaufbau (`[id$="-embeds-container"]`); beides steht in der Upgrade-Checkliste. Ein Antrag direkt in der Karte ginge nur mit einem kurzlebigen, signierten Schlüssel im Chatverlauf und ist bewusst nicht umgesetzt.
- **Karte über dem Text, Farbschema.** Open WebUI setzt Einbettungen über den Antworttext. Ohne Skript richtet sich hell/dunkel nach dem Betriebssystem. In geteilten Chats (nur lesen) zeigt Open WebUI keine Einbettungen.
- **Button unter jeder Antwort (nur mit der Action).** Open WebUI blendet Actions nicht abhängig vom Inhalt ein. Deshalb ist die Karte der Standard; die Action sucht beim Klick selbst und taugt ohne Treffer als allgemeiner Antragsweg.
- **Formular über ein MCP-Ereignis (nur Action).** `request:elicitation` ist für MCP-Server gedacht, nicht als dokumentierte Plugin-Schnittstelle. Ändert Open WebUI Name oder Format, bleibt der Dialog leer oder erscheint nicht; dann `form = simple`. Steht in der Upgrade-Checkliste ([kompatibilitaet.md](kompatibilitaet.md)).
- **Konnektoren über LiteLLM.** Der Self-Service sieht nur Verbindungen aus `tool_server.connections`. MCP-Server, die nur über LiteLLM angebunden sind, kennt er nicht; für sie gibt es weder Katalog noch Hinweis noch Antrag. Ihr Zugriff hängt an LiteLLM-Teams und -Keys.
- **Erkennung ist Wortvergleich.** Synonyme, Tippfehler und Umschreibungen ohne Suchbegriff findet sie nicht, und allgemeine Namen lösen zu oft aus. Gegenmittel sind gepflegte Suchbegriffe und `chat_hint = false`. Eine semantische Erkennung (z. B. über das vorhandene Embedding-Modell) wäre eine Erweiterung, kostet aber je Nachricht einen Aufruf.
- **Das Modell muss mitspielen.** Der Hinweis ist eine Anweisung im Systemprompt. Kleine Modelle ignorieren sie gelegentlich oder erwähnen Konnektoren, wo es nicht passt. Die Karte erscheint unabhängig davon.
- **Sichtbarkeit.** Der Hinweis verrät, dass es einen Konnektor gibt, wie es der Reiter „Konnektoren“ heute schon tut. Was niemand ohne Zugriff kennen soll, bitte verbergen.
- **Replicas und Code-Updates.** Jede Replica registriert die Schnittstelle beim Start. Nach einem Code-Update der Event-Function alle Replicas neu starten, sonst arbeiten Filter und Action dort mit dem alten Stand (wie Routen und Guard).
- **Deutsch.** Füllwörter, Hinweis und Toasts sind deutsch. Englische Fragen werden über Namen und Suchbegriffe erkannt, über Beschreibungen nur eingeschränkt.
