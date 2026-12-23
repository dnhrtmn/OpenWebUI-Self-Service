# Sicherheit und Härtung

Version 0.7.0 setzt Phase 1, Version 0.8.0 Phase 2 der Sicherheitsstrategie zur Security-Review vom 12.12.2026 um (geprüfter Stand dort: 0.5.0). Version 1.0.0 setzt die Stabilisierung aus der Aufwand-Nutzen-Bewertung vom 13.12.2026 um. Diese Seite beschreibt, was die Function selbst absichert und was im Betrieb dazugehört.

## Katalog „Plugins“ (2.0, Phase 1)

Der Katalog vergibt nur Lesezugriffe auf Objekte, die schon geprüft sind, und bleibt damit in den Grenzen von 1.0.

| Thema | Umsetzung | Nachweis |
|---|---|---|
| Kein Code | Der Katalog installiert, kopiert und lädt nichts. Tools im Katalog sind die vom AI-Team gebauten, Hinzufügen gibt nur Lesezugriff | Smoke-Test, Integrationstest |
| Nur geprüfte Objekte | Aufnahme nur für Modelle, Skills und Tools von Admins oder dem Veröffentlichungskonto, eigene Prompt-Vorlagen und Wissensdatenbanken, Konnektoren durch Admins oder Datenverantwortliche. Ein eigenes, ungeprüftes Modell wird abgewiesen (`403`) | Smoke-Test, Integrationstest |
| Wer pflegt | Admins alles, Anbietergruppe (`catalog_provider_group_ids`) nur Einträge der eigenen Gruppe; Anbieter können einen Eintrag nicht an eine fremde Gruppe abgeben | Smoke-Test |
| Wer entscheidet | Anbietergruppe des Eintrags und Admins, ohne Gruppe die zentrale Freigabe. Vier-Augen-Prinzip wie bei allen Anträgen | Smoke-Test, Integrationstest |
| Prüfung zum Freigabezeitpunkt | Eintrag noch veröffentlicht, Objekt vorhanden und unverändert zugeordnet, Eintrag für die antragstellende Person sichtbar, Zuständigkeit nach dem aktuellen Eintrag; Mitgliedschaft in den gewählten Zielgruppen wie bei allen Anträgen | Smoke-Test, Integrationstest |
| Keine Geheimnisse | Details zeigen weder Systemprompts noch Prompt-Texte noch Zugangsdaten oder URLs von Konnektoren | Smoke-Test, Integrationstest |
| Grants | einzeln und idempotent ergänzt, nie die Liste zurückgeschrieben; Recovery erkennt eine unterbrochene Freigabe an vorhandenen Grants | Smoke-Test |
| Nachvollziehbar | jedes Hinzufügen ist ein Antrag (Quelle `catalog`), Pflege im Audit-Log als `catalog_publish` (mit Vorher-Stand) und `catalog_delete` | Smoke-Test |
| Seitenleiste und Overlay | `loader.js`-Block nur mit Präfix und Beschriftung (JSON-escaped), Portal nur von derselben Herkunft einbettbar, bei `XFRAME_OPTIONS=DENY` eigene Seite. Die Seite lädt nur Schriften von Open WebUI (`font-src 'self'`) und führt kein `eval` aus | Smoke-Test, Browser-Test |

Offen für Phase 2: Hinzufügen ohne Antrag nur für `open_for`, Entfernen eigener Zugriffe, Überwachung der Zahl der Grants je Objekt, Hinweis auf Einträge ohne Pflege seit 180 Tagen.

### Code-Review der Phase 1 (15.12.2026), umgesetzt in 2.0.0-phase1.1

| Nr. | Befund | Umsetzung | Nachweis |
|---|---|---|---|
| S01 | Sichtbarkeit lässt sich über Gruppenanträge unterlaufen | Sichtbarkeit ist eine Grenze: Zielgruppen nur aus der Sichtbarkeit, Teams nur bei „alle“; geprüft beim Antrag und bei der Freigabe | Smoke- und Integrationstest |
| S02 | Zuständigkeit nach Wechsel der Anbietergruppe uneinheitlich | Sehen, Ablehnen, Freigeben nach der aktuellen Gruppe des Eintrags, Wert vom Antrag nur für das Audit, Nachricht an die neue Gruppe | Smoke- und Integrationstest |
| S03 | Geprüfter Stand nicht dauerhaft gebunden | Owner und Fingerabdruck je Eintrag; Abweichung markiert „neu prüfen“, blendet aus, benachrichtigt; erneute Prüfung nur durch Berechtigte | Smoke- und Integrationstest |
| S04 | Konnektor-Anträge umgehen den Katalog | `catalog_id` im Antrag, Katalogbedingungen bei der Freigabe | Smoke- und Integrationstest |
| S05 | Entfernte Anbietergruppe behält Rechte | Anbieterrechte nur für Gruppen in `catalog_provider_group_ids`, sonst zentrale Freigabe | Smoke-Test |
| S07 | Ein Fehler blendet die Seitenleiste dauerhaft aus | Erneute Abfrage nach 10 s bzw. 5 min, schlanker Endpunkt `/api/sidebar` | Smoke-Test, Browser-Test mit simuliertem 503 |

Für Phase 2 vorgesehen: S06 Rezertifizierung der Katalogzugriffe, S08 DOM-Einstieg, S09 File-Lock, S10 Link „in eigener Seite öffnen“ im Overlay, S11 Race Conditions der Suche, S12 Barrierefreiheit, SQL-Filterung des Katalogs. Die Review empfiehlt außerdem, vor einer breiten Delegation an Fachbereiche Entwickeln, Sicherheitsprüfung, Veröffentlichen und Datenzugriff zu trennen; bis dahin bleibt die Anbietergruppe ein kleiner, vertrauenswürdiger Kreis.

## Stabilisierung (1.0.0)

Leitlinie der Bewertung: wenige Befunde mit hohem realem Schadenspotenzial und geringem Aufwand beheben, komplexere Risiken über Konfiguration, vorhandene Plattformkomponenten und klare Zuständigkeiten abdecken. Die Function soll keine eigene Governance-Plattform werden.

| Nr. | Befund | Umsetzung in 1.0 | Nachweis |
|---|---|---|---|
| S01/S02 | Tool-Code läuft im Open-WebUI-Prozess | Tools werden nur noch eingereicht und angenommen, nie installiert oder geladen. Umsetzung durch das AI-Team, z. B. als MCP-Server | Smoke- und Integrationstest „nichts installiert“ |
| S21 | Unsichere Rückfallwerte | Ungültige Valves schalten das Portal ab, Guard sperrt, Health `error` | Smoke-Test |
| S28 | Fachbereichsübergreifende Modelländerung | Erreicht eine Modellkopie nach der Freigabe mehr als einen Fachbereich (bisherige und neue Zielgruppen), entscheidet die zentrale Freigabe | Smoke-Test |
| S29 | Owner der Modellkopie nicht geprüft | Vorhandene Kopie muss `publisher_user_id` oder einer Person gehören, die eine Freigabe dieser Kopie entschieden hat. Vorab angelegte Kopien werden nicht übernommen | Smoke- und Integrationstest |
| S34 | Prüfliste lädt große Payloads | Rolle vor der Abfrage, Listen lesen nur die nötigen Felder per SQL, Tool-/Skill-Einreichungen nur für Admins | Smoke- und Integrationstest (PostgreSQL) |
| S17 | Diff abgeschnitten | Vollständige Werte und Zeilen-Diff für lange Felder | Smoke-Test |
| S30 | Skill-Abgleich nur über SKILL.md | Recovery und Idempotenz vergleichen alle Dateien | Smoke-Test |
| S16/S33 | Entzug nicht zuverlässig | Status `revoking`, Fortsetzen durch die Wartung, Health-Warnung, Grants anderer aktiver Anträge bleiben | Smoke- und Integrationstest |
| – | Parallele Konnektor-Freigaben | Lesen, Ändern und Schreiben von `tool_server.connections` in einer Transaktion mit Zeilensperre | Integrationstest: vier Freigaben gleichzeitig auf zwei Replicas. Mit 0.9 gingen in fünf Runden 10 von 20 (0.14) bzw. 11 von 20 (0.13) Grants verloren, mit 1.0 keiner |
| S09/S20/S26/S35 | Recovery-Engine | Keine Lease/Heartbeat-Engine: unterbrochene Freigaben landen sichtbar als „unterbrochen“ bei den Prüfenden, kein automatischer Neuversuch | Smoke- und Integrationstest |
| S40 | Keine CI | `tools/check.sh` und `.github/workflows/ci.yml`: Build, Build-Regeln, SQL-Schema, Smoke-Test gegen Open WebUI 0.14.3 bei jedem Push. Integrationstests bei Releases und Open-WebUI-Upgrades | GitHub Actions |

Bewusst zurückgestellt: eigene Sandbox für Tools, mehrstufige Genehmigungen, eine allgemeine Recovery-Engine, ein Grant-Journal für Konnektoren, Skalierung über 5.000 Freigaben (Warnung reicht), weitere Build-Prüfungen bei Gelegenheit. Gegen bösartige Admins schützt die Function nicht: Ein Open-WebUI-Admin kann ohnehin alles ändern.

## Phase 2 (0.8.0)

| Nr. | Befund | Umsetzung in 0.8 | Valve / Ort |
|---|---|---|---|
| S03 | Geteilte Modelle bleiben änderbar | Versionierte Freigabe: Schnappschuss beim Antrag, Diff in der Prüfung, veröffentlichte Kopie mit eigenem Owner, Historie in Open WebUI, Original bleibt privat | `share_mode`, `publisher_user_id` |
| S13 | Keine Aufbewahrungsregeln | Inhalte entschiedener Anträge nach Frist löschen, Hash, Zählungen und Entscheidung bleiben | `retention_days` |
| S15 | Approver organisationsweit | Zuständigkeit je Zielgruppe (Fachbereich) und je Konnektor (Datenverantwortliche), Pflege im Reiter „Betrieb“ | Tabelle `selfservice_responsibility` |
| K5 | Zugriffe werden nie überprüft | Reiter „Rezertifizierung“: Liste und Entzug je Konnektor, Erinnerung per Inbox | `recertify_days` |
| – | Anwendung braucht DDL-Rechte | `sql/postgresql/schema.sql` vorab einspielen, `auto_migrate` aus; Health meldet ein unvollständiges Schema | `auto_migrate` |
| – | Nur Stubs getestet | Integrationstests gegen echte Instanzen 0.14.3 (zwei Replicas, PostgreSQL, Redis, Browser; bis 2.1.0 auch 0.13.0 und 0.14.0), siehe [integrationstests.md](integrationstests.md) | `tests/integration/` |

## Phase 1 (0.7.0)

### Befunde und Umsetzung

| Nr. | Befund | Umsetzung in 0.7 | Valve / Endpunkt |
|---|---|---|---|
| S01 | Tool-Code läuft im Open-WebUI-Prozess | unverändert, in Produktion `enable_tool` aus. Isolierte MCP-Server sind Phase 3. Ab 1.0 installiert die Function keine Tools mehr. | `enable_tool` |
| S02 | Statische Analyse ist keine Sicherheitsgrenze | Oberfläche nennt sie „Hinweise, keine Sicherheitsprüfung“, Hinweise mit hohem Risiko markiert, Freigabe nur mit Bestätigung, SHA-256 des Inhalts in Prüfung und Audit-Log | `confirm` beim Freigeben |
| S03 | Geteilte Modelle bleiben änderbar | Drift-Erkennung: Fingerabdruck bei Freigabe, Abgleich bei `model.updated`/`skill.updated` und stündlich, Freigabe wird entzogen | `share_drift_action` |
| S04 | Guard fällt offen aus | Guard hängt nicht am Aktiv-Status, Fehler ergeben `503`, ungültige Valves schalten auf `block`, Health-Endpunkt für Readiness | `portal_enabled`, `/api/health` |
| S05 | Denial of Service | Rate-Limit je Person (Redis oder je Replica), Listen seitenweise ohne Inhalte, Inhalte über Detail-Endpunkt, Analyse im Thread-Pool mit Zeitlimit | `rate_limit_per_minute` |
| S06 | Race Condition bei Antragserstellung | Limit und Eindeutigkeit in einer Transaktion mit `pg_advisory_xact_lock`, partielle Unique-Indizes, Limit zählt auch `failed` und `approving` | – |
| S07 | Keine erneute Prüfung bei Freigabe | Person, Gruppenmitgliedschaft, Zielgruppen, Owner, Zielobjekt werden bei der Freigabe erneut geprüft | – |
| S08 | Deaktivierte Antragsarten freigebbar | `enable_*`, `share_types` und Konnektor-Status werden bei der Freigabe geprüft | – |
| S09 | `approving` ohne Ausweg | Abgleich nach 10 Minuten, idempotente Handler | – |
| S10 | Grant-Liste wird überschrieben | `AccessGrants.grant_access` je Grant, Entzug nur der selbst gesetzten Grants | – |
| S11 | Skill-Dateien nicht voll prüfbar | Endungs-Allowlist, Binärdateien abgelehnt, Pfadregeln, Dateizahl begrenzt, alle Hinweise gezählt, Regeln auch bei Freigabe | `skill_allowed_extensions`, `skill_allow_binary`, `skill_max_files` |
| S12 | Abhängigkeit von nativen Rechten | eingebauter Compliance-Check der Standardrechte und aller Gruppen | `policy_check`, `author_group_ids` |
| S13 | Keine Aufbewahrungsregeln | Hash im Audit-Log umgesetzt, Löschfristen folgen in Phase 2 | – |
| S14 | HTTP-Härtung | CSP mit Nonce, `nosniff`, `frame-ancestors 'none'` (ab 2.0 `'self'` und `X-Frame-Options: SAMEORIGIN` für das Overlay aus der Seitenleiste, fremde Seiten können das Portal weiter nicht einrahmen), Allowlist für `route_prefix` | – |
| S15 | Approver zu weitreichend | Approver dürfen Zielgruppen nur streichen, erweitern nur Admins | – |
| K2 | Konnektor-Freigabe überschrieben | Abgleich bei `config.tool_servers.updated` und stündlich, Meldung, keine automatische Wiederherstellung | – |
| K3 | Verbindungsliste beschädigt | Audit-Zeile `connector_write` mit alten Grants und Hash der Liste vor und nach dem Schreiben | – |
| K4 | Katalog zeigt fremde Gruppen | Gruppennamen optional nur für Mitglieder | `catalog_group_names` |

## Guard fail-closed

Der Guard vor `POST /api/v1/knowledge/create` lässt nur Admins, Approver oder einen ausdrücklich ausgeschalteten Guard durch.

- **Function deaktiviert:** Portal und API antworten `404`, der Guard blockiert weiter, bis die Replica neu startet.
- **`portal_enabled` aus:** wie deaktiviert, die Function bleibt aber aktiv (Abgleich, Drift, Compliance laufen weiter).
- **Fehler beim Lesen von Valves oder Gruppen:** `503` für alle außer Admins.
- **Ungültige Valves:** Portal aus (ab 1.0), Guard im Modus `block`, Health meldet `valves_invalid`.

Abbau-Verfahren: `guard_native_create` ausschalten und speichern, 15 Sekunden warten, dann die Function deaktivieren oder löschen, dann alle Replicas neu starten. Nach dem Neustart gibt es keinen Guard mehr; ohne Function fällt Open WebUI auf das native Verhalten zurück. Das ist nur fail-closed, wenn der Health-Check die Replica dann aus dem Load Balancer nimmt.

## Health-Endpunkt und Readiness

`GET /self-service/api/health` braucht keine Anmeldung und enthält keine personenbezogenen Daten.

```json
{"status": "ok", "version": "2.1.1", "code_sha256": "…", "guard": "active", "function_active": true,
 "problems": [], "warnings": [], "policy_violations": 0, "policy_checked_at": 1765530000, "maintenance_at": 1765530000,
 "sidebar": {"enabled": true, "installed": true, "sha256": "…", "entry": true, "chat_links": true},
 "chat": {"registered": true, "api": 3}, "ts": 1765530123}
```

| Feld | Werte |
|---|---|
| `status` | `ok`, `warning` (HTTP 200), `error` (HTTP 503) |
| `guard` | `active`, `disabled` (per Valve aus), `degraded` (Core-Handler nicht gefunden) |
| `problems` | `valves_invalid`, `core_handler_missing`, `schema_missing`, `settings_unreadable` → HTTP 503 |
| `warnings` | `function_inactive`, `guard_disabled`, `portal_disabled`, `route_prefix_invalid`, `unique_indexes_missing`, `policy_violations`, `revocation_stuck` (ab 1.0), `sidebar_not_installed` (ab 2.0) |
| `code_sha256` | SHA-256 des eingespielten Function-Codes, zum Abgleich mit dem Repository |

Wichtig: Ist die Function auf einer Replica nicht geladen, beantwortet der SPA-Catch-all von Open WebUI den Pfad mit `200` und HTML. Ein Check muss deshalb den JSON-Inhalt prüfen, nicht nur den Statuscode.

Podman-Quadlet, ergänzt den eingebauten Healthcheck des Images (curl und jq sind im Image enthalten):

```ini
[Container]
HealthCmd=sh -c 'curl -fsS http://127.0.0.1:8080/health >/dev/null && curl -fsS http://127.0.0.1:8080/self-service/api/health | jq -e ".guard == \"active\"" >/dev/null'
HealthInterval=30s
HealthRetries=3
HealthOnFailure=none
```

Empfehlung: Readiness am Load Balancer und Alarm im Monitoring, `HealthOnFailure=none` statt `kill` oder `restart`. Sonst legt ein fehlerhaftes Update alle Replicas gleichzeitig lahm. Die strenge Variante `.guard == "active"` schlägt auch an, wenn der Guard absichtlich ausgeschaltet ist (Abbau-Verfahren).

## Drift-Erkennung für geteilte Modelle und Skills

Bei jeder Freigabe speichert die Function einen Fingerabdruck (SHA-256) des Objekts und die Grants, die sie selbst gesetzt hat.

- **Modell:** Basismodell, `params` (inklusive Systemprompt) und `meta` ohne `profile_image_url`, `description` und `tags`. Damit zählen Tools, Wissensdatenbanken, Filter, Aktionen und Fähigkeiten.
- **Skill:** Inhalt der `SKILL.md` und alle Dateien.

Abgleich bei `model.updated` und `skill.updated` sowie stündlich, weil Events ohne Wiederholung zugestellt werden. Bei Abweichung:

- `share_drift_action = revoke` (Standard): Status `revoked`, die selbst gesetzten Grants werden entzogen, Owner und Approver erhalten eine Inbox-Nachricht. Für die neue Fassung braucht es einen neuen Antrag.
- `share_drift_action = notify`: Freigabe bleibt, einmalige Meldung je geänderter Fassung.

Freigaben vor 0.7 haben keinen Fingerabdruck. Er wird beim ersten Abgleich nachgetragen; Änderungen vor dem Update fallen also nicht auf. Wird ein solcher Antrag entzogen, nimmt die Function die beantragten Lesezugriffe zurück, weil sie nicht weiß, welche sie damals selbst gesetzt hat.

## Recovery und Idempotenz

Steht ein Antrag länger als 10 Minuten auf `approving`, prüft der Abgleich, ob das Ergebnis existiert:

| Art | „Ergebnis vorhanden“ heißt |
|---|---|
| Wissensdatenbank | gespeicherte `knowledge_id` existiert, sonst Owner, Name und Anlagezeitpunkt passen |
| Freigabe, Kopie | die Kopie trägt die Nummer dieses Antrags |
| Freigabe, Original | alle beantragten Grants sind gesetzt |
| Tool | immer, die Annahme legt ab 1.0 nichts an |
| Skill | Skill mit der ID und identischen Dateien existiert (ab 1.0 alle Dateien, nicht nur `SKILL.md`) |
| Konnektor | alle Grants stehen in der Verbindung |
| Zugriff aus dem Katalog (ab 2.0) | alle Grants stehen am Objekt |

Vorhanden → `approved` und Nachricht an Antragsteller:in. Sonst → `failed` und Nachricht an die prüfende Person. Eine erneute Freigabe legt nichts doppelt an.

## Compliance-Check der Rechte

Die Function prüft die Standardrechte und jede Gruppe gegen diese Policy:

| Rechte | Erlaubt für |
|---|---|
| `workspace.tools`, `workspace.tools_import`, `sharing.models`, `sharing.public_models`, `sharing.knowledge`, `sharing.public_knowledge`, `sharing.tools`, `sharing.public_tools`, `sharing.skills`, `sharing.public_skills` | niemanden außer Admins |
| `workspace.models`, `workspace.models_import`, `workspace.skills`, `workspace.skills_import` | Gruppen aus `author_group_ids` |
| `workspace.knowledge` | Gruppe aus `maintainer_group_id` und Approver-Gruppen |
| `features.tether` (umgeht Konnektor-Katalog und Freigabe), `sharing.canvas`, `sharing.public_canvas`, `sharing.artifacts`, `sharing.public_artifacts` (ab 2.1.1) | niemanden außer Admins, solange die Funktion global an ist; Ausnahmen über `policy_exempt_permissions` |

Zeitpunkte: beim Start (spätestens nach 30 Sekunden), stündlich, bei `user.permissions_updated`, `group.updated` und `group.created` sowie per Knopf im Reiter „Betrieb“. Ändert sich die Liste der Abweichungen, erhalten alle Admins genau eine Inbox-Nachricht und das Log eine Warnung. Der Health-Endpunkt zeigt die Anzahl.

## Hintergrund-Task

Jede Replica startet nach `system.startup.completed` einen Task (erster Lauf nach 30 Sekunden): jede Minute der Block in `static/loader.js`, alle 10 Minuten Abgleich hängender Freigaben und Entzüge, stündlich Drift-Erkennung, Konnektor-Abgleich, Erinnerungen zur Rezertifizierung, Compliance-Check, Aufbewahrung, archivierte Konten und geprüfter Stand des Katalogs. Mehrere Replicas stören sich nicht: Statuswechsel sind atomar, Meldungen werden über die Tabelle `selfservice_state` nur einmal verschickt. Ein Code-Update beendet den alten Task.

## Was offen bleibt

- Phase-0-Konfiguration bleibt nötig: `enable_tool` und `enable_skill` in Produktion aus, Request-Body-Limit am Reverse Proxy.
- Tools als isolierte MCP-Server folgen in Phase 3.
- Skills im Freigabe-Antrag (`share_types` mit `skill`) laufen weiter über das Original mit Drift-Erkennung, nicht über eine Kopie. Empfohlen bleibt die Skill-Einreichung.
- Setzt Open WebUI über `CONTENT_SECURITY_POLICY` eine eigene CSP, ersetzt sie die der Portalseite. Sie muss dann Inline-Skripte und -Styles der Portalseite erlauben, sonst bleibt die Seite leer.
