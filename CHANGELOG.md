# Changelog

## 2.1.1 – 2026-12-24 (Open WebUI 0.14.3)

Mindestversion Open WebUI 0.14.3, ältere Versionen werden nicht mehr unterstützt (für 0.13.x und 0.14.0 bleibt 2.1.0). Update: [docs/betrieb.md](docs/betrieb.md#update-auf-211-open-webui-0143). Keine neuen Tabellen oder Spalten.

- **Anmeldung per Cookie:** Ab Open WebUI 0.14.2 liegt im Browser kein Token mehr im localStorage. Mit 2.1.0 leitete das Portal deshalb sofort auf `/` um, und der Eintrag in der Seitenleiste erschien nicht. Portal (`ui/app.js`) und Seitenleiste (`ui/loader.js`) melden sich jetzt mit dem HttpOnly-Cookie von Open WebUI an. Die Seitenleiste erkennt An- und Abmeldung über die Anmeldeseite und den Kanal `webui-session`.
- **Herkunftsprüfung statt Bearer-Pflicht:** Schreibende Aufrufe brauchen den Bearer-Header (Skripte, API-Keys) oder kommen aus einer Seite derselben Herkunft (Fetch Metadata, `_require_write_auth` ersetzt `_require_bearer`). Fremde Seiten, Nachbar-Subdomains und abgeschottete Rahmen bekommen `403`.
- **Sitzung im Overlay:** Läuft der Zugangstoken ab (ab 0.14.2 nach 15 Minuten), erneuert das Portal die Sitzung über Open WebUI im Elternfenster und wiederholt den Aufruf einmal. Eingaben im Portal zählen als Aktivität für `BROWSER_SESSION_IDLE_TIMEOUT`, Abmeldungen in anderen Tabs gelten auch im Portal.
- **Compliance-Check:** prüft die Rechte aus Open WebUI 0.14.1 (`features.tether`, `sharing.canvas`, `sharing.public_canvas`, `sharing.artifacts`, `sharing.public_artifacts`), solange die Funktion global an ist. Neues Valve `policy_exempt_permissions` für bewusst freigegebene Rechte.
- **Archivierte Konten (Open WebUI ab 0.14.1):** Offene Anträge werden beim Event `user.archived` zurückgezogen, die stündliche Wartung fängt verpasste Events ab (`archived_closed`). Archivierte zählen nicht als Prüfende oder Empfänger:innen, damit der Rückfall auf die Admins greift. Neues Modul `src/wss/ops/archived.py`.
- **Karte nur für den passenden Konnektor** (Filter 1.3.0, Plugin Discovery 1.1.0): Konnektoren, die nur am Modell hinterlegt sind, standen bei der ersten Nachricht ohne Bezug auf der Karte und verdrängten echte Treffer. Sie stehen jetzt nur noch im Hinweis an das Modell. Begriffe, die viele Konnektoren teilen („Projekte“, „Dokumente“), zählen nicht mehr. Ist ein Konnektor beim Namen genannt, entfallen Treffer über ähnliche Beschreibungen. Discovery zeigt nur Treffer nahe am besten, eine leere Suche liefert keine Liste, und `list_my_connectors` ist auf ausdrückliche Übersichtsfragen beschränkt. Event-Function, Filter und Tool gemeinsam aktualisieren.
- **Zuständigkeit und Benachrichtigung passen zusammen** (Konsistenzprüfung des gesamten Codes):
  - Datenverantwortliche eines Konnektors sehen den Reiter „Zu prüfen“. Bisher bekamen sie die Nachricht mit dem Link dorthin, der Reiter fehlte aber.
  - Mitglieder von Untergruppen, die entscheiden dürfen, bekommen auch die Nachricht.
  - Ohne Approver-Gruppe oder ohne deren Mitglieder gehen Anträge auf Wissensdatenbanken und Freigaben an die Admins statt an niemanden, ebenso die Erinnerung zur Rezertifizierung bei leerer Gruppe.
  - „Neu prüfen“ und der Wechsel der Anbietergruppe benachrichtigen nur, wer handeln darf (Anbietergruppe, sonst Admins).
- **Reiter „Konnektoren“:** Ein fehlgeschlagener oder gerade bearbeiteter Antrag gilt als offen. Bisher bot das Portal das Formular an, der Antrag endete dann mit `409`.
- **Retention:** behält bei Katalog-Anträgen Eintrag, Objekt und Anbietergruppe. Bisher war danach nicht mehr erkennbar, worauf sich die Entscheidung bezog.
- **Chat:** Ein verborgener Konnektor verdrängt in der Discovery keine sichtbaren Treffer. Katalogvorschläge des Filters funktionieren auch mit `enable_connector` aus. Karten sprechen wie Portal, Inbox und Action mit „Sie“ und nennen angenommene Tools „Angenommen“.
- **Schnittstelle API 3:** Filter 1.3.0, Plugin Discovery 1.1.0 und Action 1.1.0 verlangen dieselbe Nummer, eine ältere Event-Function fällt damit auf. Vorher prüfte die Action nur API 1.
- **Reiter „Betrieb“:** Texte für `revocation_stuck` und `sidebar_not_installed`, richtiger Text für `valves_invalid`.
- **Nur noch Open WebUI 0.14.3:** `required_open_webui_version: 0.14.3` in allen vier Functions. Ausgebaut: optionale Teams-Erkennung, Events `function.enable_started`/`function.disable_started`, Rückfall-Namen für empfangene Events (jetzt direkt aus `EVENTS`), Rückfälle für fehlendes `archived_at` und den fehlenden Aktivitäts-Endpunkt. Admins werden über den Filter `archived: False` gelesen.
- **Testziel nur noch Open WebUI 0.14.3:** Smoke-Test mit einem Profil (FastAPI 0.163.2, Pydantic 2.13.4), CI mit einem Job, `tools/check.sh` ohne `PY013`/`PY014`, `local_env.sh` installiert standardmäßig 0.14.3. Der Integrationstest bricht ab, wenn eine Replica eine andere Version hat (`--expect-version`).
- **Doku:** Fundstellen auf 0.14.3 geprüft und korrigiert. Die Chat-Built-ins legen Modelle und Skills über `create_new_model` und `create_new_skill` an, die Skill-Liste kommt als verstecktes Tool-Ergebnis, Functions liegen unter `/admin/functions`. Überholte Aussagen berichtigt, u. a. Guard bei deaktivierter Function (blockiert), Tool-Annahme (installiert nichts), Entzug von Konnektor-Zugriffen im Portal, `frame-ancestors`, Rückbau mit `selfservice_catalog`; fehlende Valves, Health-Meldungen, Audit-Aktionen und API-Felder ergänzt.
- **Integrationstest:** meldet sich im Browser über das Anmeldeformular an und prüft Aktivitätsmeldung und leeren localStorage. `local_env.sh` setzt `ACCESS_TOKEN_MAX_AGE=4h` für die Test-Clients.
- **Tests:** Smoke-Test 486 Checks (0.14.3), darunter 24 zur Konsistenz. Sie vergleichen auch README und Doku mit dem Code: Valves, Endpunkte, Health-Meldungen, Audit-Aktionen, Tabellen, Module. Integrationstest gegen 0.14.3: 116 von 116, erstmals mit Chat-Hinweis im echten Chat, Untergruppen und echter Inbox. Vor der Umstellung zusätzlich gegen 0.14.0: 100 von 100.

## 2.1.0 – 2026-12-17 (Version 2 wird Standard)

Erste Version 2 auf `main`, inhaltlich gleich 2.1.0-preview. Der Eintrag fasst die Vorabversionen seit 1.0.0 zusammen, Einzelheiten stehen darunter. Update von 1.0.0: [docs/betrieb.md](docs/betrieb.md#update-auf-210).

- **Katalog „Plugins“** (2.0.0-phase1, 2.0.0-phase1.1): geprüfte Modelle, Skills, Prompt-Vorlagen, Wissensdatenbanken, Tools und Konnektoren, Hinzufügen als Antrag (Art `access`), Anbietergruppen, Sichtbarkeit als Grenze, „neu prüfen“ bei Änderungen am Objekt.
- **Seitenleiste** (2.0.0-spike): optionaler Eintrag „Plugins“, öffnet das Portal als Overlay.
- **Konnektor-Hinweis im Chat** (2.0.0-phase1.2): Filter `functions/connector_hint_filter.py`, Karte an der Antwort mit Weg zum Antrag, optionale Action.
- **Plugin Discovery im Chat** (2.1.0-preview): Tool `workspace_tools/plugin_discovery.py`, Karten für Katalog, eigene Konnektoren und eigene Anträge.
- **Ohne neue Einstellungen** ändert sich für Nutzer:innen nichts Sichtbares: Der Reiter „Plugins“ erscheint mit dem ersten veröffentlichten Eintrag, Seitenleiste und Links aus dem Chat erst mit ihren Valves, die Funktionen im Chat erst mit Filter und Tool.
- **Datenbank:** neue Tabelle `selfservice_catalog` und Unique-Index `uq_wss_open_access`. Mit `auto_migrate` an legt die Function beides beim Start an, sonst `sql/postgresql/schema.sql` einspielen.
- **Tests:** Smoke-Tests 422 (0.13) bzw. 423 (0.14). Integrationstests mit 2.1.0 gegen Open WebUI 0.13.0 und 0.14.0 (zwei Replicas, PostgreSQL, Redis, Browser) je 100 von 100, die Schnittstelle für den Chat ist auf beiden Replicas registriert.
- **Offen:** Chat-Hinweis und Discovery sind noch nicht in den Integrationstests und noch nicht mit echten Modellen (vLLM-Tool-Parser) geprüft. Aus dem Code-Review der Phase 1 stehen S06 und S08 bis S12 für Phase 2 aus.

## 2.1.0-preview – 2026-12-17 (Plugin Discovery im Chat)

Der Self-Service kommt in den Chat: eigene Konnektoren, passende Katalogeinträge und eigene Anträge als Karte mit Weg ins Portal. Details: [docs/discovery.md](docs/discovery.md).

- **Karten aus einer Hand:** neues Modul `src/wss/rich_ui.py`. Der Self-Service rendert alle Karten (Hinweis, Discovery, Konnektoren, Anträge) gleich, passend zu Open WebUI in hell und dunkel (Farbschema und Schrift über das Skript in der Seite), mobil umbrechend, mit Uhrzeit des Stands. Texte escaped, Ziele nur feste Portal-Anker.
- **Schnittstelle API 2** (`app.state.wss_chat`): `discover`, `my_connectors`, `my_requests`, `hint_card`; `connector_hints` mit Katalogvorschlägen. Discovery ohne Embedding und ohne LLM-Aufruf, nur sichtbare und geprüfte Einträge, Konnektoren ohne sichtbaren Eintrag wie im Reiter „Konnektoren“.
- **Neues Tool** `workspace_tools/plugin_discovery.py` (`discover_plugins`, `list_my_connectors`, `list_my_requests`): nur lesend, gibt Karte und Kontext zurück.
- **Filter 1.2.0:** schlägt Katalogeinträge vor, deren Titel in der Nachricht steht; Karten kommen aus dem Self-Service; Valve `discovery_tool_id` schaltet das Tool in jedem Chat zu (Open WebUI wählt Standard-Tools eines Modells im Browser nicht zuverlässig vor). Systemprompt nur mit Texten der Admins, Katalogtitel als zitierte Daten.
- **Portal:** `#plugins/<Eintrag>` öffnet die Details mit „Hinzufügen“; `#connectors/<Schlüssel>` zeigt den Namen im Suchfeld.
- **Skript in der Seite:** nimmt auch Karten aus Tool-Aufrufen an, Ziel `#plugins[/<Eintrag>]`, antwortet mit Farbschema und Schrift.
- **Tests:** Smoke-Tests 422 (0.13) bzw. 423 (0.14), neu 30 Checks (Discovery, Konnektoren, Anträge, Vorschläge, Härtung, Tool). Live in Open WebUI 0.14.0 mit nativem Tool-Calling (nachgebautes Modell) geprüft und fotografiert: hell, dunkel, mobil, Klickpfade ins Portal.

## 2.0.0-phase1.2 – 2026-12-16 (Konnektor-Hinweis im Chat)

Fragt jemand im Chat nach einem Konnektor, der für die Person nicht freigeschaltet ist, sagt das Modell das jetzt und an der Antwort hängt eine Karte mit Link zum Antrag. Details: [docs/chat-hinweis.md](docs/chat-hinweis.md).

- **Schnittstelle für den Chat:** neues Modul `src/wss/chat.py`. Die Event-Function legt auf jeder Replica `app.state.wss_chat` ab (API 1): Erkennung je Person, Auswahl für das Formular, Antrag aus dem Chat. Kein HTTP, kein Token. Health meldet `chat`.
- **Erkennung:** am Modell hinterlegte Konnektoren ohne Zugriff (Open WebUI überspringt sie sonst stillschweigend), Name, ID, Suchbegriffe, Titel und Schlagworte sichtbarer Katalogeinträge als ganze Wörter, optional Wörter aus der Beschreibung. Nie verborgene oder deaktivierte Konnektoren, nie Zugangsdaten, URLs oder Gruppen.
- **Neue Function** `functions/connector_hint_filter.py` (Filter): hängt bei einem Treffer einen Hinweis an die Systemnachricht und eine Karte an genau diese Antwort (Ereignis `embeds`, mit der Nachricht gespeichert). „Zugriff beantragen“ in der Karte öffnet das Portal-Overlay mit aufgeklapptem Antrag. Toast optional. Fehler, Zeitüberschreitung oder fehlende Schnittstelle lassen die Anfrage unverändert.
- **Valve `chat_links`** der Event-Function: schreibt das Skript in `static/loader.js` auch ohne Eintrag in der Seitenleiste. Es nimmt Nachrichten der Karte an (nur aus Chat-Antworten, nur Ziele `#connectors[/Schlüssel]` und `#mine`) und öffnet das Overlay; nötig, weil Links aus der abgeschotteten Karte in einem Tab ohne Anmeldung landen. Health `sidebar` meldet `entry` und `chat_links`.
- **Optionale Function** `functions/connector_request_action.py` (Action „Konnektor freischalten“, mit der Karte nicht nötig): sucht beim Klick in Frage und Antwort, bietet Treffer an (sonst alle beantragbaren Konnektoren) und stellt den Antrag für sich oder eine eigene Gruppe. Formular über `request:elicitation`, Rückfall `form = simple`.
- **Katalogangaben:** neue Felder `keywords` (Suchbegriffe für den Chat-Hinweis) und `chat_hint` (im Chat erkennen), im Reiter „Konnektoren“ pflegbar. Keine neue Tabelle oder Spalte, die Angaben liegen in `selfservice_connector_meta.data`.
- **Antragsquelle** `chat` für Anträge aus dem Button. Portal-Links `#connectors`, `#connectors/<Schlüssel>` (Antrag aufgeklappt) und `#mine`.
- **Tests:** Smoke-Tests 392 (0.13) bzw. 393 (0.14), neu 61 zu Schnittstelle, Filter, Karte, Skript und Action. Von Hand in Open WebUI 0.14.0 im Browser geprüft (Karte, Overlay, Rückfall ohne Skript, Action).

## 2.0.0-phase1.1 – 2026-12-15 (Korrekturen aus dem Code-Review der Phase 1)

Umgesetzt ist der Block „Vor dem Merge“ aus dem Code-Review vom 15.12.2026, dazu der schlanke Endpunkt für die Seitenleiste.

- **S01 Sichtbarkeit als Grenze:** Gruppenanträge nur für Gruppen, die den Eintrag sehen dürfen; Teams nur bei Einträgen für alle. Geprüft beim Antrag und bei der Freigabe (Sichtbarkeit inzwischen eingeschränkt: `409`). Das Formular bietet nur zulässige Zielgruppen an.
- **S02 Eine Zuständigkeit:** Sehen, Ablehnen und Freigeben richten sich nach der aktuellen Anbietergruppe des Eintrags. Der Wert vom Antragszeitpunkt bleibt im Payload für das Audit. Wechselt die Gruppe, bekommt die neue eine Nachricht über offene Anträge.
- **S03 Geprüfter Stand:** Jeder Eintrag speichert Owner und Fingerabdruck des Objekts (Modell, Skill, Tool, Prompt-Vorlage; Wissensdatenbanken nur den Owner). Weicht das Objekt ab, wird der Eintrag beim Ansehen, Hinzufügen, Freigeben oder stündlich in der Wartung als „neu prüfen“ markiert, ausgeblendet und die Anbietergruppe benachrichtigt. Wieder sichtbar nach Speichern mit „Objekt erneut geprüft“ durch jemanden, der das Objekt aufnehmen darf. Neue Spalten `baseline` und `review_reason`, Migration beim Start.
- **S04 Konnektoren:** Anträge aus dem Katalog speichern `catalog_id`; bei der Freigabe gelten die Katalogbedingungen (veröffentlicht, sichtbar, Zielgruppen). Anträge über den Reiter „Konnektoren“ bleiben unabhängig.
- **S05 Anbieterrechte:** Nur Gruppen in `catalog_provider_group_ids` gelten als Anbieter, auch beim Entscheiden. Steht die Gruppe eines Eintrags nicht mehr dort, entscheidet die zentrale Freigabe.
- **S07/P01 Seitenleiste:** neuer Endpunkt `/api/sidebar` (nur Schalter und Beschriftung). `loader.js` fragt nach einem vorübergehenden Fehler nach 10 Sekunden erneut, sonst alle 5 Minuten; der bisherige Stand bleibt bei Fehlern stehen.
- **Tests:** Smoke-Tests 331 (0.13) bzw. 332 (0.14), neu 23 Regressionstests für die Berechtigungsfälle. Integrationstests je 100 von 100 gegen Open WebUI 0.13.0 und 0.14.0, darunter die Migration einer 2.0.0-phase1-Datenbank. Der Integrationslauf wartet jetzt auf den Code-Hash, nicht nur auf die Version.

Bewusst für Phase 2 (laut Review): Rezertifizierung der Katalogzugriffe (S06), robusterer DOM-Einstieg (S08), File-Lock (S09), Link „in eigener Seite öffnen“ (S10), Race Conditions der Suche (S11), Barrierefreiheit des Overlays (S12), SQL-Filterung des Katalogs.

## 2.0.0-phase1 – 2026-12-15 (Katalog „Plugins“, Phase 1)

Phase 1 aus dem Plan „Version 2: Integrierter Marktplatz“: ein Schaufenster auf geprüfte Objekte, die es in Open WebUI schon gibt. Hinzufügen gibt Lesezugriff nach einem Antrag. Kopiert, installiert oder geladen wird nichts.

- **Katalog:** neue Tabelle `selfservice_catalog` mit Titel, Kurzbeschreibung, Beschreibung, Kategorie, Schlagworten, Anbietergruppe, Sichtbarkeit (alle oder Gruppen), Version und Status (Entwurf, veröffentlicht, abgekündigt). Alle sechs Inhaltstypen: Modell, Skill, Prompt-Vorlage, Wissensdatenbank, Tool, Konnektor.
- **Nur geprüfte Objekte:** Modelle, Skills und Tools von Admins oder dem Veröffentlichungskonto, eigene Prompt-Vorlagen und Wissensdatenbanken, Konnektoren mit Katalogangaben (Admins oder Datenverantwortliche).
- **Anbietergruppe:** Valve `catalog_provider_group_ids`. Mitglieder pflegen die Einträge ihrer Gruppe und entscheiden Zugriffsanträge darauf, Admins pflegen alles. Reiter „Katalog pflegen“.
- **Antragsart `access`:** Lesezugriff auf einen Eintrag für sich oder eigene Gruppen und Teams, Grants einzeln und idempotent. Prüfung zum Freigabezeitpunkt: Eintrag veröffentlicht und für die Person sichtbar, Objekt vorhanden, Entscheidung durch die aktuelle Anbietergruppe. Konnektoren laufen weiter über die Art `connector`. Neuer Unique-Index `uq_wss_open_access`.
- **Reiter „Plugins“:** Kacheln mit Stand je Person (verfügbar, beantragt, hinzugefügt), Suche, Filter nach Art und Kategorie, Details mit Konnektoren und Wissensdatenbanken eines Modells, Befehl einer Prompt-Vorlage, Anmeldung eines Konnektors. Keine Systemprompts, Prompt-Texte oder Zugangsdaten.
- **Schrift:** Das Portal nutzt die Schrift von Open WebUI (Inter aus `/assets/fonts`, gleiche Schriftliste), im Overlay auch die im Konto gewählte Schrift, Textgröße und das Farbschema. CSP um `font-src 'self'` ergänzt.
- **Audit:** `catalog_publish` (angelegt, geändert, mit Vorher-Stand) und `catalog_delete`.
- **Valve** `enable_access` (Standard an): Der Reiter erscheint für Anbieter immer, für alle anderen, sobald ein Eintrag sichtbar ist.
- **Tests:** Smoke-Tests 309 je Profil (neu: 48 zum Katalog), Integrationstests gegen Open WebUI 0.13.0 und 0.14.0 je 92 von 92, darunter echte Grants auf Modell, Prompt-Vorlage, Wissensdatenbank und Konnektor über zwei Replicas sowie Suche, Details, Hinzufügen und Pflege im Browser.

Noch nicht enthalten (Phase 2): Hinzufügen ohne Antrag (`open_for`, Spalte schon angelegt), „Meine Sammlung“ mit Entfernen, Hinweise auf neue Versionen, Import und Export, Nutzungszahlen.

## 2.0.0-spike – 2026-12-15 (Spike: Eintrag „Plugins“ in der Seitenleiste)

Erster Schritt zum Marktplatz aus dem Plan „Version 2: Integrierter Marktplatz“. Prüft das einzige echte technische Risiko: einen eigenen Eintrag in der Oberfläche von Open WebUI, ohne Open WebUI zu ändern. Standardmäßig aus.

- **Seitenleiste:** Valves `sidebar_enabled` (Standard aus) und `sidebar_label` (Standard „Plugins“). Die Function hängt einen markierten Block an `static/loader.js` an, das Skript zeigt den Eintrag nach „Workspace“, eingeklappt, ausgeklappt und in der Schublade auf dem Handy.
- **Overlay:** Klick öffnet das Portal mit dem neuen Reiter „Plugins“ (noch Platzhalter) über dem Chat. Mit `XFRAME_OPTIONS=DENY` öffnet sich eine eigene Seite.
- **Mehrere Replicas:** Schreiben beim Start, bei Änderungen und jede Minute im Wartungs-Task, Entfernen beim Deaktivieren. Health meldet `sidebar` je Replica und die Warnung `sidebar_not_installed`.
- **Portal-Header:** `frame-ancestors 'self'` und `X-Frame-Options: SAMEORIGIN` statt `'none'`/`DENY`, damit das Overlay funktioniert. Fremde Seiten können das Portal weiter nicht einrahmen.
- **Build:** `ui/loader.js` wird zur Konstante `_LOADER_JS`, mit Prüfung des Platzhalters und `node --check`.
- **Tests:** Smoke-Tests 261 je Profil (neu: 14 zur Seitenleiste), Build-Tests 17, Integrationstests mit Browser gegen Open WebUI 0.13.0 und 0.14.0 je 71 von 71. Zusätzlich von Hand geprüft: Neustart einer Replica, `XFRAME_OPTIONS=DENY`, Deaktivieren und Aktivieren über zwei Replicas.

## 1.0.0 – 2026-12-13 (Stabilisierung)

Umsetzung des pragmatischen Backlogs aus der Aufwand-Nutzen-Bewertung des Security-Reviews: wenige Befunde mit hohem realem Risiko beheben, keine neue Plattform bauen. Keine neuen Tabellen, Spalten oder Valves.

- **Tools nur noch einreichen (S01/S02):** Annehmen legt nichts an und lädt keinen Code, das AI-Team setzt das Tool selbst um (z. B. als MCP-Server). Keine Bestätigung mehr nötig, die Tool-ID ist ein Vorschlag. Bereits installierte Tools bleiben.
- **Konnektor-Schreibzugriffe abgesichert:** Freigabe und Entzug lesen, ändern und schreiben `tool_server.connections` in einer Transaktion mit Zeilensperre (PostgreSQL `SELECT … FOR UPDATE`). Vorher gingen bei vier gleichzeitigen Freigaben auf zwei Replicas in fünf Runden 10 bzw. 11 von 20 Grants verloren, jetzt keiner.
- **Zuverlässiger Entzug (S16/S33):** neuer Status `revoking`, die Wartung setzt abgebrochene Entzüge fort, Health-Warnung `revocation_stuck`. Grants, die ein anderer aktiver Antrag trägt, bleiben erhalten.
- **Modellkopien (S28, S29):** Erreicht eine Kopie mehrere Fachbereiche, entscheidet die zentrale Freigabe. Eine vorhandene Kopie muss dem Veröffentlichungskonto gehören, vorab angelegte Kopien werden nicht übernommen.
- **Vollständige Prüfung (S17, S30):** Diffs werden nicht mehr abgeschnitten, lange Felder kommen als Zeilen-Diff. Skill-Abgleich und Idempotenz vergleichen alle Dateien.
- **Prüfliste (S34):** Rolle vor der Datenbankabfrage, Listen lesen nur die nötigen Felder per SQL.
- **Sichere Standardwerte (S21):** Ungültige Valves schalten das Portal ab.
- **Unterbrochene Freigaben** erscheinen in der Prüfkarte als „unterbrochen“, ohne automatischen Neuversuch.
- **CI (S40):** `tools/check.sh` und `.github/workflows/ci.yml`.
- Tests: Smoke-Tests 247 je Profil, Integrationstests je 64 gegen Open WebUI 0.13.0 und 0.14.0.

## 0.9.0 – 2026-12-12 (Quellcode in Modulen)

Reiner Umbau, kein geändertes Verhalten. Eingespielt wird weiterhin eine Datei.

- **Quellen in Modulen:** `src/wss/` mit 36 Modulen (Persistenz, Rollen, Prüfung, Antragsarten unter `kinds/`, Betrieb unter `ops/`, HTTP unter `web/`) und die Portalseite getrennt in `ui/index.html`, `ui/style.css`, `ui/app.js`. Jedes Modul importiert ausdrücklich, was es nutzt.
- **Build:** `tools/build.py` erzeugt `functions/workspace_self_service.py` reproduzierbar und prüft dabei: fehlende oder unbenutzte Importe, doppelte Namen, `global` über Modulgrenzen, Version, genau ein `<style>`/`<script>` für die CSP-Nonce, Zeichenfolgen, die Open WebUI beim Laden ersetzt (`upgrade_source`). `--check` für CI, `--where` und `--page-line` ordnen Zeilen aus Tracebacks und der Browser-Konsole den Quellen zu.
- **Routen** in sechs Gruppen (`_routes_page`, `_routes_portal`, `_routes_requests`, `_routes_admin`, `_routes_recert`, `_routes_guard`) statt einer Funktion `_mount` mit 444 Zeilen. Pfade und Handler sind unverändert.
- **Nachweis:** `tools/compare_ast.py` gegen 0.8.0: bis auf `_mount`, `VERSION` und den Kopf sind alle 252 Funktionen, Klassen, Konstanten und Importe gleich, ein unbenutzter Import (`or_`) entfällt. Smoke-Tests (226 je Profil, neu: Bundle aktuell, Routen ohne Überschneidung), `tests/test_build.py` (16) und Integrationstests gegen Open WebUI 0.13.0 und 0.14.0 (je 58) bestanden.
- Neu: [docs/entwicklung.md](docs/entwicklung.md).

## 0.8.0 – 2026-12-12 (Phase 2 der Sicherheitsstrategie)

- **Versionierte Modellfreigaben (S03):** neuer Standard `share_mode = copy`. Der Antrag speichert einen Schnappschuss, die Prüfkarte zeigt den Diff zur veröffentlichten Fassung, die Freigabe schreibt eine Kopie `<ID>-freigabe` (Owner `publisher_user_id`). Jede neue Freigabe ist eine neue Version derselben Kopie mit Eintrag in der Modell-Historie von Open WebUI. Das Original bleibt privat. `share_mode = grant` behält das Verhalten bis 0.7.
- **Zuständigkeiten (S15):** Zielgruppe → Approver-Gruppe des Fachbereichs, Konnektor → Datenverantwortliche. Prüfliste, Freigaberecht und Inbox richten sich danach. Pflege im Reiter „Betrieb“, Tabelle `selfservice_responsibility`.
- **Rezertifizierung (K5):** Reiter „Rezertifizierung“ für Datenverantwortliche und Admins, Entzug einzelner Konnektor-Zugriffe, Erinnerung per Inbox (`recertify_days`).
- **Aufbewahrungsfristen (S13):** `retention_days` löscht Code, Skill-Dateien, Fundstellen und Begründung entschiedener Anträge; Hash, Zählungen und Entscheidung bleiben.
- **Migrationen:** `sql/postgresql/schema.sql` (erzeugt mit `sql/generate_schema.py`), Valve `auto_migrate`, Health `schema_missing`.
- **Wartung:** `POST /api/admin/maintenance` und Knopf im Reiter „Betrieb“.
- **Integrationstests** gegen echte Instanzen (`tests/integration/`): je 58 Prüfungen gegen Open WebUI 0.13.0 und 0.14.0 mit zwei Replicas, PostgreSQL 16 und Redis 7 bestanden. Testumgebungen für Podman und ohne Container.

## 0.7.0 – 2026-12-12 (Härtung, Phase 1 der Sicherheitsstrategie)

- **Guard fail-closed (S04):** hängt nicht mehr am Aktiv-Status der Function, Fehler beim Lesen von Valves oder Gruppen ergeben `503`, ungültige Valves schalten auf `block`. Neues Valve `portal_enabled`. Neues Abbau-Verfahren (erst `guard_native_create` aus).
- **Health-Endpunkt** `GET /api/health` ohne Anmeldung für Readiness und Monitoring, mit Code-Hash. Admin-Reiter „Betrieb“ mit `GET /api/admin/status` und `POST /api/admin/policy-check`.
- **Prüfung zum Freigabezeitpunkt (S07, S08):** Antragsart, `share_types`, Person, Gruppenmitgliedschaft, Zielgruppen, Konnektor-Status, Inhalt (SHA-256) und Skill-Regeln. Antrag bleibt bei Abweichung offen.
- **Zielgruppen (S15):** Approver dürfen nur streichen, erweitern nur Admins. Prüfkarte mit Auswahl.
- **Atomare Anträge (S06):** Limit und Eindeutigkeit in einer Transaktion mit Advisory Lock, partielle Unique-Indizes, Limit zählt auch `failed` und `approving`. Fehlgeschlagene Anträge lassen sich zurückziehen.
- **Grants einzeln (S10):** `AccessGrants.grant_access` statt `set_access_grants`.
- **Recovery (S09):** Abgleich von Anträgen, die länger als 10 Minuten auf `approving` stehen; idempotente Handler.
- **Drift-Erkennung (S03, K2):** Fingerabdruck geteilter Modelle und Skills, bei Änderung Entzug (`share_drift_action`). Extern entfernte Konnektor-Grants werden gemeldet, nicht wiederhergestellt. Neuer Status `revoked`.
- **Compliance-Check (S12):** Standardrechte und alle Gruppen gegen die Rechte-Policy, Meldung an Admins nur bei Änderung. Neues Valve `author_group_ids`.
- **Skills (S11):** Endungs-Allowlist, Binärdateien standardmäßig abgelehnt, Pfadregeln, Dateizahl begrenzt, alle Hinweise gezählt.
- **Analyse und Audit (S02, K3):** Hinweise mit hohem Risiko markiert, Freigabe von Tools und Skills nur mit Bestätigung, SHA-256 in Prüfung und Audit-Log, Audit `connector_write` mit alten Grants und Listen-Hash.
- **Last (S05):** Listen seitenweise ohne Inhalte, Detail-Endpunkt `GET /api/requests/{id}`, Analyse im Thread-Pool mit Zeitlimit, Rate-Limit je Person (Redis, sonst je Replica), Nutzer in einer Abfrage.
- **Web (S14):** CSP mit Nonce, `nosniff`, `frame-ancestors 'none'`, Allowlist für `route_prefix`.
- Konnektor-Katalog: Gruppennamen optional nur für Mitglieder (`catalog_group_names`).
- Neue Tabelle `selfservice_state`, Hintergrund-Task je Replica.

## 0.6.0 – 2026-12-11

- **Konnektor-Katalog** als neuer Reiter: alle Tool-Server aus `tool_server.connections` (MCP und OpenAPI) mit Anmeldeart, Zugriff, eigenem Status und den Modellen, in denen sie hinterlegt sind. Hinweis, wenn ein Modell einen Konnektor nutzt, auf den die Person keinen Zugriff hat. Keine Zugangsdaten, URLs nur für Admins.
- **Katalogangaben** für Admins in der neuen Tabelle `selfservice_connector_meta`: Anbindung (direkt, über LiteLLM, sonstige), Verantwortlich, Datenklasse, Hinweise, Anträge erlauben, im Katalog verbergen.
- **Konnektor-Zugriff** als neue Antragsart (`kind: connector`): für sich selbst oder eigene Gruppen. Die Freigabe ergänzt die Lese-Grants der Verbindung und wirkt sofort auf allen Replicas. Keine LiteLLM-Anbindung.
- Neue Valves `enable_connector` (an) und `connector_reviewers` (`admins` | `approvers`).
- Neue Endpunkte `GET /api/connectors`, `PUT /api/connectors/meta`. `/api/me` liefert `connector_reviewers`.

## 0.5.0 – 2026-12-11

- **Skill-Einreichung** als neue Antragsart: aus einem eigenen Skill (alle Dateien) oder als eingefügte `SKILL.md`. Prüfung ohne Ausführung (Dateien, Skripte, Binärdateien, Python per `ast`, Netzwerk-/Lösch-/Rechte-/Installationsbefehle, URLs, Zugangsdaten, möglicher Prompt-Injection-Text). Nur Admins geben frei. Veröffentlicht wird eine eigene Fassung über `create_new_skill`, Owner = freigebende Admin-Person, Antragsteller:in und Zielgruppen lesen. Das Original bleibt privat.
- Freigabe-Anträge nehmen Skills standardmäßig nicht mehr an (neuer Valve `share_types`, Standard `model`).
- Neue Valves `enable_skill`, `share_types`, `skill_max_kb`.
- `/api/me`: `is_tool_reviewer` heißt jetzt `is_admin_reviewer`, neu `share_types` und `skill_max_kb`. `/api/my-items` liefert `shareable`.
- Rechtekonzept: eigene Modelle und Skills nur für Autorengruppen, `*_import`-Rechte für alle anderen aus.

## 0.4.0 – 2026-12-11 (Entwurf Self-Service-Portal)

- Aus dem KB Self-Service wird ein Portal mit drei Antragsarten: Wissensdatenbank, Freigabe für eigene Modelle/Skills, Tool-Einreichung.
- **Freigabe-Anträge:** Owner beantragen Lesezugriff für Gruppen/Teams. Approver genehmigen, die Function ergänzt die Access Grants und lässt bestehende stehen. Voraussetzung: `sharing.models`/`sharing.skills` aus.
- **Tool-Einreichung:** Prüfung des Codes ohne Ausführung (Syntax, Klasse `Tools`, Methoden, auffällige Imports/Aufrufe, `requirements`). Nur Admins geben frei. Installation über den nativen Handler, Owner = freigebende Admin-Person, Antragsteller:in liest.
- Neue Oberfläche mit Reitern, Code-Ansicht mit Zeilennummern, Direktlink `#review` aus der Inbox.
- Neue Valves `enable_knowledge`, `enable_share`, `enable_tool`, `tool_max_kb`. Standard-`route_prefix` jetzt `/self-service`, `/kb-antrag` leitet weiter.
- Tabelle bekommt die Spalten `kind`, `target_type`, `target_id`, `payload`. Die Function ergänzt sie beim Start, Altanträge gelten als Wissensdatenbank-Anträge.
- Datei umbenannt in `functions/workspace_self_service.py`, Logger und Audit-Komponente heißen `workspace_self_service`.
- Vier-Augen-Prinzip und Limit offener Anträge gelten für alle Arten.

## 0.3.1 – 2026-12-11

- Guard lässt Admins immer zum nativen Endpunkt durch, auch wenn `admins_can_approve` aus ist.
- Dokumentation und Smoke-Tests (Profile 0.13 und 0.14) ins Repository aufgenommen.

## 0.3.0 – 2026-12-11

- Webhook entfernt: Die Function nutzt ausschließlich Open WebUI, Benachrichtigungen laufen über die Inbox.
- Valves `webhook_url` und `webhook_auth_header` entfallen.

## 0.2.0 – 2026-12-11

- Kompatibel mit Open WebUI 0.14.0.
- Teams als Zielgruppe (Access-Grant-Typ `team`), automatisch aktiv, wenn das Modul vorhanden ist.
- Tabellenspalte `group_ids` durch `audience` ersetzt (Gruppen und Teams).
- Upgrade-Selbsttest durchsucht auch gekapselte Router neuerer FastAPI-Versionen.

## 0.1.0 – 2026-12-11

- Erste Version: Antragsseite `/kb-antrag`, Freigabe durch Approver-Gruppe, Vier-Augen-Prinzip, Guard für `POST /api/v1/knowledge/create`, Inbox-Benachrichtigung, Audit-Log, atomare Statuswechsel.
