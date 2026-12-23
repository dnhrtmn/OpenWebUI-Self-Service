# Integrationstests

`tests/integration/run_integration.py` prüft die Function gegen echte Open-WebUI-Instanzen: zwei Replicas mit gemeinsamer PostgreSQL-Datenbank und Redis. Testziel ist ab 2.1.1 nur noch Open WebUI 0.14.3. Läuft eine der Replicas mit einer anderen Version, bricht der Lauf zu Beginn ab (`--expect-version` setzt bewusst eine andere). Die Smoke-Tests (`tests/smoke_test.py`) bleiben für schnelle Prüfungen ohne Instanz.

## Stand

| Open WebUI | Umgebung | Ergebnis |
|---|---|---|
| 0.14.3 (Testziel) | 2 Replicas, PostgreSQL 16, Redis 7 | 116 von 116 Prüfungen bestanden (Function 2.1.1 mit Browser-Test und Chat-Hinweis, 24.12.2026, mit Prüfung der Version beider Replicas). Anmeldung im Browser über das Formular, kein Token im localStorage, Aktivität aus dem Overlay gemeldet |
| 0.14.0 (nicht mehr unterstützt) | 2 Replicas, PostgreSQL 16, Redis 7 | 100 von 100 Prüfungen bestanden (Function 2.1.1 mit Browser-Test, 20.12.2026; ebenso 2.1.0 am 17.12.2026, Schnittstelle für den Chat auf beiden Replicas registriert); 64 von 64 mit 1.0.0 |
| 0.13.0 (nicht mehr unterstützt) | 2 Replicas, PostgreSQL 16, Redis 7 | 100 von 100 Prüfungen bestanden (Function 2.1.0 mit Browser-Test, 17.12.2026, Schnittstelle für den Chat auf beiden Replicas registriert); 64 von 64 mit 1.0.0 |

In den Server-Logs beider Läufe: keine Fehler der Function. Mit 2.1.1 gegen 0.14.3 meldet der Compliance-Check auf der frischen Instanz `features.tether` in den Standardrechten, weil Tether dort ab Werk an ist. Das ist gewollt.

In den Server-Logs der Läufe mit 2.1.0: keine Fehler der Function. Die einzigen Fehlermeldungen kamen vom Embedding der Wissensdatenbank-Beschreibung, weil die Testumgebung kein Embedding-Backend hat.

## Was geprüft wird

- **Aufbau über die echte API:** Admin, fünf Personen, vier Gruppen mit Rechten, Standardrechte nach Policy, Function einspielen und aktivieren, Valves setzen.
- **Beide Replicas:** Health als JSON mit Version und Code-Hash, Portal mit CSP-Nonce, `/api/me` auf B.
- **Guard:** nativer Dialog auf B wird zum Antrag, Freigabe auf A, Owner und Lesezugriff der Wissensdatenbank, Approver legen nativ an.
- **Gleichzeitigkeit:** 8 parallele Anträge über A und B gegen das Limit (Advisory Lock), gleiche Tool-ID von zwei Personen gleichzeitig (Unique-Index).
- **Echte Core-Handler:** Skill über `create_new_skill` mit Bestätigungspflicht. Tool ab 1.0: Annahme legt nichts an (bis 0.9 `create_new_tools`).
- **Ab 2.1.1:** Version beider Replicas ist 0.14.3. Anmeldung im Browser über das Formular, danach kein Token im localStorage. Ein Klick im Portal-Overlay meldet sich als Aktivität (`POST /api/v1/auths/sessions/activity`). Hinzufügen aus dem Katalog im Browser läuft per Cookie und gleicher Herkunft.
- **Ab 2.0 (Spike):** Block in `/static/loader.js` auf beiden Replicas, Health je Replica, `/api/me` mit `plugins`, Header für das Overlay. Mit `--browser /pfad/zu/chrome` (Playwright) zusätzlich im echten Browser: Eintrag „Plugins“ in der Seitenleiste, Klick öffnet das Overlay mit dem Portal, Esc schließt es, auf A und B. Lokal bekommt jede Replica ein eigenes `STATIC_DIR` wie in Containern.
- **Katalog (ab 2.0):** Anbietergruppe mit eigener Person, Admin legt Modell, Prompt-Vorlage und Wissensdatenbank über die echte API an. Kandidaten nur geprüfter Modelle, Einträge für alle vier Inhaltstypen über A und B, Sichtbarkeit je Gruppe, Stand „hinzugefügt“ bei vorhandenem Konnektor-Zugriff, Details ohne Systemprompt. Antrag auf B, Freigabe durch die Anbieterin auf A (zentrale Approver `403`), danach echte Grants: Modell lesbar, Prompt-Vorlage für die Gruppe lesbar und für andere nicht, Wissensdatenbank lesbar, Konnektor über die Art `connector` mit Grant in der Verbindung. Eintrag zwischenzeitlich Entwurf: Freigabe `409`. Regressionen aus dem Code-Review: Gruppe außerhalb der Sichtbarkeit `400` (S01), Antrag wandert mit dem Wechsel der Anbietergruppe über beide Replicas (S02), über die API geänderte Prompt-Vorlage markiert den Eintrag, Speichern nur mit erneuter Prüfung (S03), Konnektor-Antrag aus dem Katalog nach Löschen des Eintrags `409` (S04), `/api/sidebar` auf beiden Replicas. Läuft gegen eine Datenbank mit Katalog aus 2.0.0-phase1, ergänzt die Function die neuen Spalten. Mit `--browser`: Kacheln, Details mit Beschreibung, Hinzufügen über die Oberfläche, Reiter „Katalog pflegen“ mit Formular.
- **Ab 1.0:** vier Konnektor-Freigaben gleichzeitig auf beiden Replicas ohne verlorenen Grant, zwei Entzüge gleichzeitig, abgebrochener Entzug wird von der Wartung fortgesetzt, vorab angelegte Modellkopie wird abgewiesen (S29), Prüfliste aus PostgreSQL ohne Code.
- **Modelle:** eigenes Modell anlegen, teilen, Kopie mit Versionen 1 und 2, Diff mit echten `ModelMeta`/`ModelParams`, Historien-Eintrag in Open WebUI, Änderung am Original wirkt nicht.
- **Konnektoren:** echte Verbindung, Katalog ohne Schlüssel, Antrag, Freigabe, Prüfung mit `has_connection_access`.
- **Phase 2:** Zuständigkeit Zielgruppe → Fachbereich über beide Replicas, Untergruppe der Approver-Gruppe entscheidet mit und bekommt die Nachricht in der echten Inbox, Datenverantwortliche sehen „Zu prüfen“ (ab 2.1.1), Rezertifizierung entfernt den Grant aus der echten Verbindung, Wartung über die API.
- **Mit `--db-url`:** unterbrochene Freigabe (Status direkt in der Datenbank gesetzt) wird abgeglichen, Retention löscht den Code eines alten Antrags.
- **Betrieb:** Compliance-Check findet `workspace.tools` in einer Gruppe, Rate-Limit über Redis replica-übergreifend, deaktivierte Function: Guard blockiert weiter, Health-Warnung, API `404`.

Nicht abgedeckt: Laden in die Oberfläche von Open WebUI selbst (Toast beim nativen Dialog), echte MCP-Server, Keycloak-Gruppensynchronisation.

## Ausführen in der eigenen Umgebung (Podman)

Die Tests legen Personen, Gruppen, Modelle und Verbindungen an und ändern Standardrechte. **Nur gegen eine Testumgebung laufen lassen.**

```bash
OWUI_IMAGE=registry.intern/open-webui:v0.14.3 \
POSTGRES_IMAGE=registry.intern/postgres:16 REDIS_IMAGE=registry.intern/redis:7 \
tests/integration/podman_env.sh up

pip install httpx "psycopg[binary]"
python tests/integration/run_integration.py \
    --a http://127.0.0.1:18081 --b http://127.0.0.1:18082 \
    --db-url postgresql://owui:owui@127.0.0.1:15432/owui

tests/integration/podman_env.sh down
```

`podman_env.sh` startet einen Pod mit PostgreSQL, Redis und zwei Replicas aus demselben Image. Der erste Lauf legt den Admin `admin@example.org` an, das Passwort lässt sich mit `--admin-password` setzen. Mehrere Läufe hintereinander sind möglich, jeder Lauf benutzt eigene Namen.

## Ausführen ohne Container

`tests/integration/local_env.sh up` installiert Open WebUI per pip (Python 3.12), startet ein lokales PostgreSQL, Redis und zwei Replicas. So sind die Läufe oben entstanden. Standard ist 0.14.3, `OWUI_VERSION` wählt bewusst eine andere.

## Vor jedem Upgrade

1. Neues Image in der Testumgebung starten (`podman_env.sh up` mit dem neuen `OWUI_IMAGE`).
2. Integrationstest laufen lassen. Ein Fehlschlag zeigt, welche interne Schnittstelle sich geändert hat.
3. `podman_env.sh logs a` und `logs b` auf Tracebacks prüfen.
4. Erst dann die [Upgrade-Checkliste](kompatibilitaet.md#upgrade-checkliste) abschließen.

## Konnektor-Hinweis im Chat (2.0.0-phase1.2)

Von Hand gegen Open WebUI 0.14.0 geprüft (eine Instanz, SQLite, Modell über einen nachgebauten OpenAI-Endpunkt, Browser per Playwright), 16.12.2026:

- Filter global: Frage nach einem Konnektor ohne Zugriff → Hinweis in der Systemnachricht hinter dem Systemprompt des Modells, Toast im Browser. Frage ohne Bezug und Frage nach einem Konnektor mit Zugriff über eine Gruppe → unverändert. Modell mit hinterlegtem Konnektor → Hinweis mit Grund „Modell“.
- Action global: Button unter der Antwort öffnet das Formular (`request:elicitation`) mit dem erkannten Konnektor, „Für mich“ und der eigenen Gruppe; Absenden legt einen Antrag `kind=connector`, `source=chat` an, Toast „Antrag eingereicht“, keine Fehler in der Browser-Konsole.
- Health meldet `chat.registered = true`.
- Karte (Filter 1.1.0): hängt nur an der Antwort mit Treffer, nicht an anderen; bleibt nach dem Neuladen. Mit `chat_links` öffnet „Zugriff beantragen“ das Overlay `?embed=1#connectors/mcp:monitoring` mit gefiltertem Konnektor und aufgeklapptem Antrag, kein neuer Tab. Ohne `chat_links` erscheint in der Karte der Strg-Klick-Hinweis. Gegengeprüft: Ein normaler Link aus dem abgeschotteten iframe öffnet einen Tab mit Herkunft `null`, in dem `localStorage` gesperrt ist (Grund für das Skript).

Gegen 0.14.3 prüft `run_integration.py --browser` den Filter in einem echten Chat (nachgebauter Modell-Endpunkt, vier ähnliche Konnektoren am Modell): keine Karte bei „Hallo“, sonst nur der genannte Konnektor. Action und Plugin Discovery sind dort noch nicht aufgenommen.
