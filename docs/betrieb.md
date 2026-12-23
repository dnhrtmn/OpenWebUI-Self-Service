# Betrieb

## Verhalten bei mehreren Replicas

| Vorgang | Wirkung über die Replicas |
|---|---|
| Start (`system.startup.completed`) | Feuert auf jeder Replica, jede hängt Portal, API und Guard ein, legt bei Bedarf die Tabelle an und ergänzt fehlende Spalten |
| Function aktivieren, Code oder Valves speichern | Event kommt nur auf der Replica an, die den Klick verarbeitet. Diese hängt sofort neu ein, die anderen spätestens beim nächsten Event, das sie verarbeiten. Für sofortige Wirkung: Rolling Restart. |
| Valves ändern | Jede Replica liest die Valves bei Bedarf aus der Datenbank (Cache 15 s), wirkt also überall innerhalb von 15 s. Ausnahme: `route_prefix` (Neustart). |
| Function deaktivieren | Jede Replica prüft den Aktiv-Status aus der Datenbank (Cache 15 s): API antwortet `404`, der Guard blockiert weiter (fail-closed, ab 0.7). Die Routen selbst verschwinden erst beim Neustart. |
| Gleichzeitige Freigabe | Atomarer Statuswechsel in der Datenbank, genau ein Aufruf gewinnt, die anderen erhalten `409` |
| Tool-Annahme | Ändert nur den Status in der Datenbank. Ab 1.0 wird kein Tool angelegt und kein Code geladen. |
| Konnektor-Freigabe | Schreibt `tool_server.connections` in der Datenbank. Open WebUI liest die Liste bei jeder Zugriffsprüfung neu, die Freigabe wirkt sofort auf allen Replicas. |
| Gleichzeitige Anträge | Limit und Eindeutigkeit prüft eine Transaktion mit `pg_advisory_xact_lock` je Person, partielle Unique-Indizes fangen den Rest ab (ab 0.7) |
| Hintergrund-Task | Läuft auf jeder Replica: jede Minute der Block in `static/loader.js`, alle 10 Minuten Abgleich hängender Freigaben und Entzüge, stündlich der Rest (siehe [Wartung](#wartung)). Meldungen gehen trotzdem nur einmal raus (Tabelle `selfservice_state`). |
| Rate-Limit | Mit Redis (`app.state.redis` von Open WebUI) über alle Replicas, sonst je Replica |

Redis ist für die Function nicht nötig, wird für das Rate-Limit aber genutzt, wenn Open WebUI es verwendet.

Health-Endpunkt, Readiness und Podman-Healthcheck: siehe [sicherheit.md](sicherheit.md#health-endpunkt-und-readiness).

## Updates der Function

1. Neue Version aus `functions/workspace_self_service.py` in der bestehenden Function einfügen und speichern. Die ID bleibt gleich.
2. Die Replica, auf der gespeichert wurde, entfernt die alten Routen und hängt die neuen ein (`function.updated`). Alte Routen erkennt die Function an einer Markierung, die seit 0.1 gleich ist.
3. **Rolling Restart** aller Replicas, damit überall dieselbe Version läuft.
4. Log prüfen: `self-service bereit unter …` auf jeder Replica.

### Migration von 0.3.x auf 0.4.0

- Beim ersten Start ergänzt die Function die Spalten `kind`, `target_type`, `target_id` und `payload` per `ALTER TABLE … ADD COLUMN`. Im Log steht je Spalte `self-service: Spalte … ergänzt`.
- Vorhandene Anträge haben `kind = NULL` und werden als Wissensdatenbank-Anträge behandelt. Eine Datenmigration ist nicht nötig.
- Starten mehrere Replicas gleichzeitig, kann eine `ALTER TABLE` scheitern, weil eine andere Replica schneller war. Die Function loggt das und läuft weiter.
- Logger und Audit-Komponente heißen jetzt `workspace_self_service` statt `kb_self_service`. Log-Auswertungen entsprechend anpassen.

### Update auf 0.6.0

- Beim ersten Start legt die Function die Tabelle `selfservice_connector_meta` an. Bestehende Anträge bleiben unverändert.
- Neue Valves `enable_connector` (an) und `connector_reviewers` (`admins`). Wer den Katalog erst später freigeben will, schaltet `enable_connector` vor dem Update aus.

### Update auf 0.7.0

- Beim ersten Start legt die Function die Tabelle `selfservice_state` und zwei partielle Unique-Indizes an. Gibt es schon doppelte offene Anträge (gleiche Tool- oder Skill-ID, gleiches Freigabe-Ziel), scheitert der Index: Log-Warnung `Index … nicht angelegt`, Health-Warnung `unique_indexes_missing`. Duplikate ablehnen oder zurückziehen, dann neu starten.
- Neue Valves mit sicheren Standardwerten, darunter `share_drift_action = revoke`. Bestehende Modellfreigaben bekommen ihren Fingerabdruck beim ersten Abgleich, spätestens nach einer Stunde.
- Tool- und Skill-Freigaben brauchen jetzt die Bestätigung „Inhalt und Hinweise geprüft“. Skills mit Binärdateien oder anderen Endungen als `skill_allowed_extensions` lassen sich nicht mehr einreichen und nicht mehr freigeben.
- `author_group_ids` setzen, sonst meldet der Compliance-Check jede Gruppe mit `workspace.models` oder `workspace.skills`.
- Healthcheck nach [sicherheit.md](sicherheit.md#health-endpunkt-und-readiness) einrichten.

### Update auf 0.8.0

- **Modelle teilen ändert sich:** `share_mode` ist jetzt `copy`. Neue Freigaben veröffentlichen eine Kopie `<ID>-freigabe`, das Original bleibt privat. Bestehende Freigaben des Originals bleiben, wie sie sind (mit Drift-Erkennung). Wer erst später umstellen will, setzt vor dem Update `share_mode = grant`.
- **Service-Konto:** Für `publisher_user_id` ein Konto anlegen (z. B. `self-service@…`, Rolle `user`), dessen ID eintragen. Leer = die freigebende Person wird Owner der Kopie.
- Beim ersten Start legt die Function die Tabelle `selfservice_responsibility` an. Mit `auto_migrate` aus vorher `sql/postgresql/schema.sql` einspielen.
- Zuständigkeiten, `retention_days` und `recertify_days` sind aus, bis sie gesetzt werden.

### Update auf 0.9.0

Reiner Umbau des Quellcodes, kein geändertes Verhalten, keine neuen Tabellen oder Valves. Eingespielt wird wie bisher `functions/workspace_self_service.py`. Die Datei ist jetzt gebaut (aus `src/wss/` und `ui/`, siehe [entwicklung.md](entwicklung.md)), deshalb ändert sich `code_sha256`.

### Update auf 1.0.0

Stabilisierung nach der Aufwand-Nutzen-Bewertung des Security-Reviews. Keine neuen Tabellen, Spalten oder Valves.

- **Tools werden nicht mehr installiert.** Annehmen übergibt die Einreichung an das AI-Team, das das Tool selbst umsetzt (z. B. als MCP-Server). Bereits installierte Tools bleiben unverändert. Im Portal heißt der Knopf „annehmen“, der Status „angenommen“.
- **Ungültige Valves schalten das Portal ab** (bisher lief es mit Standardwerten weiter). Health `error` mit `valves_invalid`, der Guard sperrt.
- **Konnektor-Zugriffe:** Freigabe und Entzug schreiben die Verbindungsliste jetzt in einer Transaktion mit Zeilensperre. Parallele Freigaben auf mehreren Replicas und gleichzeitiges Speichern in den Admin-Einstellungen überschreiben sich nicht mehr gegenseitig.
- **Entzug** läuft über den neuen Status `revoking`. Hängt ein Entzug (Replica abgestürzt), setzt die Wartung ihn nach 10 Minuten fort; Health warnt mit `revocation_stuck`, wenn das auch nach 20 Minuten nicht geklappt hat.
- **Modellkopien:** Erreicht eine Kopie mehrere Fachbereiche, geben neue Versionen nur noch die zentralen Approver frei. Eine vorhandene Kopie `<ID>-freigabe` muss `publisher_user_id` oder einer Person gehören, die eine Freigabe dieser Kopie entschieden hat, sonst `409`.
- Rolling Restart wie immer. Wer eine interne CI nutzt: `tools/check.sh` dort aufrufen.

### Update auf 2.0.0-phase1 (Vorabversion)

Katalog „Plugins“, Phase 1 des Plans für Version 2. Ohne weitere Einstellung ändert sich für Nutzer:innen nichts Sichtbares: Der Reiter „Plugins“ erscheint erst, wenn ein Eintrag veröffentlicht ist oder die Seitenleiste eingeschaltet wird.

- **Neue Tabelle** `selfservice_catalog` und neuer Unique-Index `uq_wss_open_access` auf `kb_selfservice_request`. Mit `auto_migrate` an legt die Function beides beim Start an. Mit `auto_migrate` aus zuerst `sql/postgresql/schema.sql` einspielen (idempotent), sonst meldet Health `schema_missing`.
- **Neue Valves:** `enable_access` (Standard an) und `catalog_provider_group_ids` (leer). Für den Pilot die ID der Gruppe des AI-Teams eintragen.
- **Header der Portalseite:** `font-src 'self'` für die Schrift von Open WebUI (ab 2.0.0-spike schon `frame-ancestors 'self'`).
- Offene Zugriffsanträge zählen wie alle Anträge gegen `max_open_requests_per_user`. Wer viele Einträge auf einmal hinzufügen lassen will, stößt bei Standard 3 schnell an die Grenze; für den Pilot ggf. erhöhen.
- Rolling Restart wie immer.

### Update auf 2.0.0-phase1.1 (Vorabversion)

Korrekturen aus dem Code-Review der Phase 1. Zwei neue Spalten im Katalog (`baseline`, `review_reason`): Mit `auto_migrate` an ergänzt die Function sie beim Start, sonst `sql/postgresql/schema.sql` erneut einspielen. Einträge aus 2.0.0-phase1 übernehmen ihren geprüften Stand beim nächsten Speichern oder in der stündlichen Wartung, sofern das Objekt noch vertrauenswürdig ist. Offene Gruppenanträge auf Einträge mit eingeschränkter Sichtbarkeit, deren Gruppe außerhalb liegt, lassen sich danach nur noch einschränken oder ablehnen.

### Update auf 2.0.0-phase1.2 (Vorabversion)

Konnektor-Hinweis im Chat ([chat-hinweis.md](chat-hinweis.md)). Keine neuen Tabellen oder Spalten, ein neues Valve der Event-Function (`chat_links`, Standard aus).

- Event-Function aktualisieren, **alle Replicas neu starten**. Health meldet danach `"chat": {"registered": true, "api": 1}`.
- Valve `chat_links` einschalten: schreibt das Skript in `static/loader.js` (wie die Seitenleiste, ohne deren Eintrag), damit „Zugriff beantragen“ in der Karte das Portal öffnet.
- Neue Function einspielen: `functions/connector_hint_filter.py` (Filter, global). Optional `functions/connector_request_action.py` (Action) für ausgewählte Modelle. Ohne Filter ändert sich im Chat nichts.
- Im Reiter „Konnektoren“ für wichtige Konnektoren Suchbegriffe pflegen, allgemeine Namen auf „im Chat erkennen: aus“.
- Rückbau: Filter (und Action) deaktivieren, `chat_links` aus. Vorhandene Karten in alten Chats bleiben sichtbar, ihr Link zeigt dann den Strg-Klick-Hinweis.

### Update auf 2.1.0-preview (Vorabversion)

Plugin Discovery im Chat ([discovery.md](discovery.md)). Keine neuen Tabellen, Spalten oder Valves der Event-Function.

- Event-Function aktualisieren, alle Replicas neu starten. Health: `"chat": {"api": 2}`.
- Tool `workspace_tools/plugin_discovery.py` als `wss_plugin_discovery` einspielen, Lesezugriff für alle.
- Filter auf 1.2.0 aktualisieren (er braucht API 2; mit älterer Event-Function bleibt er still). Valve `discovery_tool_id = wss_plugin_discovery`.
- Modelle mit nativem Function Calling; `chat_links` an.
- Rückbau: Tool deaktivieren und `discovery_tool_id` leeren.

### Update auf 2.1.0

Version 2 wird Standard. Wer schon 2.1.0-preview betreibt, aktualisiert nur die Event-Function und startet alle Replicas neu.

Von 1.0.0 aus:

1. **Datenbank:** Mit `auto_migrate` an legt die Function Tabelle `selfservice_catalog` und Index `uq_wss_open_access` beim Start an. Mit `auto_migrate` aus vorher `sql/postgresql/schema.sql` aus 2.1.0 einspielen, sonst meldet Health `schema_missing`.
2. **Event-Function** aktualisieren und **alle Replicas neu starten** (rollend reicht): Die Schnittstelle für den Chat legt jede Replica beim Start an. Health meldet danach `"version": "2.1.0"` und `"chat": {"registered": true, "api": 2}`.
3. **Neue Valves**, alle optional: `catalog_provider_group_ids` (Anbietergruppe, z. B. das AI-Team), `enable_access` (Standard an), `sidebar_enabled` und `sidebar_label` (Standard aus), `chat_links` (Standard aus, einschalten, sobald Karten im Chat genutzt werden). Details: [Katalog](#katalog-plugins-ab-20), [Seitenleiste](#seitenleiste-plugins-ab-20).
4. **Chat** (optional): Filter `functions/connector_hint_filter.py` und Tool `workspace_tools/plugin_discovery.py` einspielen, siehe [chat-hinweis.md](chat-hinweis.md) und [discovery.md](discovery.md#einrichtung).
5. Offene Zugriffsanträge zählen gegen `max_open_requests_per_user` (Standard 3). Für den Pilot ggf. erhöhen.
6. Die Header der Portalseite ändern sich von selbst (`frame-ancestors 'self'`, `X-Frame-Options: SAMEORIGIN`, `font-src 'self'`). Setzt ein Proxy davor eigene Header, siehe [Seitenleiste](#seitenleiste-plugins-ab-20) unter „Einbetten verboten“.

### Update auf 2.1.1 (Open WebUI 0.14.3)

2.1.1 setzt Open WebUI 0.14.3 voraus, ältere Versionen werden nicht mehr unterstützt. Ab 0.14.2 legt Open WebUI im Browser kein Token mehr im localStorage ab. Mit 2.1.0 leitet das Portal dann sofort auf `/` um, und der Eintrag in der Seitenleiste erscheint nicht. Open WebUI und Function werden deshalb im selben Wartungsfenster aktualisiert. Keine neuen Tabellen oder Spalten.

1. **Open WebUI** auf 0.14.3 aktualisieren, dann die **Event-Function** und die übrigen Functions (Filter, Action, Tool) ersetzen und alle Replicas neu starten. Health meldet `"version": "2.1.1"`.
2. **Anmeldung:** Portal und Seitenleiste melden sich per HttpOnly-Cookie von Open WebUI an. Schreibende Aufrufe ohne Bearer-Header müssen von derselben Herkunft kommen (Fetch Metadata). Skripte mit Bearer-Header oder API-Key laufen unverändert.
3. **Proxy:** nginx reicht `Host` unverändert durch (`proxy_set_header Host $host;`), sonst lehnt die Herkunftsprüfung Browser ohne Fetch Metadata ab. Moderne Browser senden `Sec-Fetch-Site` und sind davon nicht betroffen.
4. **Abmeldung bei Inaktivität:** Mit `BROWSER_SESSION_IDLE_TIMEOUT` meldet das Portal Eingaben als Aktivität, Arbeit im Overlay meldet also niemanden ab.
5. **Compliance-Check:** Er kennt jetzt die Rechte aus Open WebUI 0.14.1 (`features.tether`, `sharing.canvas`, `sharing.public_canvas`, `sharing.artifacts`, `sharing.public_artifacts`). Gemeldet werden sie nur, wenn die Funktion global an ist (`ENABLE_TETHER`, `ENABLE_CANVAS`, `ENABLE_ARTIFACTS`). Bewusst freigegebene Rechte trägt man im neuen Valve `policy_exempt_permissions` ein.
6. **Archivierte Konten:** Offene Anträge archivierter Personen werden beim Event `user.archived` zurückgezogen (Begründung „Konto archiviert“), die stündliche Wartung fängt verpasste Events ab. Archivierte zählen nicht mehr als Prüfende, damit der Rückfall auf die Admins greift.
7. **Benachrichtigungen:** Mitglieder von Untergruppen bekommen jetzt Nachrichten, wenn sie entscheiden dürfen. Ist für einen Antrag sonst niemand zuständig, geht die Nachricht an die Admins. Datenverantwortliche sehen den Reiter „Zu prüfen“.
8. **Chat:** Filter, Action und Tool verlangen API 3. Mit älterer Event-Function bleibt der Filter still, Action und Tool melden, dass der Self-Service nicht erreichbar ist. Health meldet `"chat": {"registered": true, "api": 3}`.

## Migrationen ohne DDL zur Laufzeit

Standardmäßig legt die Function ihre Tabellen und Indizes beim Start selbst an. Wer das nicht möchte:

1. `sql/postgresql/schema.sql` mit einem Datenbankkonto einspielen, das DDL darf. Das Skript ist idempotent, bei gesetztem `DATABASE_SCHEMA` vorher `SET search_path TO <schema>;`.
2. Valve `auto_migrate` ausschalten und alle Replicas neu starten.
3. Die Function prüft beim Start nur noch Tabellen, Spalten und Indizes. Fehlt etwas, meldet Health `schema_missing` (HTTP 503), die Function bleibt inaktiv.

Bei jedem Update der Function das Skript aus der neuen Version erneut einspielen, bevor die neue Version startet.

## Wartung

Jede Replica führt die Wartung selbst aus (jede Minute die Seitenleiste, alle 10 Minuten Abgleich, stündlich der Rest). Sofort ausführen: Reiter „Betrieb“ → „Wartung jetzt ausführen“ oder `POST /self-service/api/admin/maintenance`. Die Antwort zählt, was passiert ist:

```json
{"reconciled": 0, "revocations_resumed": 0, "drift": 0, "connector_missing": 0, "recert_reminders": 1, "policy_violations": 0,
 "purged": 12, "archived_closed": 0, "catalog_review": 0}
```

## Katalog „Plugins“ (ab 2.0)

Der Katalog zeigt geprüfte Objekte, die es in Open WebUI schon gibt: Modelle, Skills, Prompt-Vorlagen, Wissensdatenbanken, Tools und Konnektoren. Hinzufügen ist in Phase 1 immer ein Antrag; nach der Freigabe hat die Person (oder die gewählte Gruppe) Lesezugriff auf das Objekt. Kopiert oder installiert wird nichts.

- **Wer pflegt:** Admins alle Einträge, Mitglieder der Anbietergruppen (`catalog_provider_group_ids`) die Einträge ihrer Gruppe. Reiter „Katalog pflegen“: Art und Objekt wählen, Titel, Kurzbeschreibung, Beschreibung, Kategorie, Schlagworte, Anbietergruppe, Sichtbarkeit (alle oder bestimmte Gruppen), Version, Status.
- **Was aufgenommen werden kann:** Modelle, Skills und Tools im Besitz von Admins oder des Veröffentlichungskontos (`publisher_user_id`); eigene Modelle laufen vorher über „Modell freigeben“, Skills über „Skill einreichen“. Prompt-Vorlagen von Admins oder eigene. Wissensdatenbanken nehmen ihre Owner oder Admins auf. Konnektoren Admins oder die Datenverantwortlichen (Zuständigkeit je Konnektor), nur wenn Anträge für den Konnektor erlaubt und er nicht verborgen ist.
- **Wer entscheidet:** die aktuelle Anbietergruppe des Eintrags, dazu Admins. Gilt auch für Anträge, die vor einem Wechsel der Gruppe gestellt wurden; die neue Gruppe bekommt dann eine Nachricht. Einträge ohne Anbietergruppe (nur Admins können das so anlegen) oder mit einer Gruppe, die nicht mehr in `catalog_provider_group_ids` steht, entscheiden die zentralen Approver. Konnektoren entscheiden weiter die Zuständigen wie im Reiter „Konnektoren“.
- **Sichtbarkeit ist eine Grenze:** Nutzer:innen sehen veröffentlichte Einträge für alle oder für eine ihrer Gruppen. Für Gruppen beantragen lässt sich ein Eintrag nur für Gruppen aus seiner Sichtbarkeit, für Teams nur, wenn er für alle sichtbar ist. Entwürfe und abgekündigte Einträge sehen nur Anbieter und Admins. Wird ein Eintrag nach dem Antrag abgekündigt, zurückgezogen, eingeschränkt oder für die Person unsichtbar, lässt sich der Antrag nur noch ablehnen (bzw. die betroffene Zielgruppe abwählen).
- **Geprüfter Stand („neu prüfen“):** Beim Anlegen speichert der Eintrag Owner und Fingerabdruck des Objekts. Ändert sich ein Modell, Skill, Tool oder eine Prompt-Vorlage danach, wechselt ein Modell, Skill oder Tool zu einem anderen Owner als Admins oder dem Veröffentlichungskonto, wechselt der Owner einer Prompt-Vorlage oder Wissensdatenbank, wird ein Konnektor deaktiviert oder für Anträge gesperrt, dann markiert die Function den Eintrag (beim Ansehen, Hinzufügen, Freigeben oder stündlich), blendet ihn aus und benachrichtigt die Anbietergruppe (ohne Gruppe oder Mitglieder die Admins). Wieder sichtbar wird er, wenn jemand, der das Objekt aufnehmen darf, es prüft und mit dem Haken „Objekt erneut geprüft“ speichert. Erteilte Zugriffe bleiben in dieser Zeit bestehen.
- **Löschen** entfernt nur den Eintrag. Erteilte Zugriffe bleiben, sie stehen weiter in den Rechten des Objekts.
- **Ausschalten:** `enable_access` aus blendet Reiter und API aus (`403`), bestehende Zugriffe bleiben.
- **Prüfen, wer Zugriff hat:** wie bisher in den Zugriffsrechten des Objekts in Open WebUI; jeder Zugriff aus dem Katalog ist zusätzlich ein Antrag mit Status `approved` (Quelle `catalog`) im Audit-Log.

## Seitenleiste „Plugins“ (ab 2.0)

Mit dem Valve `sidebar_enabled` erscheint in der Seitenleiste von Open WebUI ein Eintrag (Beschriftung: `sidebar_label`, Standard „Plugins“). Er öffnet das Portal als Overlay über dem Chat, mit Esc, Klick daneben oder × geht es wieder zu. Standard ist aus; für den Pilot einschalten. Der Eintrag öffnet den Reiter „Plugins“ (Katalog).

- **Nachfragen:** Das Skript fragt `/self-service/api/sidebar` je Anmeldung und danach alle fünf Minuten. Nach einem vorübergehenden Fehler (Netz, Neustart, 5xx) bleibt der bisherige Stand stehen und es fragt nach 10 Sekunden erneut.
- **So funktioniert es:** Open WebUI lädt auf jeder Seite `/static/loader.js` und kopiert die Datei bei jedem Start neu ins Static-Verzeichnis. Die Function hängt dort einen markierten Block an (`/* openwebui-self-service:begin */` … `:end */`), der Rest der Datei bleibt unverändert. Geschrieben wird atomar über eine Nachbardatei.
- **Wer den Eintrag sieht:** alle Angemeldeten, für die `/self-service/api/sidebar` antwortet. Portal aus, Function inaktiv oder `sidebar_enabled` aus blenden den Eintrag aus, auch wenn der Block noch in der Datei steht.
- **Mehrere Replicas:** Jede Replica hat ihr eigenes Static-Verzeichnis. Die Function schreibt beim Start, bei Änderungen an der Function und jede Minute im Wartungs-Task. Ein Valve-Wechsel erreicht die anderen Replicas deshalb nach spätestens einer Minute. Gemessen auf zwei Replicas: Nach dem Deaktivieren war der Eintrag auf der auslösenden Replica sofort weg, auf der anderen nach unter 75 Sekunden.
- **Einbetten verboten:** Setzt der Betrieb `XFRAME_OPTIONS=DENY` oder eine CSP mit `frame-ancestors 'none'` für Open WebUI, öffnet der Eintrag das Portal als eigene Seite statt als Overlay.
- **Voraussetzung:** ein beschreibbares Static-Verzeichnis (`STATIC_DIR`, im Image standardmäßig `/app/backend/open_webui/static`). Ist es schreibgeschützt, läuft das Portal weiter, Health meldet die Warnung `sidebar_not_installed` und der Admin-Status unter `sidebar.error` den Grund.
- **Abschalten:** Valve aus oder Function deaktivieren entfernt den Block. Nach einem Neustart von Open WebUI ist `loader.js` ohnehin wieder im Auslieferungszustand.

## Upgrades von Open WebUI

Der Guard überdeckt eine Core-Route, und die Function nutzt interne Schnittstellen. Vor jedem Upgrade die [Upgrade-Checkliste](kompatibilitaet.md#upgrade-checkliste) abarbeiten. Nach dem Start der neuen Version im Log nach dieser Warnung suchen:

```
self-service: Core-Handler create_new_knowledge nicht gefunden – Guard womöglich wirkungslos, Upgrade prüfen!
```

Taucht sie auf, ist der Guard wirkungslos oder der Pfad hat sich geändert. Der Health-Endpunkt antwortet dann mit `503` und `guard: degraded`. Die Function anpassen, bevor die Replica wieder Traffic bekommt.

## Audit-Log

Jede Aktion schreibt eine Zeile über den Logger `workspace_self_service` (Level INFO) ins Container-Log:

```
AUDIT {"component": "workspace_self_service", "action": "approved", "kind": "tool", "request_id": "…",
       "name": "Wetter", "target_type": "tool", "target_id": "wetter_abfrage", "requester_id": "…",
       "actor_id": "…", "actor_email": "admin@example.org", "status": "approved", "knowledge_id": null,
       "audience": [{"type": "group", "id": "…"}], "ts": 1765440000}
```

| `action` | Auslöser |
|---|---|
| `submitted` | Antrag über das Portal, den abgefangenen nativen Dialog, den Katalog oder den Button im Chat |
| `approved` | Freigabe erfolgreich (Wissensdatenbank angelegt, Freigabe oder Zugriff gesetzt, Skill veröffentlicht; Tool ab 1.0 angenommen, nicht installiert) |
| `rejected` | Ablehnung |
| `withdrawn` | Antragsteller:in hat zurückgezogen, ab 2.1.1 auch bei archiviertem Konto (`reason`: `user_archived`) |
| `failed` | Ausführung der Freigabe fehlgeschlagen (mit `detail`) |
| `connector_meta` | Admin hat Katalogangaben gespeichert |
| `catalog_publish` | Katalogeintrag angelegt oder geändert (`change`, `before`, `reconfirmed`, `visibility`, `version`) |
| `catalog_delete` | Katalogeintrag gelöscht |
| `connector_write` | vor dem Schreiben einer Konnektor-Freigabe bzw. eines Entzugs: `grants_before`, `grants_added` bzw. `grants_removed`, `list_sha256_before`, `list_sha256_after` |
| `reconciled_approved`, `reconciled_failed` | Abgleich einer unterbrochenen Freigabe |
| `revoked_drift` | Freigabe nach Änderung des Objekts entzogen (`revoked` = entzogene Grants) |
| `drift_notified` | Änderung gemeldet (`share_drift_action = notify`) |
| `revoked_externally` | Konnektor-Grant nicht mehr in den Verbindungen (`missing`) |
| `revoked_recert` | Zugriff bei der Rezertifizierung entzogen (`comment`; ab 1.0 `resumed`, wenn die Wartung den Entzug fortgesetzt hat) |
| `responsibility` | Admin hat eine Zuständigkeit gesetzt oder entfernt |
| `purged` | Inhalte nach `retention_days` gelöscht (`count`) |

Ab 0.7 enthält jede Zeile `sha256` (Tool-Code bzw. Skill-Dateien, sonst `null`). Bei `approved` mit geänderter Zielgruppe steht die beantragte Fassung in `audience_requested`.

Auswerten z. B. mit:

```bash
podman logs open-webui 2>&1 | grep 'AUDIT {"component": "workspace_self_service"'
```

Damit die Zeilen erscheinen, muss das Logging von Open WebUI INFO-Meldungen ausgeben (`GLOBAL_LOG_LEVEL`). Eingereichter Tool-Code und Skill-Dateien stehen nicht im Log, sondern in der Tabelle (`payload`).

## Auswertungen in der Datenbank (PostgreSQL)

```sql
-- Anträge je Art und Status
SELECT coalesce(kind, 'knowledge') AS art, status, count(*)
FROM kb_selfservice_request GROUP BY 1, 2 ORDER BY 1, 2;

-- Entscheidungen mit Personen
SELECT coalesce(r.kind, 'knowledge')  AS art,
       r.name,
       r.target_id,
       u.email                        AS antragsteller,
       a.email                        AS entscheider,
       r.status,
       to_timestamp(r.created_at)     AS beantragt,
       to_timestamp(r.decided_at)     AS entschieden,
       r.decision_comment
FROM kb_selfservice_request r
JOIN "user" u      ON u.id = r.user_id
LEFT JOIN "user" a ON a.id = r.decided_by
ORDER BY r.created_at DESC;

-- Angenommener Tool-Code (was genau wurde eingereicht und übernommen?)
SELECT target_id, to_timestamp(decided_at), payload->>'content'
FROM kb_selfservice_request WHERE kind = 'tool' AND status = 'approved';

-- Veröffentlichte Skills: geprüfte SKILL.md und Quelle
SELECT target_id, to_timestamp(decided_at), payload->>'source_skill_id', payload->'files'->0->>'content'
FROM kb_selfservice_request WHERE kind = 'skill' AND status = 'approved';

-- Offene Anträge älter als 3 Tage
SELECT coalesce(kind, 'knowledge'), name, to_timestamp(created_at) FROM kb_selfservice_request
WHERE status = 'pending' AND created_at < extract(epoch FROM now() - interval '3 days');
```

Bei gesetztem `DATABASE_SCHEMA` den Tabellennamen entsprechend qualifizieren.

## Fehlersuche

Tracebacks aus der Function zeigen Zeilen der eingespielten Datei (`File "<string>", line 1563, in _do_share`). `python tools/build.py --where 1563` nennt Quelldatei und Zeile unter `src/wss/`, siehe [entwicklung.md](entwicklung.md#fehlersuche-vom-traceback-zur-quelle).

| Symptom | Ursache | Lösung |
|---|---|---|
| Portal zeigt die normale Open-WebUI-Oberfläche oder „Seite nicht gefunden“ | Routen auf dieser Replica noch nicht eingehängt | Log auf `bereit unter` prüfen, Replica neu starten |
| Portal leitet auf `/` um | nicht angemeldet, Rolle `pending` oder Function deaktiviert | Anmeldung, Rolle bzw. Aktiv-Status prüfen |
| Reiter „Zu prüfen“ fehlt | weder Approver, Fachbereich, Datenverantwortliche, Anbietergruppe noch Admin | `approver_group_ids` und `catalog_provider_group_ids` (IDs, keine Namen!), Zuständigkeiten im Reiter „Betrieb“ prüfen |
| Approver sieht keine Tool- oder Skill-Einreichungen | gewollt: Tools und Skills prüfen nur Admins | – |
| Admin sieht keine Wissensdatenbank- und Freigabe-Anträge | `admins_can_approve` aus | Valve einschalten oder Admin in die Approver-Gruppe aufnehmen |
| Keine Inbox-Nachrichten | `ENABLE_NOTIFICATIONS` aus, `notify_inbox` aus oder Empfänger nicht zuständig | Einstellungen prüfen. Tool-Einreichungen gehen an alle Admins. |
| Approver landet im nativen Dialog bei „Antrag eingereicht“ | Approver-Status nicht erkannt | `approver_group_ids` prüfen |
| Pflegende dürfen nativ anlegen | KB-Pflege hängt unter KB-Freigabe (Untergruppe zählt als Mitglied) | Gruppen nebeneinander anordnen |
| „Modell freigeben“ zeigt keine Einträge | Person besitzt keine Workspace-Modelle (oder ist nicht in der Modell-Autorengruppe) | – |
| Freigabe-Antrag für Skill endet mit `403` | gewollt: Skills laufen über „Skill einreichen“ (`share_types`) | Skill einreichen |
| „Skill einreichen“ bietet keinen eigenen Skill an | Person besitzt keine Skills | `SKILL.md` einfügen oder in die Skill-Autorengruppe aufnehmen |
| `409` bei Skill-Einreichung | Skill-ID oder Name vergeben bzw. schon eingereicht | andere ID bzw. anderen Namen wählen |
| Normale Nutzer:innen können Skills im Chat anlegen | `workspace.skills` oder `workspace.skills_import` über Standardrechte oder eine Gruppe aktiv | Rechte nur der Skill-Autorengruppe geben |
| Nutzer:innen können Modelle trotzdem selbst teilen | `sharing.models`/`sharing.skills` über Standardrechte oder eine Gruppe aktiv | Sharing-Rechte überall außer bei Admins ausschalten |
| `409` bei Tool-Einreichung | für diese Tool-ID läuft schon eine Einreichung | Entscheidung abwarten oder andere ID wählen |
| Skill-Freigabe endet mit „Anlage fehlgeschlagen: …“ | ID oder Name inzwischen vergeben, ungültige Datei | Antrag ablehnen und mit anderer ID/anderem Namen neu einreichen lassen |
| Freigabe endet mit `409` „existiert nicht mehr“ / „nicht mehr Owner“ | Modell/Skill gelöscht oder Owner gewechselt | Antrag ablehnen, ggf. neu stellen lassen |
| `429 Zu viele offene Anträge` | Limit erreicht (alle Arten zusammen, inklusive fehlgeschlagener) | Entscheidung abwarten oder `max_open_requests_per_user` erhöhen |
| Antrag steht auf „Fehler“ | Ausführung der Freigabe gescheitert | Log prüfen, danach erneut freigeben |
| Antragsteller:in kann die freigegebene Wissensdatenbank nicht öffnen | nicht in KB-Pflege oder Gruppe ohne `workspace.knowledge` | `maintainer_group_id` und Gruppenrechte prüfen |
| Konnektor-Freigabe ist nach kurzer Zeit wieder weg | Admin hat zeitgleich in den Einstellungen die Verbindungen gespeichert (ältere Ansicht überschreibt die Liste) | Antrag erneut stellen und freigeben. Der Audit-Log zeigt die erste Freigabe. |
| Konnektor steht auf „nutzbar“, im Chat passiert nichts | Eigene OAuth-Anmeldung beim Dienst fehlt, oder der Tool-Server ist nicht erreichbar | Im Chat beim Konnektor anmelden, Log auf `Access denied`/Verbindungsfehler prüfen |
| Konnektor fehlt im Katalog | deaktiviert, verborgen oder Valve `enable_connector` aus | Admin-Ansicht im Portal prüfen |
| Nicht-Admins erhalten `503` beim Anlegen einer Wissensdatenbank | Guard kann Valves oder Gruppen nicht lesen (Datenbank) | Log auf `Guard ohne Entscheidungsgrundlage` prüfen |
| Health meldet `valves_invalid` | gespeicherte Valves passen nicht zum Schema (z. B. Text statt Zahl) | Valves korrigieren; bis dahin ist das Portal aus und der Guard blockiert |
| Freigabe endet mit `400` „Bitte bestätigen …“ | Skill-Freigaben brauchen die Bestätigung | Haken in der Prüfkarte setzen |
| Health-Warnung `sidebar_not_installed` | Static-Verzeichnis fehlt oder ist schreibgeschützt | Grund im Admin-Status unter `sidebar.error`, siehe [Seitenleiste](#seitenleiste-plugins-ab-20) |
| Health-Warnung `revocation_stuck` | Entzug hängt auf `revoking`, auch die Wartung konnte ihn nicht abschließen (z. B. Datenbank nicht erreichbar) | Log `Entzug … nicht fortgesetzt` prüfen, Ursache beheben, `POST /api/admin/maintenance` |
| Prüfkarte zeigt „Freigabe unterbrochen“ | Replica während der Freigabe abgebrochen, der Abgleich fand kein Ergebnis | Ist-Zustand in Open WebUI prüfen, dann erneut freigeben oder ablehnen. Es gibt keinen automatischen Neuversuch. |
| Freigabe endet mit `409` „nicht mehr Mitglied in …“ | Antragsteller:in hat die Gruppe verlassen | Zielgruppe in der Prüfkarte abwählen oder ablehnen |
| Freigabe endet mit `403` „nur einschränken“ | Approver hat eine Zielgruppe ergänzt | nur Admins dürfen erweitern |
| Freigabe endet mit `409` „Inhalt wurde … verändert“ | Antragsdaten in der Datenbank wurden geändert | ablehnen, Vorfall prüfen |
| Modellfreigabe steht auf „entzogen“ | Owner hat das Modell nach der Freigabe geändert (`share_drift_action = revoke`) | neuen Freigabe-Antrag stellen |
| Konnektor-Zugriff steht auf „entzogen“ | Grant in den Verbindungen entfernt oder überschrieben | absichtlich: nichts tun; versehentlich: neu beantragen |
| Portalseite bleibt leer, Konsole meldet CSP-Verstoß | Open WebUI setzt per `CONTENT_SECURITY_POLICY` eine eigene CSP, die Inline-Skripte verbietet | CSP für das Portal lockern oder Variable entfernen |
| `429 Zu viele Aufrufe` | Rate-Limit `rate_limit_per_minute` erreicht | eine Minute warten oder Valve erhöhen |
| Freigabe endet mit `403` „anderer Fachbereich“ | Zielgruppe ist einem Fachbereich zugeordnet | Fachbereich gibt frei, oder Zielgruppe abwählen |
| Approver sieht einen Antrag nicht | Zielgruppen gehören einem Fachbereich | gewollt; Zuständigkeiten im Reiter „Betrieb“ prüfen |
| Modell-Antrag endet mit `409` „von einem anderen Modell belegt“ | ID `<ID>-freigabe` existiert und gehört nicht zum Original | fremdes Modell umbenennen oder löschen |
| Kopie zeigt den alten Stand | Änderungen am Original wirken erst mit einem neuen Antrag | neuen Freigabe-Antrag stellen |
| Health meldet `schema_missing` | `auto_migrate` aus und `sql/postgresql/schema.sql` nicht (vollständig) eingespielt | Skript einspielen, Replicas neu starten |
| Owner kann die Zielgruppe nicht ändern | gewollt: ohne Sharing-Recht nur vollständiges Entfernen möglich | neuen Antrag stellen oder Admin ändert die Freigabe |

## Rückbau

1. Filter, Action und Tool aus dem Chat entfernen. `guard_native_create`, `sidebar_enabled` und `chat_links` ausschalten und speichern, eine Minute warten, damit jede Replica den Block aus `static/loader.js` entfernt. Ab jetzt gilt das native Verhalten beim Anlegen von Wissensdatenbanken. Ohne diesen Schritt blockiert der Guard bis zum Neustart weiter (fail-closed).
2. Function deaktivieren. Die API antwortet ab sofort `404`.
3. Healthcheck auf `/self-service/api/health` aus Load Balancer und Quadlet entfernen.
4. Function löschen und alle Replicas neu starten, damit die Routen verschwinden.
5. Antragsdaten bei Bedarf sichern (inklusive Tool-Code für die Revision), dann optional `DROP TABLE kb_selfservice_request;`, `DROP TABLE selfservice_connector_meta;`, `DROP TABLE selfservice_state;`, `DROP TABLE selfservice_responsibility;` und `DROP TABLE selfservice_catalog;`. Veröffentlichte Modellkopien (`…-freigabe`) bleiben als normale Modelle bestehen.
6. Angelegte Wissensdatenbanken, gesetzte Freigaben, bis 0.9 installierte Tools, veröffentlichte Skills, Konnektor-Zugriffe und Zugriffe aus dem Katalog bleiben erhalten, ebenso die Mitgliedschaften in KB-Pflege.
