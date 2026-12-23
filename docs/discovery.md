# Plugin Discovery im Chat (ab 2.1.0)

Der Self-Service kommt in den Chat: Wer fragt „Welche Konnektoren kann ich nutzen?“, „Welche KI-Anwendungen gibt es für den Einkauf?“ oder „Wie ist der Stand meiner Anträge?“, bekommt eine Karte mit dem eigenen Stand und dem Weg ins Portal. Wer einen Skill oder ein Modell beim Namen nennt, das er noch nicht nutzt, bekommt den Eintrag als Karte vorgeschlagen. Baut auf dem Konnektor-Hinweis auf ([chat-hinweis.md](chat-hinweis.md)).

Das LLM erzeugt dabei weder HTML noch Links. Alle Karten rendert der Self-Service (`src/wss/rich_ui.py`), Rechte und Stand kommen aus derselben Logik wie im Portal. Anträge stellt die Person im Portal; im Chat wird nichts beantragt oder freigegeben.

## Bausteine

| Baustein | Datei | Art | Aufgabe |
|---|---|---|---|
| Self-Service | `functions/workspace_self_service.py` | Event | Schnittstelle `app.state.wss_chat` (API 3): Discovery, eigene Konnektoren, eigene Anträge, Karten |
| Plugin Discovery | `workspace_tools/plugin_discovery.py` | Tool | Drei Methoden für das Modell, Rückgabe Karte + Kontext |
| Konnektor-Hinweis | `functions/connector_hint_filter.py` (1.3.0) | Filter | Konnektor-Hinweis wie bisher, dazu Katalogvorschläge; schaltet das Tool optional in jedem Chat zu |
| Skript in der Seite | Block in `static/loader.js` (Valve `chat_links`) | von der Event-Function geschrieben | Öffnet auf Klick in einer Karte das Portal-Overlay an der richtigen Stelle |

## Was wann greift

| Frage | Wer | Karte |
|---|---|---|
| „Welche Konnektoren kann ich nutzen?“ | Tool `list_my_connectors` | Nutzbar / Antrag läuft / Beantragbar / Nicht beantragbar |
| „Welche KI-Anwendungen gibt es für den Einkauf?“ | Tool `discover_plugins("Einkauf")` | Treffer aus dem Katalog mit Stand |
| „Wie ist der Stand meiner Anträge?“ | Tool `list_my_requests` | Letzte Anträge mit Status und Entscheidungskommentar |
| „Prüfe meine offenen GitHub Pull Requests.“ | Filter (Name/Suchbegriff) | Konnektor nicht freigeschaltet, „Zugriff beantragen“ |
| „Erstelle einen 8D-Report …“ | Filter (Katalogtitel) | Skill „8D-Report“, „Hinzufügen“ |

Der Filter arbeitet ohne Modellaufruf und erkennt nur Namen: Konnektoren über Name, ID und Suchbegriffe, Katalogeinträge über ihren Titel. `list_my_connectors` zeigt immer die vollständige Liste; die Tool-Beschreibung erlaubt es dem Modell ab 1.1.0 nur bei einer ausdrücklichen Frage nach der Übersicht. Themen wie „Einkauf“ sind Sache des Tools; so erscheinen Einträge nicht zweimal.

## Discovery: Suche und Stand

`discover_plugins(query, item_type)` durchsucht die für die Person sichtbaren, geprüften Katalogeinträge und Konnektoren ohne sichtbaren Eintrag. Punkte je Fundstelle (ganze Wörter, Umlaute gefaltet): Suchbegriff/Name eines Konnektors 100, Titel 80, Schlagwort 60, Kategorie 40, Wortanfang im Titel 30, im Schlagwort 20, in der Kurzbeschreibung 15 (je höchstens zweimal). Treffer ab 25 Punkten und mit mindestens der Hälfte der Punkte des besten Treffers, höchstens 5 (Valve `max_results`, bis 10). Kein Embedding, kein zusätzlicher LLM-Aufruf.

| Stand | Bedeutung | Knopf |
|---|---|---|
| `added` / `ready` | Lesezugriff bzw. Konnektor nutzbar | Details |
| `requested` / `pending` | Antrag läuft | Meine Anträge |
| `available` / `requestable` | sichtbar, noch nicht nutzbar | Hinzufügen bzw. Zugriff beantragen |
| `blocked` | Konnektor nimmt keine Anträge an | – |

Ziele sind nur Portal-Anker: `#plugins/<Eintrag>` (Details mit Formular „Hinzufügen“), `#connectors/<Schlüssel>` (Konnektor gefiltert, Antrag aufgeklappt), `#mine`, `#plugins`, `#connectors`. Das Portal prüft beim Öffnen neu; der Stand auf der Karte ist eine Momentaufnahme mit Uhrzeit.

## Einrichtung

1. Self-Service auf 2.1.1 aktualisieren, alle Replicas neu starten. Health: `"chat": {"registered": true, "api": 3}`.
2. Valve `chat_links` an (oder `sidebar_enabled`), sonst öffnen Klicks in Karten das Portal nicht.
3. `workspace_tools/plugin_discovery.py` unter Arbeitsbereich → Tools einspielen, ID `wss_plugin_discovery`, Lesezugriff für alle.
4. Filter `functions/connector_hint_filter.py` (1.3.0) aktualisieren, global. Valve `discovery_tool_id = wss_plugin_discovery` schaltet das Tool in jedem Chat zu (siehe Hindernisse), sonst das Tool den Modellen zuordnen.
5. Modelle mit nativem Function Calling betreiben (Erweiterte Parameter → Function Calling: Nativ). In vLLM Tool-Calling mit passendem Parser aktivieren.
6. Katalog pflegen: aussagekräftige Titel, Schlagworte, Kategorien; bei Konnektoren Suchbegriffe.

Abnahme: die fünf Fragen oben mit einer Testperson; Klick auf jeden Knopf öffnet das Overlay an der richtigen Stelle; Browser-Konsole ohne Fehler.

## Schnittstelle `app.state.wss_chat`

Zusätzlich zu den Aufrufen für Hinweis und Button ([chat-hinweis.md](chat-hinweis.md#schnittstelle-appstatewss_chat-api-3)):

| Aufruf | Ergebnis |
|---|---|
| `await discover(user_id, query, item_type="", limit=5, render=True)` | `{"enabled", "query", "results": [{catalog_id, item_type, type_label, title, summary, category, state, target, score, matched}], "html"}` |
| `await my_connectors(user_id, render=True)` | `{"enabled", "items": [{key, name, description, state, blocked_reason, meta, personal_login, target}], "html"}` |
| `await my_requests(user_id, limit=8, render=True)` | `{"enabled", "items": [{id, kind, target_type, name, status, date, note}], "html"}` |
| `hint_card(hints, suggestions, only=None)` | HTML der Hinweiskarte |
| `connector_hints(…, include_catalog=True, max_suggestions=3)` | zusätzlich `suggestions` (Katalogeinträge per Titel); `display_name` für die Karte, `name` (Admins) für den Prompt |

Die Person kommt immer aus `__user__`, nie vom Modell. Antworten enthalten keine Zugangsdaten, URLs, Gruppen oder Inhalte von Anträgen.

## Sicherheit

- Sichtbarkeit wie im Portal: Katalog nur veröffentlicht, nicht zur Prüfung markiert, für alle oder eigene Gruppen; Konnektoren ohne verborgene und deaktivierte.
- Karten: alle Texte escaped, Ziele nur aus einer festen Liste (Python und `loader.js` prüfen dasselbe Muster), keine Tokens im HTML. Das Skript in der Seite nimmt Nachrichten nur von iframes in einer Chat-Antwort oder einem Tool-Aufruf an und verrät auf `wss-ping` nur Farbschema und Schrift.
- Prompt: Name und Beschreibung von Konnektoren pflegen Admins. Katalogtexte pflegen Anbietergruppen; im Systemprompt stehen nur Titel, einzeilig und ohne Anführungszeichen oder spitze Klammern, ausdrücklich als Daten. Das Tool gibt Katalogtexte als Daten zurück und sagt das dem Modell.
- Tool und Filter sind nur lesend. Open WebUI prüft beim Aufruf selbst, ob die Person das Tool bzw. einen Konnektor nutzen darf.

## Grenzen und Hindernisse

- **Standard-Tools eines Modells.** Open WebUI wählt die Tools eines Modells im Browser nur vor, wenn die Tool-Liste schon geladen ist (das passiert erst beim Öffnen des „+“-Menüs). Im Test kam das Tool so nicht an. Abhilfe: Filter-Valve `discovery_tool_id`; Open WebUI wertet `tool_ids` erst nach den Filtern aus.
- **Eine Runde mehr.** Jeder Tool-Aufruf kostet eine zweite Generierung. Deshalb erkennt der Filter Namen ohne Modell, und das Tool ist für offene Fragen. Die drei Tool-Beschreibungen kosten zusätzlich einige hundert Token je Anfrage.
- **Tool-Calling der Modelle.** Ob Qwen, GPT-OSS und Mistral das Tool zuverlässig und nur bei Bedarf aufrufen, hängt von Modell und vLLM-Parser ab. Im Repository ist das nur mit einem nachgebauten Modell geprüft; die Bewertung mit den echten Modellen (Testfragen inkl. allgemeiner Fragen ohne Bedarf) steht aus.
- **Name des Tool-Aufrufs.** Open WebUI zeigt über der Karte den Funktionsnamen (`list_my_connectors` usw.) klein an. Englische Namen helfen den Modellen beim Aufruf.
- **Konnektoren über LiteLLM** sieht der Self-Service nicht ([chat-hinweis.md](chat-hinweis.md)).
- **Persönliche Anmeldung (OAuth)** zeigt die Karte nur als Hinweis („Persönliche Anmeldung beim ersten Aufruf“). Den Stand der eigenen Verbindung prüft erst 2.2.
- **Karten bleiben im Chat.** Alte Karten zeigen den Stand von damals (mit Uhrzeit); das Portal prüft beim Klick neu.
