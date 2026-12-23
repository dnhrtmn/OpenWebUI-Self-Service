# OpenWebUI-Self-Service

Self-Service-Portal für Open WebUI mit **Freigabeschritt**. Nutzer:innen stellen Anträge, Prüfende entscheiden, und erst danach wird etwas angelegt oder geteilt. Sechs Antragsarten, ein Konnektor-Katalog und ab 2.0 ein Katalog geprüfter Inhalte („Plugins“):

| Antragsart | Was passiert nach der Freigabe | Wer prüft |
|---|---|---|
| **Wissensdatenbank** | Wissensdatenbank wird angelegt, Antragsteller:in wird Owner, Zielgruppen bekommen Lesezugriff | Approver-Gruppe |
| **Freigabe für ein Modell** | Ein eigenes, bisher privates Modell wird mit Gruppen/Teams geteilt (Lesezugriff) | Approver-Gruppe |
| **Tool-Einreichung** | Ab 1.0 nur Einreichung: Admins nehmen Code oder Entwurf an, das AI-Team setzt das Tool selbst um (z. B. als MCP-Server). Das Portal installiert nichts und lädt keinen Code. | nur Admins |
| **Skill-Einreichung** | Ein eigener Skill oder eine eingefügte `SKILL.md` wird nach Inhaltsprüfung als neuer Skill veröffentlicht. Owner wird die freigebende Admin-Person, Antragsteller:in und Zielgruppen bekommen Lesezugriff. | nur Admins |
| **Konnektor-Zugriff** | Die Person oder gewählte Gruppen bekommen Lesezugriff auf einen bestehenden MCP- oder OpenAPI-Tool-Server. Die Function ergänzt dazu die Zugriffsrechte der Verbindung. | Admins (umstellbar auf Approver) oder Datenverantwortliche des Konnektors |
| **Zugriff aus dem Katalog** (ab 2.0) | Die Person oder eigene Gruppen/Teams bekommen Lesezugriff auf ein geprüftes Modell, einen Skill, eine Prompt-Vorlage, eine Wissensdatenbank oder ein Tool aus dem Katalog. Kopiert oder installiert wird nichts. Konnektoren im Katalog laufen als Konnektor-Zugriff. | Anbietergruppe des Eintrags |

Umgesetzt als **eine Event-Function** (Open WebUI 0.14.3), nach dem Muster des Plugins [Prune von Classic298](https://github.com/Classic298/open-webui-plugins/tree/main/prune). Alles läuft innerhalb von Open WebUI, ohne externe Dienste, und ist damit air-gapped-tauglich.

> **Status:** Version 2.1.1 für Open WebUI 0.14.3 (Mindestversion und einziges Testziel; Anmeldung per Cookie, [docs/betrieb.md](docs/betrieb.md#update-auf-211-open-webui-0143)). Version 2.1.0: Katalog „Plugins“ mit Eintrag in der Seitenleiste (Phase 1 des Plans für Version 2), Konnektor-Hinweis im Chat ([docs/chat-hinweis.md](docs/chat-hinweis.md)) und Plugin Discovery im Chat ([docs/discovery.md](docs/discovery.md)). Update von 1.0.0: [docs/betrieb.md](docs/betrieb.md#update-auf-210), Sicherheit: [docs/sicherheit.md](docs/sicherheit.md). Quellcode in Modulen unter `src/wss/` ([docs/entwicklung.md](docs/entwicklung.md)). Integrationstests gegen laufende Instanzen mit zwei Replicas, PostgreSQL, Redis und Browser ([docs/integrationstests.md](docs/integrationstests.md)); der Chat-Hinweis ist dort enthalten, Action und Discovery noch nicht. Smoke-Test gegen nachgebaute Schnittstellen und CI bei jedem Push.

## Warum so und nicht nativ?

- **Wissensdatenbanken:** `workspace.knowledge` schaltet Oberfläche und Anlegen gleichzeitig frei. Eine eigene „Anlegen“-Berechtigung gibt es nicht. Deshalb fängt ein Guard den nativen Create-Endpunkt ab.
- **Modelle:** Ein privates Modell ist nur für die Person selbst sichtbar. Geregelt wird deshalb das **Teilen**, über das native Recht `sharing.models` (aus) und einen Freigabe-Antrag im Portal. Eigene Modelle bauen nur ausgewählte Personen (Autorengruppe).
- **Skills:** Skills werden in Chats automatisch angeboten und können das Modell anleiten, Skripte oder Befehle mit den Werkzeugen der Nutzer:innen auszuführen. Sie laufen deshalb wie Tools über eine **Einreichung mit Admin-Prüfung**. Veröffentlicht wird eine geprüfte Fassung mit Admin als Owner, spätere Änderungen am Original wirken nicht nach.
- **Tools:** Tools sind Python-Code, der im Open-WebUI-Prozess läuft, schon beim Anlegen und bei jeder Änderung. Nutzer:innen bekommen deshalb kein `workspace.tools`. Sie reichen Code ein, Admins prüfen, und das AI-Team setzt das Tool selbst um. Das Portal ist keine Plattform zur Ausführung von Code.
- **Konnektoren:** Wer welchen Tool-Server nutzen darf, steht nur in den Admin-Einstellungen. Ob ein Konnektor in einem Modell hinterlegt ist, sieht man nur im Modell-Editor. Fehlt der Zugriff, überspringt Open WebUI den Konnektor im Chat ohne Hinweis. Der Katalog macht das sichtbar, der Antrag ersetzt das manuelle Nachtragen von Gruppen.

Details: [docs/architektur.md](docs/architektur.md).

## Funktionsumfang

- **Portal** unter `/self-service` mit Reitern je Antragsart, „Meine Anträge“ und „Zu prüfen“. Der alte Pfad `/kb-antrag` leitet weiter. Schrift, Textgröße und Hell-/Dunkel-Schema folgen Open WebUI (ab 2.0).
- **Katalog „Plugins“ (ab 2.0):** Suche und Filter über geprüfte Modelle, Skills, Prompt-Vorlagen, Wissensdatenbanken, Tools und Konnektoren, Details mit Wirkung des Hinzufügens, Hinzufügen für sich oder eigene Gruppen als Antrag. Admins und die Anbietergruppe pflegen die Einträge („Katalog pflegen“), aufnehmen lassen sich nur geprüfte Objekte. Optional ein Eintrag „Plugins“ in der Seitenleiste von Open WebUI, der das Portal als Overlay öffnet ([docs/betrieb.md](docs/betrieb.md#katalog-plugins-ab-20)).
- **Wissensdatenbanken:** Antrag über das Portal oder den abgefangenen nativen Dialog (`capture`), Pflege-Gruppe für die native Oberfläche
- **Freigaben:** Auswahl eigener Modelle mit Anzeige der aktuellen Freigabe. Bestehende Freigaben bleiben erhalten, neue Lesezugriffe kommen hinzu. Welche Typen freigebbar sind, steuert `share_types` (Standard nur Modelle).
- **Skills:** Einreichung aus einem eigenen Skill (mit allen Dateien) oder als eingefügte `SKILL.md`. Prüfung ohne Ausführung: Dateien, Skripte, Binärdateien, Netzwerk- und Shell-Befehle, URLs, Zugangsdaten, möglicher Prompt-Injection-Text. Admins sehen jede Datei mit Zeilennummern.
- **Tools:** Prüfung beim Einreichen ohne Ausführung (Syntax, Klasse `Tools`, Methoden, auffällige Imports und Aufrufe, `requirements` im Frontmatter), Code-Ansicht mit Zeilennummern für Admins
- **Konnektoren:** Katalog aller Tool-Server aus `tool_server.connections` mit Anmeldeart, Zugriff, eigenem Status und den Modellen, in denen sie hinterlegt sind. Zugangsdaten und URLs sehen nur Admins (URL) bzw. niemand (Schlüssel, Header). Admins ergänzen Katalogangaben (Anbindung, Verantwortlich, Datenklasse, Hinweise), schalten Anträge pro Konnektor ab oder verbergen ihn. Zugriff beantragen für sich oder eigene Gruppen.
- **Härtung (ab 0.7):** Guard fail-closed mit Health-Endpunkt für Readiness, Prüfung zum Freigabezeitpunkt, Approver dürfen Zielgruppen nur einschränken, atomare Anträge, Grants einzeln, Recovery unterbrochener Freigaben, Drift-Erkennung für geteilte Modelle und Konnektor-Grants, Compliance-Check der Open-WebUI-Rechte, Skill-Dateiregeln, SHA-256 im Audit-Log, Rate-Limit, CSP. Admin-Reiter „Betrieb“. Details: [docs/sicherheit.md](docs/sicherheit.md).
- **Phase 2 (ab 0.8):** versionierte Modellfreigaben (geprüfte Kopie mit Diff, Original bleibt privat, Historie in Open WebUI), Zuständigkeiten je Zielgruppe und Konnektor, Rezertifizierung von Konnektor-Zugriffen, Aufbewahrungsfristen, SQL-Skript statt DDL zur Laufzeit, Integrationstests.
- **Plugin Discovery im Chat (ab 2.1.0):** Tool `workspace_tools/plugin_discovery.py` zeigt eigene Konnektoren, passende Katalogeinträge und eigene Anträge als Karte mit Weg ins Portal; der Filter schlägt Katalogeinträge vor, die beim Namen genannt werden. Details: [docs/discovery.md](docs/discovery.md).
- **Konnektor-Hinweis im Chat (ab 2.0.0-phase1.2):** Filter als eigene Function. Fragt jemand nach einem Konnektor ohne Zugriff, nennt das Modell ihn und an der Antwort hängt eine Karte, deren Link den Antrag im Self-Service öffnet. Optional ein Button „Konnektor freischalten“ (Action). Details: [docs/chat-hinweis.md](docs/chat-hinweis.md).
- **Für alle Arten:** Vier-Augen-Prinzip, Inbox-Benachrichtigungen, Audit-Log als JSON auf stdout, atomare Statuswechsel über mehrere Replicas, erneute Freigabe nach Fehlern

## Kompatibilität

| Open WebUI | Status | Hinweise |
|---|---|---|
| 0.14.3 | unterstützt und getestet (Mindestversion ab 2.1.1) | Zielgruppen Gruppen und Teams |
| 0.13.x bis 0.14.2 | nicht mehr unterstützt (bis 2.1.0: 0.13.x und 0.14.0) | ab 0.14.2 kein Token mehr im localStorage: mit 2.1.0 bleiben Portal und Seitenleiste leer |
| < 0.10 | nicht möglich | Event-Functions gibt es erst ab 0.10.0 |

Unterschiede im Detail: [docs/kompatibilitaet.md](docs/kompatibilitaet.md).

## Schnellstart

1. Gruppen **KB-Freigabe** (Approver) und **KB-Pflege** anlegen, Rechte wie in [docs/installation.md](docs/installation.md) setzen.
2. Standardrechte für Nutzer:innen: `sharing.*` für Wissensdatenbanken, Modelle und Skills **aus**, `workspace.tools`, `workspace.skills`, `workspace.models` und die `*_import`-Rechte **aus**. Eigene Skills und Modelle bauen nur Autorengruppen.
3. Wer schon 0.3 installiert hat: den Code der bestehenden Function durch `functions/workspace_self_service.py` ersetzen (ID bleibt gleich). Neu: als Function einfügen (*Admin-Panel → Functions*), speichern, aktivieren.
4. Valves setzen: `approver_group_ids` und `maintainer_group_id` mit den **IDs** der beiden Gruppen. Bestehende Installationen behalten ihren gespeicherten `route_prefix` (meist `/kb-antrag`), bis er geändert wird.
5. Alle Replicas einmal neu starten und das Portal aufrufen.

## Valves

| Valve | Standard | Bedeutung |
|---|---|---|
| `route_prefix` | `/self-service` | Pfad des Portals, nur `a-z`, `0-9`, `-`. `/kb-antrag` leitet dorthin um. |
| `portal_enabled` | an | Portal und API. Aus = nur noch der Guard wirkt. |
| `sidebar_enabled` | aus | Ab 2.0: Eintrag in der Seitenleiste von Open WebUI, öffnet das Portal als Overlay (schreibt einen Block in `static/loader.js`) |
| `sidebar_label` | `Plugins` | Beschriftung des Eintrags, höchstens 40 Zeichen |
| `chat_links` | aus | Ab 2.0.0-phase1.2: Links aus Karten im Chat öffnen das Portal als Overlay (schreibt denselben Block, auch ohne Eintrag in der Seitenleiste) |
| `enable_access` | an | Ab 2.0: Katalog (Reiter „Plugins“) und Zugriffsanträge auf Einträge |
| `catalog_provider_group_ids` | leer | Ab 2.0: Gruppen-IDs der Anbieter (anfangs das AI-Team). Pflegen die Einträge ihrer Gruppe und entscheiden Anträge darauf. |
| `enable_knowledge` | an | Anträge auf Wissensdatenbanken |
| `enable_share` | an | Freigabe-Anträge für eigene Objekte |
| `share_types` | `model` | Per Freigabe-Antrag teilbare Typen (`model`, `skill`). Skills standardmäßig nicht. |
| `enable_tool` | an | Tool-Einreichungen |
| `enable_skill` | an | Skill-Einreichungen |
| `approver_group_ids` | leer | Gruppen-IDs der Approver für Wissensdatenbanken und Freigaben (dürfen auch nativ anlegen) |
| `admins_can_approve` | an | Admins genehmigen Wissensdatenbanken und Freigaben (und Konnektor-Zugriffe bei `connector_reviewers=approvers`). Tools und Skills prüfen Admins immer. |
| `allow_self_approval` | aus | Aus = Vier-Augen-Prinzip für alle Antragsarten |
| `maintainer_group_id` | leer | Gruppe, in die Antragsteller:innen bei Freigabe einer Wissensdatenbank aufgenommen werden |
| `guard_native_create` | an | Nativen Create-Endpunkt für Wissensdatenbanken abfangen. Wirkt auch bei deaktivierter Function; zum Abbau zuerst hier ausschalten. |
| `guard_mode` | `capture` | `capture`: nativer Dialog wird zum Antrag. `block`: Hinweis aufs Portal. |
| `max_open_requests_per_user` | 3 | Offene Anträge pro Person, alle Arten zusammen, inklusive fehlgeschlagener |
| `tool_max_kb` | 256 | Maximale Größe eingereichten Tool-Codes |
| `skill_max_kb` | 1024 | Maximale Gesamtgröße eines eingereichten Skills |
| `enable_connector` | an | Konnektor-Katalog und Zugriffsanträge |
| `connector_reviewers` | `admins` | Wer Konnektor-Zugriffe entscheidet: `admins` oder `approvers` (Approver-Gruppen) |
| `catalog_group_names` | `all` | Konnektor-Katalog: Gruppennamen allen zeigen oder nur Mitgliedern (`members`) |
| `author_group_ids` | leer | Gruppen-IDs, die eigene Modelle und Skills bauen dürfen (Compliance-Check) |
| `share_drift_action` | `revoke` | Geteiltes Modell oder Skill nach der Freigabe geändert: Freigabe entziehen oder nur melden (`notify`) |
| `policy_check` | an | Rechte stündlich und bei Änderungen gegen die Policy prüfen |
| `policy_exempt_permissions` | leer | Ab 2.1.1: bewusst freigegebene Rechte, die der Compliance-Check nicht meldet (nur Tether, Canvas und Artifacts) |
| `skill_allowed_extensions` | `.md,.txt,.py,.json,.yaml,.yml,.csv` | Erlaubte Dateiendungen in Skills |
| `skill_allow_binary` | aus | Binärdateien in Skills zulassen |
| `skill_max_files` | 50 | Maximale Dateien je Skill |
| `rate_limit_per_minute` | 30 | Prüf- und Antragsaufrufe je Person und Minute, 0 = aus |
| `share_mode` | `copy` | Modelle teilen: geprüfte Kopie (`copy`) oder Original freigeben (`grant`) |
| `publisher_user_id` | leer | Owner der Modellkopien, z. B. ein Service-Konto. Leer = freigebende Person. |
| `retention_days` | 0 | Inhalte entschiedener Anträge nach N Tagen löschen, 0 = nie |
| `recertify_days` | 0 | Datenverantwortliche alle N Tage an Konnektor-Zugriffe erinnern, 0 = aus |
| `auto_migrate` | an | Tabellen beim Start selbst anlegen. Aus = `sql/postgresql/schema.sql` vorab einspielen. |
| `notify_inbox` | an | Benachrichtigungen über die Open-WebUI-Inbox |

## Repository

```
functions/workspace_self_service.py   Event-Function zum Einspielen (gebaut, eine Datei inkl. Portalseite)
functions/connector_hint_filter.py    Filter „Konnektor-Hinweis“ (ab 2.0.0-phase1.2, nicht gebaut)
functions/connector_request_action.py Action „Konnektor freischalten“ (ab 2.0.0-phase1.2, optional, nicht gebaut)
workspace_tools/plugin_discovery.py   Tool „Plugin Discovery“ (ab 2.1.0, nicht gebaut)
src/wss/                              Quellcode der Function in Modulen (ab 0.9)
ui/                                   Portalseite: index.html, style.css, app.js; Skript für static/loader.js: loader.js
tools/build.py                        baut die Function aus src/ und ui/, prüft Regeln, ordnet Traceback-Zeilen zu
tools/compare_ast.py                  Vergleich zweier Fassungen auf Syntaxbaum-Ebene (Reviews)
tools/check.sh                        alle Prüfungen für jeden Commit (lokal und in der CI)
.github/workflows/ci.yml              CI: Build, Build-Regeln, SQL-Schema, Smoke-Test Open WebUI 0.14.3
docs/entwicklung.md                   Aufbau der Quellen, Build, Regeln, Fehlersuche
docs/architektur.md                   Entscheidungen, Abläufe, Datenmodell, Sicherheit
docs/installation.md                  Rechtekonzept, Installation, Abnahmetest
docs/betrieb.md                       Replicas, Updates, Migration, Audit-Log, Fehlersuche, Rückbau
docs/api.md                           Endpunkte des Portals und des Guards
docs/kompatibilitaet.md               Verhalten von Open WebUI 0.14.3, genutzte Schnittstellen, Upgrade-Checkliste
docs/sicherheit.md                    Härtung: Review-Befunde, Guard, Health, Drift, Recovery, Compliance-Check
docs/integrationstests.md             Tests gegen echte Instanzen, Podman-Testumgebung
docs/chat-hinweis.md                  Konnektor-Hinweis im Chat: Filter, Action, Erkennung, Grenzen
docs/discovery.md                     Plugin Discovery im Chat: Tool, Karten, Suche, Grenzen
sql/postgresql/schema.sql             Tabellen und Indizes als SQL (für auto_migrate aus)
tests/integration/                    Integrationstest und Testumgebungen (Podman, lokal)
tests/smoke_test.py                   Smoke-Test gegen nachgebaute Schnittstellen (Open WebUI 0.14.3)
tests/test_build.py                   Test der Build-Regeln
```

Änderungen am Code gehören nach `src/wss/` bzw. `ui/`, danach `python tools/build.py`. Die Datei unter `functions/` nicht von Hand ändern, der Smoke-Test bricht sonst ab. Details: [docs/entwicklung.md](docs/entwicklung.md).

## Tests

```bash
tools/check.sh                                              # alles, was auch die CI prüft

python tools/build.py --check && python tests/test_build.py # Bundle aktuell, Build-Regeln (ohne Pakete)

pip install -r tests/requirements.txt                       # FastAPI und Pydantic wie Open WebUI 0.14.3
python tests/smoke_test.py
```

Die Stubs unter `tests/stubs/open_webui` bilden nur die Schnittstellen nach, die die Function nutzt. Gegen echte Instanzen prüft `tests/integration/run_integration.py`, siehe [docs/integrationstests.md](docs/integrationstests.md).
