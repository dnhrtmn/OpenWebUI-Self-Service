# Architektur und Entscheidungen

## Ausgangslage

Nutzer:innen sollen in Open WebUI selbst Wissensdatenbanken beantragen, eigene Modelle teilen, Tools und Skills einreichen sowie Zugriff auf Konnektoren beantragen können. Wirksam wird ein Antrag erst nach einer Prüfung. Rahmenbedingungen:

- nur Open WebUI, keine externen Dienste (kein n8n, keine Mail-Gateways)
- air-gapped Betrieb, keine Ressourcen aus dem Internet
- mehrere Open-WebUI-Replicas, PostgreSQL als Datenbank
- nachvollziehbare Entscheidungen (wer hat was wann beantragt und freigegeben)

## Antragsarten im Überblick

| | Wissensdatenbank | Freigabe Modell | Tool | Skill | Konnektor-Zugriff |
|---|---|---|---|---|---|
| Was wird genehmigt | das Anlegen | das Teilen mit Gruppen/Teams | die Übernahme durch das AI-Team (ab 1.0 keine Installation) | Inhalt und Veröffentlichung | Lesezugriff auf eine bestehende Verbindung |
| Natives Recht für Nutzer:innen | `workspace.knowledge` über Pflege-Gruppe, Anlegen per Guard gesperrt | `workspace.models` nur für Autorengruppe, `sharing.models` aus | `workspace.tools` aus | `workspace.skills` nur für Autorengruppe, `sharing.skills` aus | keins (Verbindungen pflegen nur Admins) |
| Prüfende | Approver-Gruppe | Approver-Gruppe | nur Admins | nur Admins | Admins (Valve `connector_reviewers`) oder Datenverantwortliche |
| Owner nach Freigabe | Antragsteller:in | Original unverändert, Kopie: `publisher_user_id` | – (es wird nichts angelegt) | freigebende Admin-Person (veröffentlichte Fassung) | – |
| Eingriff in Core-Routen | Guard auf `POST /api/v1/knowledge/create` | keiner | keiner | keiner | keiner, schreibt `tool_server.connections` |

Ab 2.0 kommt die Art `access` hinzu: Lesezugriff auf einen Eintrag im Katalog „Plugins“ (Modell, Skill, Prompt-Vorlage, Wissensdatenbank, Tool). Sie genehmigt weder Anlegen noch Teilen eines eigenen Objekts, sondern die Nutzung eines geprüften Objekts. Prüfende sind die Anbietergruppe des Eintrags und Admins, es gibt keinen Eingriff in Core-Routen. Konnektoren im Katalog laufen über die Art `connector`.

Functions sind bewusst keine Antragsart: Sie lassen sich nur von Admins anlegen und wirken für alle Nutzer:innen. Für Code ist ein Pull Request im Plugin-Repository der bessere Freigabeschritt.

## Wissensdatenbanken: Anlegen genehmigen

Open WebUI kennt für Wissensdatenbanken keine eigene „Anlegen“-Berechtigung. `workspace.knowledge` steuert zwei Dinge gleichzeitig:

| Wirkung | Fundstelle (0.14.3) |
|---|---|
| Backend: `POST /api/v1/knowledge/create` verlangt `workspace.knowledge` (oder Admin) | `routers/knowledge.py`, `create_new_knowledge` |
| Frontend: ohne `workspace.knowledge` leitet `/workspace/knowledge/...` auf `/` um, der Menüpunkt fehlt | `Workspace.svelte` |

Hochladen, Entfernen, Verschieben und Ordner in einer bestehenden Wissensdatenbank prüft das Backend nur über Owner- bzw. Schreibrecht. Die Lösung hat deshalb zwei Teile: einen eigenen Antragsweg **und** einen Guard vor dem nativen Endpunkt. Andere Wege, als Nicht-Admin eine Wissensdatenbank anzulegen, gibt es in 0.14.3 nicht, auch kein Chat-Built-in. `insert_new_knowledge` rufen außer `create_new_knowledge` nur `/external/knowledge/create` und `/external/source/create` auf, beide nur für Admins (`get_admin_user`).

### Bewertete Optionen

| Option | Bewertung |
|---|---|
| **Event-Function mit eigener Seite und Guard** (gewählt) | Volle Kontrolle über Formular und Freigabeansicht, echte Sperre vor der Anlage, mehrere Replicas, keine Abhängigkeiten. Nachteil: Der Guard überdeckt eine Core-Route und muss bei Upgrades geprüft werden. |
| Pipe als „virtuelles Modell“ mit `__event_call__` | Schnell gebaut, aber Dialoge mit nur einem Eingabefeld und keine Übersicht für Approver. Keine Sperre, der native Endpunkt bleibt offen. |
| Event-Function, die auf `knowledge.created` reagiert und nachträglich sperrt | Kein echter Freigabeschritt: Die Wissensdatenbank existiert sofort. Events werden ohne Retry zugestellt. Verworfen. |
| Externer Workflow (z. B. n8n mit Admin-API-Key) | Freigabe außerhalb von Open WebUI, Admin-Schlüssel in einem Fremdsystem. Verworfen. |

### Guard

Die Function hängt eine eigene Route `POST /api/v1/knowledge/create` **vor** den Core-Router. Starlette nimmt die erste passende Route:

| Wer | Ergebnis |
|---|---|
| Admin (immer), Mitglied einer Approver-Gruppe | Weiter an den Original-Handler, native Anlage wie gewohnt |
| `guard_native_create` aus | Weiter an den Original-Handler (Verhalten wie ohne Plugin) |
| alle anderen, Function deaktiviert oder `portal_enabled` aus | `403` „derzeit gesperrt“ (fail-closed, ab 0.7) |
| alle anderen, Modus `capture` | Antrag aus Name, Beschreibung und Gruppen/Teams des nativen Dialogs, Antwort `403` mit Hinweistext (das Frontend zeigt ihn als Toast) |
| alle anderen, Modus `block` | `403` mit Verweis auf das Portal |

Mitglieder einer **Untergruppe** einer Approver-Gruppe gelten ebenfalls als Approver (Open WebUI vererbt Mitgliedschaften nach oben). KB-Pflege darf deshalb nicht unter KB-Freigabe hängen.

## Modelle: Teilen genehmigen, nicht Anlegen

Auch hier schaltet `workspace.models` Oberfläche und Anlegen gleichzeitig frei (ebenso `workspace.skills` bei Skills). Ein Guard wie bei Wissensdatenbanken wäre aber aufwendig und brüchig:

- Neben `/create` legen auch `/models/import`, `/skills/import` und `/skills/id/{id}/clone` Objekte an.
- Die Chat-Built-ins legen Modelle, Skills und Tools direkt im Chat an. Sie rufen die Router-Funktionen `create_new_model`, `create_new_skill` und `create_new_tools` in Python auf (`tools/builtin.py`). Deren Rechteprüfung gilt, ein Guard vor der HTTP-Route greift aber nicht. Abfangen ließe sich das nur, indem man diese Funktionen zur Laufzeit ersetzt.

Gleichzeitig ist ein privates Modell weitgehend unkritisch: Es ist nur für die Person selbst sichtbar. Kritisch wird es erst beim Teilen. Dafür hat Open WebUI eigene Rechte (`sharing.models`, `sharing.public_models`). Sind sie aus, entfernt Open WebUI beim Anlegen und Importieren alle Freigaben (`filter_allowed_access_grants`), und beim Ändern lässt es nur das vollständige Entfernen zu (`validate_access_grants`).

**Entscheidung:** Eigene Modelle bauen nur Mitglieder einer Autorengruppe (`workspace.models` an). Privates Anlegen bleibt nativ, das Teilen läuft über einen Freigabe-Antrag im Portal. Ein Eingriff in Core-Routen ist nicht nötig.

### Versionierte Freigabe (ab 0.8, `share_mode = copy`)

Geprüft und veröffentlicht wird ein Stand, nicht das Modell selbst:

1. Beim Antrag speichert die Function einen Schnappschuss des Originals: Name, Basismodell, `params` (inklusive Systemprompt) und `meta` (Tools, Wissensdatenbanken, Filter, Fähigkeiten), dazu einen SHA-256.
2. Die Prüfkarte zeigt die Unterschiede zwischen veröffentlichter Fassung und Schnappschuss je Feld, bei der ersten Veröffentlichung alle Felder.
3. Die Freigabe schreibt genau diesen Schnappschuss in eine eigene Kopie mit der ID `<Original-ID>-freigabe`. Owner ist `publisher_user_id` (empfohlen: ein Service-Konto), sonst die freigebende Person. Die Zielgruppen bekommen Lesezugriff auf die Kopie.
4. Jede weitere Freigabe aktualisiert dieselbe Kopie (`Models.update_model_by_id`). Die ID bleibt, Chats und Favoriten funktionieren weiter. Open WebUI legt dabei einen Historien-Eintrag mit „Self-Service: Version n, Antrag …“ an; ein Rollback geht über die Modell-Historie von Open WebUI.

Das Original bleibt privat. Owner arbeiten daran weiter, ohne dass Änderungen wirken. Ändert jemand die Kopie außerhalb des Self-Service (z. B. ein Admin im Workspace), greift die Drift-Erkennung.

### Freigabe des Originals (`share_mode = grant`, bis 0.7 Standard)

Die Function setzt die Lesezugriffe direkt auf dem Original (`AccessGrants.grant_access`). Ändert der Owner danach etwas, entzieht die Drift-Erkennung die Freigabe (`share_drift_action = revoke`) oder meldet es (`notify`). Gilt weiter für Skills, wenn `share_types` sie enthält.

## Skills: Einreichung mit Admin-Prüfung

Ein Skill ist eine `SKILL.md` mit Anweisungen plus beliebigen Dateien, auch Skripten. Open WebUI führt davon selbst nichts aus. Zwei Eigenschaften machen Skills trotzdem heikler als Modelle:

- **Automatisches Angebot:** Sind die Skill-Built-ins aktiv, bekommt das Modell in jedem Chat alle Skills angeboten, auf die jemand Zugriff hat (verstecktes Tool-Ergebnis `<available_skills>`, `utils/middleware.py`). Das Modell lädt sie selbstständig, wenn die Beschreibung passt. Ein geteilter Skill wirkt also in allen Chats der Zielgruppe, ohne dass ihn jemand auswählt.
- **Ausführung über die Werkzeuge der Nutzer:innen:** Ein Skill kann das Modell anleiten, Skripte oder Befehle auszuführen, über den Code Interpreter (`CODE_INTERPRETER_ENGINE`, Standard Pyodide im Browser, optional Jupyter), eine Open-Terminal-Maschine oder Tools mit Schreibaktionen. Das geschieht mit den Rechten der Person, die gerade chattet.

Ein Freigabe-Antrag, der nur die Sichtbarkeit regelt, reicht dafür nicht: Ändert die Owner:in den Skill danach, landet die Änderung sofort bei allen.

**Entscheidung (Variante C):**

- Standardmäßig hat niemand `workspace.skills` oder `workspace.skills_import`. Eigene Skills bauen nur Mitglieder einer Autorengruppe, und auch die ohne Sharing-Recht. Private Skills werden nur in den eigenen Chats angeboten.
- Geteilt wird ausschließlich über die Antragsart „Skill einreichen“: aus einem eigenen Skill (Snapshot aller Dateien) oder als eingefügte `SKILL.md`.
- Die Function prüft den Inhalt ohne Ausführung: Frontmatter, Dateiliste, Skripte (nach Endung), Binärdateien, Python-Skripte per `ast` wie bei Tools, Textmuster für Netzwerk-, Lösch-, Rechte- und Installationsbefehle, URLs, Zugangsdaten im Klartext und möglichen Prompt-Injection-Text. Das ist ein Hinweis für die Prüfung, kein Sicherheitsurteil.
- Nur Admins prüfen und geben frei. Die Freigabe ruft den nativen Handler `create_new_skill` auf, wie es auch das Chat-Built-in tut. Veröffentlicht wird eine **eigene Fassung** unter neuer ID und neuem Namen (beide müssen in Open WebUI eindeutig sein). Owner ist die freigebende Admin-Person, Antragsteller:in und Zielgruppen bekommen Lesezugriff.
- Das Original bleibt privat und frei bearbeitbar. Änderungen daran wirken nicht auf die veröffentlichte Fassung. Eine Aktualisierung ist eine neue Einreichung.
- Der Freigabe-Antrag nimmt Skills standardmäßig nicht mehr an (`share_types = model`).

## Tools: Einreichung ohne Installation (ab 1.0)

Tools sind Python-Code, der im Open-WebUI-Prozess läuft:

- Beim Anlegen lädt `create_new_tools` das Modul (`load_tool_module_by_id`), um die Specs zu lesen. Der Code wird also schon dabei ausgeführt, nicht erst beim ersten Aufruf.
- Ändern (`/tools/id/{id}/update`) verlangt nur Owner- oder Schreibrecht, nicht `workspace.tools`. Würde die antragstellende Person nach der Freigabe Owner, könnte sie den Code später per API austauschen, an jeder Prüfung vorbei.
- Mit `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS=True` (Standard) installiert Open WebUI beim Laden die `requirements` aus dem Frontmatter per pip.

**Entscheidung:**

- Nutzer:innen haben kein `workspace.tools`. Damit scheitern auch die Chat-Built-ins für Tools (`manage_tool`).
- Im Portal reichen sie ID, Name, Beschreibung, Begründung und Code ein. Die Function prüft den Code **ohne ihn auszuführen** (`ast.parse`): Syntax, Klasse `Tools`, öffentliche Methoden, Imports, auffällige Aufrufe (z. B. `subprocess`, `eval`, `open`, Netzwerkmodule) und `requirements`. Das Ergebnis ist ein Hinweis für die Prüfung, kein Sicherheitsurteil.
- Nur Admins prüfen. Ab 1.0 **installiert das Portal nichts**: Annehmen übergibt die Einreichung an das AI-Team, das selbst über die Umsetzung entscheidet, zum Beispiel als MCP-Server. Die Function lädt den Code nie, eine Bestätigung beim Annehmen ist deshalb nicht nötig. Die Tool-ID ist ein Vorschlag und darf auch ein vorhandenes Tool meinen.
- Bis 0.9 rief die Freigabe den nativen Handler `create_new_tools` auf (Owner = freigebende Admin-Person). Das entfällt, damit die Function keine Plattform zur Ausführung beliebigen Codes wird (Review vom 13.12.2026, S01/S02).

## Konnektoren: Katalog und Zugriffsanträge

**Problem.** Tool-Server (MCP und OpenAPI) stehen in Open WebUI als Liste in der Config `tool_server.connections`. Jede Verbindung trägt ihre Zugriffsrechte unter `config.access_grants`. Leer heißt: nur Admins. Ob ein Konnektor in einem Modell steckt, steht in `meta.toolIds` des Modells (`server:mcp:<id>` bzw. `server:<id oder Position>`). Fehlt einer Person der Zugriff, überspringt Open WebUI den Konnektor im Chat und schreibt nur eine Warnung ins Log. Für Nutzer:innen ist das nicht nachvollziehbar.

**Katalog.** Die Function liest `tool_server.connections` und die Modelle und zeigt je Verbindung:

- Typ (MCP/OpenAPI), Name, Beschreibung, Anmeldeart in Klartext (gemeinsamer API-Key, Open-WebUI-Sitzung, Open-WebUI-OAuth, eigene OAuth-2.1-Anmeldung, keine)
- Zugriff: alle, Gruppennamen, Anzahl Einzelpersonen oder nur Admins
- eigener Status: nutzbar, Antrag offen, kein Zugriff. Die Prüfung nutzt Open WebUIs eigene `has_connection_access`.
- Modelle, in denen der Konnektor hinterlegt ist. Namen nur für Modelle, die die Person sehen darf, der Rest als Anzahl. Hinweis, wenn ein sichtbares Modell den Konnektor nutzt, die Person aber keinen Zugriff hat.
- Katalogangaben der Admins aus der eigenen Tabelle `selfservice_connector_meta`: Anbindung (direkt, über LiteLLM, sonstige), Verantwortlich, Datenklasse, Hinweise, Anträge erlaubt, im Katalog verbergen

Nie ausgegeben werden `key`, `headers` und OAuth-Daten. Die URL sehen nur Admins. Deaktivierte Verbindungen sehen nur Admins, verborgene nur Personen mit Zugriff.

LiteLLM ist bewusst nicht angebunden. Ob ein Konnektor über LiteLLM läuft, tragen Admins als Katalogangabe ein.

**Antrag und Freigabe.** Beantragt wird Lesezugriff für sich selbst oder für Gruppen, in denen die Person Mitglied ist. Teams gehen nicht, weil Open WebUI bei Verbindungen nur Personen und Gruppen prüft. Bei der Freigabe liest die Function `tool_server.connections` neu, ab 1.0 in einer Transaktion mit Zeilensperre, sucht die Verbindung über den Katalog-Schlüssel und ergänzt nur deren `access_grants`. Alle anderen Felder und Verbindungen bleiben unverändert, auch `key` und `headers`. Ein Altformat `access_control` wird dabei wie in Open WebUI selbst nach `access_grants` überführt. Anschließend publiziert die Function `config.tool_servers.updated`.

**Wirkung.** Open WebUI prüft den Zugriff bei jedem Aufruf direkt aus der Config in der Datenbank. Die Freigabe wirkt deshalb sofort auf allen Replicas, ohne Neustart und ohne Cache-Refresh. Voraussetzung ist `ENABLE_PERSISTENT_CONFIG=True` (Standard). Ist es aus, sind Anträge gesperrt.

**Katalog-Schlüssel.** `<typ>:<info.id>`, z. B. `mcp:crm`. Verbindungen ohne ID bekommen `<typ>:url-<Hash aus URL und Pfad>`, damit der Schlüssel beim Umsortieren stabil bleibt und die URL nicht preisgibt. Empfehlung: jeder Verbindung eine ID geben. Open WebUI selbst adressiert OpenAPI-Verbindungen ohne ID über die Listenposition, Modelle verlieren beim Umsortieren also ihre Zuordnung.

**Restrisiko.** Open WebUI speichert die Verbindungsliste als Ganzes. Speichert eine Admin-Person in den Einstellungen eine Ansicht, die vor der Freigabe geladen wurde, überschreibt sie die Freigabe; dagegen hilft auch die Zeilensperre nicht. Der Abgleich bemerkt das, setzt den Antrag auf `revoked` und meldet es. Abhilfe ist ein neuer Antrag, der Audit-Log zeigt die Freigabe.

**Im Chat (ab 2.0.0-phase1.2).** Ein Filter erkennt Konnektoren ohne Zugriff in der Nachricht oder im gewählten Modell und weist das Modell darauf hin, eine Action stellt den Antrag aus dem Chat. Ab 2.1.0 zeigt das Tool „Plugin Discovery“ Katalog, eigene Konnektoren und eigene Anträge als Karte. Alle drei liegen in eigenen Dateien und nutzen die Schnittstelle `app.state.wss_chat` dieser Event-Function. Details: [chat-hinweis.md](chat-hinweis.md), [discovery.md](discovery.md).

## Zuständigkeiten (ab 0.8)

Ohne weitere Angaben entscheiden die zentralen Approver (`approver_group_ids`) über Wissensdatenbanken und Freigaben und Admins über Konnektoren. Im Reiter „Betrieb“ lassen sich Zuständigkeiten festlegen, gespeichert in `selfservice_responsibility`:

| Zuordnung | Wirkung |
|---|---|
| Zielgruppe → Approver-Gruppe | Anträge, die diese Gruppe als Zielgruppe nennen, entscheidet die Approver-Gruppe des Fachbereichs. Zentrale Approver dürfen diese Zielgruppe nicht mehr freigeben. |
| Konnektor → Gruppe der Datenverantwortlichen | Zugriffsanträge auf diesen Konnektor entscheiden die Datenverantwortlichen im Reiter „Zu prüfen“. Sie sehen die aktiven Zugriffe im Reiter „Rezertifizierung“ und können sie entziehen. |

Regeln:

- Ein Antrag mit mehreren Zielgruppen kann mehrere Zuständige haben. Freigeben darf jede Person nur die Zielgruppen, für die sie zuständig ist; die übrigen wählt sie in der Prüfkarte ab. Für die abgewählten Gruppen braucht es einen neuen Antrag.
- Admins (mit `admins_can_approve`) dürfen alles freigeben.
- Tools und Skills entscheiden weiter ausschließlich Admins.
- Die Inbox-Nachricht zu einem neuen Antrag geht an die Zuständigen der Zielgruppen bzw. des Konnektors. Hat eine zugeordnete Gruppe keine Mitglieder, geht sie an die Admins.

## Rezertifizierung von Konnektor-Zugriffen (ab 0.8)

Datenverantwortliche sehen je Konnektor die aktiven Zugriffe, die über den Self-Service freigegeben wurden. „Entziehen“ entfernt genau die damals gesetzten Grants aus der Verbindung (neu lesen, nur diese Einträge ändern, Audit-Zeile `connector_write` mit alten Grants und Listen-Hash) und setzt den Antrag auf `revoked`. Mit `recertify_days` erinnert die Function die Datenverantwortlichen in diesem Abstand per Inbox.

Hat ein Admin dieselbe Person oder Gruppe zusätzlich von Hand eingetragen, lässt sich das nicht unterscheiden: Der Eintrag wird ebenfalls entfernt.

## Komponenten

```mermaid
flowchart LR
    U[Nutzer:in] -->|/self-service| P[Portal]
    A[Approver / Admin] -->|/self-service#review| P
    U -->|nativer Dialog| G[Guard<br/>POST /api/v1/knowledge/create]
    subgraph EF[Event-Function workspace_self_service]
        P --> API[JSON-API<br/>/self-service/api/*]
        G -->|capture| API
        API --> T[(kb_selfservice_request)]
        API --> AN[Prüfung Code und Skills<br/>ohne Ausführung]
    end
    G -->|Admin / Approver| CORE[nativer Handler<br/>create_new_knowledge]
    API -->|Wissensdatenbank| KB[Knowledges.insert_new_knowledge]
    API -->|Freigabe| AGR[AccessGrants.grant_access<br/>je Grant]
    API -->|Tool| TL[nur Annahme<br/>Umsetzung durch AI-Team]
    API -->|Skill| SK[create_new_skill<br/>Owner = Admin]
    API --> IN[Inbox<br/>system.announcement]
    API --> LOG[Audit-Log stdout]
    BG[Hintergrund-Task je Replica<br/>Abgleich, Drift, Policy] --> T
    API --> H[/self-service/api/health/]
```

Im Quellcode (ab 0.9) liegen die Teile in eigenen Modulen: Portal und JSON-API unter `src/wss/web/`, der Guard in `web/guard.py`, die Prüfung unter `analysis/`, die Fachlogik je Antragsart unter `kinds/`, der Hintergrund-Task und Health unter `ops/`. Eingespielt wird daraus eine gebaute Datei, siehe [entwicklung.md](entwicklung.md).

## Ablauf (am Beispiel Skill)

```mermaid
sequenceDiagram
    actor N as Nutzer:in
    participant S as Portal
    participant DB as kb_selfservice_request
    participant I as Inbox
    actor A as Admin
    participant OW as Open WebUI (intern)

    N->>S: Skill prüfen
    S-->>N: Analyse (Pfade, Endungen, Hinweise)
    N->>S: Einreichen
    S->>DB: INSERT kind=skill, status=pending, payload=Dateien+Analyse
    S->>I: Nachricht an alle Admins
    A->>S: Dateien ansehen, Prüfung bestätigen, freigeben
    S->>DB: UPDATE pending→approving (atomar)
    S->>OW: create_new_skill(Owner = Admin, Lesezugriff Antragsteller:in + Zielgruppen)
    S->>DB: UPDATE approving→approved
    S->>I: Nachricht an Antragsteller:in
```

Tools laufen bis zur Annahme genauso, die Annahme legt aber nichts an. Wissensdatenbanken und Freigaben laufen mit der Approver-Gruppe statt der Admins und mit `insert_new_knowledge` bzw. einer Modellkopie und einzelnen Grants.

## Statusmodell

```mermaid
stateDiagram-v2
    [*] --> pending: Antrag
    pending --> approving: Freigabe
    pending --> rejected: Ablehnung
    pending --> withdrawn: Zurückziehen
    approving --> approved: erfolgreich
    approving --> failed: fehlgeschlagen
    approving --> approved: Abgleich, Ergebnis vorhanden
    approving --> failed: Abgleich, kein Ergebnis
    failed --> approving: erneute Freigabe
    failed --> rejected: Ablehnung
    failed --> withdrawn: Zurückziehen
    approved --> revoked: Objekt geändert / Grant extern entfernt
    approved --> revoking: Rezertifizierung (ab 1.0)
    revoking --> revoked: Grant entfernt (oder von der Wartung fortgesetzt)
    revoking --> approved: Schreibfehler, Zugriff unverändert
```

Jeder Übergang ist ein `UPDATE … WHERE status IN (…) RETURNING`. Nur ein Aufruf gewinnt. Ein zweiter Klick auf „freigeben“, auch auf einer anderen Replica, erhält `409`. Ein Fehler bei der Freigabe (z. B. Owner hat gewechselt, Konnektor gelöscht) setzt den Antrag auf `failed`, die Ursache steht in der Antwort und im Log.

Ab 0.7: Steht ein Antrag länger als 10 Minuten auf `approving` (z. B. Neustart mitten in der Freigabe), prüft der Abgleich, ob das Ergebnis schon existiert, und setzt `approved` oder `failed`. Alle Handler sind idempotent: Eine erneute Freigabe legt nichts doppelt an. `revoked` setzt die Drift-Erkennung, siehe [sicherheit.md](sicherheit.md).

## Datenmodell

Tabelle `kb_selfservice_request` in der Open-WebUI-Datenbank (Schema aus `DATABASE_SCHEMA`). Der Name stammt aus 0.1 und bleibt für bestehende Installationen. Die Tabelle wird beim Start mit `create_all(checkfirst=True)` angelegt, fehlende Spalten ergänzt die Function per `ALTER TABLE … ADD COLUMN`. Sie liegt bewusst nicht in Open WebUIs Alembic-Metadaten.

| Spalte | Typ | Inhalt |
|---|---|---|
| `id` | Text, PK | UUID des Antrags |
| `user_id` | Text, Index | Antragsteller:in |
| `kind` | Text | `knowledge`, `share`, `tool`, `skill`, `connector`, ab 2.0 `access` (leer = `knowledge`, Altbestand) |
| `name` | Text | Name der Wissensdatenbank, des Modells, des Tools bzw. des veröffentlichten Skills (max. 120) |
| `description` | Text | Beschreibung (max. 2000) |
| `justification` | Text | Begründung (max. 2000) |
| `audience` | JSON | `[{"type": "group"\|"team", "id": "…"}]`, erhalten Lesezugriff |
| `status` | Text, Index | `pending`, `approving`, `approved`, `rejected`, `failed`, `withdrawn`, ab 0.7 `revoked`, ab 1.0 `revoking` |
| `source` | Text | `portal`, `native` (abgefangener nativer Dialog), ab 2.0 `catalog`, ab 2.0.0-phase1.2 `chat` (Button „Konnektor freischalten“) |
| `target_type` | Text | `model`, `skill` (Freigabe), `tool` bzw. `skill` (Einreichung), `connector`, bei `access` der Inhaltstyp |
| `target_id` | Text | ID des Modells/Skills (Freigabe), die beantragte Tool- oder Skill-ID, der Katalog-Schlüssel des Konnektors bzw. bei `access` die ID des Katalogeintrags |
| `payload` | JSON | Tool: `{"content", "analysis"}`. Skill: `{"files", "analysis", "source_skill_id", "source_version_id"}`. Konnektor: `{"personal", "type"}` |
| `decided_by` | Text | Entscheider:in |
| `decision_comment` | Text | Kommentar zur Entscheidung |
| `knowledge_id` | Text | ID der angelegten Wissensdatenbank |
| `created_at`, `decided_at` | BigInteger | Unix-Zeit |

Tabelle `selfservice_connector_meta` (ab 0.6.0) für die Katalogangaben:

| Spalte | Typ | Inhalt |
|---|---|---|
| `connector_key` | Text, PK | Katalog-Schlüssel, z. B. `mcp:crm` |
| `data` | JSON | `route` (`direct`, `litellm`, `other`), `owner`, `data_class`, `notes`, `requestable`, `hidden`, ab 2.0.0-phase1.2 `keywords` und `chat_hint` (Chat-Hinweis) |
| `updated_by`, `updated_at` | Text, BigInteger | letzte Änderung |

Tabelle `selfservice_catalog` (ab 2.0): Katalog „Plugins“.

| Spalte | Typ | Inhalt |
|---|---|---|
| `id` | Text, PK | UUID des Eintrags |
| `item_type`, `object_id` | Text | Inhaltstyp (`model`, `skill`, `prompt`, `knowledge`, `tool`, `connector`) und ID in Open WebUI bzw. Katalog-Schlüssel des Konnektors, eindeutig je Paar (`uq_wss_catalog_object`) |
| `title`, `summary`, `description` | Text | Titel, ein Satz für Liste und Suche, Beschreibung (Markdown-Teilmenge) |
| `category`, `tags` | Text, JSON | Einordnung für Suche und Filter |
| `provider_group_id` | Text | Anbietergruppe: pflegt den Eintrag und entscheidet Anträge, leer = zentrale Freigabe |
| `visibility` | JSON | `["*"]` = alle, sonst Gruppen-IDs |
| `open_for` | JSON | Phase 2: Gruppen, die ohne Antrag hinzufügen dürfen |
| `version`, `status` | Text | Version des Eintrags, `draft`, `published` oder `deprecated` |
| `created_by`, `updated_by`, `created_at`, `updated_at` | Text, BigInteger | Pflege |
| `baseline` | JSON | geprüfter Stand: `owner`, `sha256` (Fingerabdruck), `at`, `by` (ab 2.0.0-phase1.1) |
| `review_reason` | Text | gesetzt = „neu prüfen“, Eintrag ausgeblendet (ab 2.0.0-phase1.1) |

Anträge der Art `access` speichern in `target_type` den Inhaltstyp, in `target_id` den Eintrag und in `payload` `catalog_id`, `object_id`, `personal`, `provider_group_id` (zum Antragszeitpunkt, nur Audit; zuständig ist die aktuelle Gruppe des Eintrags), `version`, nach der Freigabe `granted`. Konnektor-Anträge aus dem Katalog tragen zusätzlich `catalog_id`. Ein offener Antrag je Person und Eintrag: Unique-Index `uq_wss_open_access`.

Tabelle `selfservice_state` (ab 0.7.0): Schlüssel-Wert-Speicher, damit nur eine Replica eine Meldung verschickt (z. B. `policy` mit dem Fingerabdruck der letzten Abweichungen, `recert:<Konnektor>` mit dem Zeitpunkt der letzten Erinnerung).

Tabelle `selfservice_responsibility` (ab 0.8.0): `scope_type` (`group` oder `connector`), `scope_id` (Gruppen-ID bzw. Katalog-Schlüssel), `approver_group_id`, `updated_by`, `updated_at`. Primärschlüssel `scope_type` + `scope_id`.

Alle Tabellen und Indizes stehen auch als SQL in `sql/postgresql/schema.sql` (mit `auto_migrate` aus spielt man es vorab ein).

Partielle Unique-Indizes (ab 0.7.0) auf offene Anträge (`pending`, `failed`, `approving`): `uq_wss_open_target` auf Art, Zieltyp und Ziel-ID für Tools, Skills und Freigaben, `uq_wss_open_connector` auf Konnektor und Person.

`payload` ab 0.7.0 zusätzlich: Tool und Skill `sha256` (Hash des eingereichten Inhalts). Freigabe `granted` (die gesetzten Grants), `baseline` (Fingerabdruck des Objekts bei Freigabe), ggf. `drift`. Konnektor `granted`, ggf. `missing`.

Ab 0.8.0: Freigabe im Kopie-Modus `mode = copy`, `published_id`, `snapshot`, `snapshot_sha256`, `version`. Konnektor ggf. `recert` (Entzug bei der Rezertifizierung). Nach Ablauf von `retention_days` bleiben nur Hashes, Zählungen, Grants, die Bezüge auf Objekt und Katalogeintrag und die Entscheidung, dazu `purged_at`; die Begründung wird geleert.

## Vorbild Prune (Classic298)

Übernommen: Routen über `__app__` bei `system.startup.completed` bzw. beim Aktivieren registrieren, eigene Routen vor den SPA-Catch-all stellen, Seite nur nach Sitzungsprüfung ausliefern, bei jedem Aufruf den Aktiv-Status prüfen, veraltete Routen nach Code-Updates entfernen, zustandsändernde Aufrufe nur mit `Authorization: Bearer` (bis 2.1.0, seitdem Bearer oder gleiche Herkunft).

Nicht übernommen: Redis-Claims und Live-Reload über Redis Pub/Sub. Die Koordination zwischen Replicas erledigen atomare Statuswechsel in der Datenbank, siehe [betrieb.md](betrieb.md).

## Sicherheitskonzept

- **Authentifizierung:** Seite über die Open-WebUI-Sitzung (`get_current_user`), API über `get_verified_user`. Gesperrte Rollen (z. B. `pending`) werden abgewiesen.
- **CSRF:** Zustandsändernde Aufrufe mit `Authorization: Bearer` (Skripte, API-Keys) oder aus dem Browser nur von derselben Herkunft (Fetch Metadata `Sec-Fetch-Site: same-origin`, ohne Fetch Metadata ein `Origin` passend zum Host). Fremde Seiten, Nachbar-Subdomains und abgeschottete Rahmen (`Origin: null`) bekommen `403`. Bis 2.1.0 galt: nie ohne Bearer-Header. Open WebUI legt im Browser kein Token im localStorage ab, das Portal meldet sich deshalb per HttpOnly-Cookie an. Open WebUI prüft die Herkunft zusätzlich selbst.
- **Sitzung im Overlay (ab 2.1.1):** Läuft der Zugangstoken (standardmäßig nach 15 Minuten) ab, lässt das Portal die Sitzung über Open WebUI im Elternfenster erneuern und wiederholt den Aufruf einmal. Eingaben im Portal meldet es als Aktivität (`/api/v1/auths/sessions/activity`, Kanal `webui-session`), damit die Abmeldung bei Inaktivität nicht greift, während jemand im Overlay arbeitet. Als eigene Seite führt eine abgelaufene Sitzung über die Startseite.
- **Rollen:** Approver-Status wird bei jedem Aufruf aus den Gruppenmitgliedschaften gelesen (inklusive vererbter Gruppen). Tool- und Skill-Einreichungen entscheiden ausschließlich Admins. Die Liste „Zu prüfen“ zeigt nur die Arten, die die Person entscheiden darf.
- **Vier-Augen-Prinzip:** Der eigene Antrag kann nicht freigegeben werden, auch nicht von Admins (abschaltbar über `allow_self_approval`).
- **Zielgruppen:** Antragsteller:innen wählen nur Gruppen und Teams, in denen sie selbst Mitglied sind. Bei der Freigabe prüft die Function die Mitgliedschaft erneut. Approver dürfen Zielgruppen nur streichen, erweitern dürfen nur Admins. Öffentliche Freigaben (`anyone`) sind nicht möglich.
- **Prüfung zum Freigabezeitpunkt:** Antragsart aktiv, `share_types`, antragstellende Person existiert und ist nicht gesperrt, Zielgruppen existieren, Konnektor beantragbar, Inhalt unverändert (SHA-256), Skill-Regeln. Abweichung = `403`/`409`, der Antrag bleibt offen.
- **Guard fail-closed:** Der Guard hängt nicht am Aktiv-Status der Function. Fehler beim Lesen von Valves oder Gruppen ergeben `503` statt Durchlass. Ungültige Valves schalten das Portal ab (ab 1.0) und den Guard auf `block`.
- **Freigaben:** Nur Owner können eine Freigabe beantragen. Vor dem Setzen prüft die Function erneut, ob das Objekt noch existiert und der Owner unverändert ist. Grants werden einzeln ergänzt, nie als ganze Liste zurückgeschrieben. Ändert der Owner das Objekt danach, entzieht die Function die Freigabe (Valve `share_drift_action`).
- **Konnektoren:** Der Katalog gibt keine Zugangsdaten aus, URLs nur an Admins. Freigaben ergänzen ausschließlich Lese-Grants der einen Verbindung, nie öffentlichen Zugriff. Katalogangaben ändern nur Admins.
- **Tools:** Code wird nie ausgeführt, nur geparst (im Thread-Pool mit Zeitlimit). Ab 1.0 legt auch die Annahme nichts an, die Umsetzung macht das AI-Team. Die Durchsicht ist ein Hinweis für die Prüfung. Größenlimit `tool_max_kb`. Tool-IDs werden auf Gültigkeit und laufende Einreichungen geprüft.
- **Skills:** Nur eigene Skills taugen als Quelle. Erlaubte Endungen per Valve, Binärdateien standardmäßig abgelehnt, Pfade nur relativ ohne `..`, höchstens `skill_max_files` Dateien. Alle Hinweise werden gezählt. Skill-ID und Name werden auf Belegung und laufende Einreichungen geprüft. Veröffentlicht wird der Stand zum Zeitpunkt der Einreichung, nicht der aktuelle Stand des Originals.
- **Rechte-Bypass mit Absicht:** Anlage und Freigabe laufen über interne Funktionen. Die Sharing-Rechte der antragstellenden Person greifen dabei nicht, über die Zielgruppe entscheiden die Prüfenden.
- **XSS:** Alle Nutzereingaben inklusive Tool-Code werden per `textContent` ausgegeben, nie als HTML. Die Portalseite sendet eine strikte CSP mit Nonce je Aufruf, `frame-ancestors 'self'` (ab 2.0 für das Overlay, vorher `'none'`) und `nosniff`. `route_prefix` ist auf `/[a-z0-9-]` beschränkt.
- **Missbrauch:** Längenlimits, maximal `max_open_requests_per_user` offene Anträge pro Person über alle Arten (inklusive fehlgeschlagener), atomar geprüft. Rate-Limit je Person für Prüf- und Antragsaufrufe. Listen seitenweise ohne Inhalte.
- **Vertrauenswürdiger Code:** Event-Functions laufen im Open-WebUI-Prozess mit vollen Rechten. Installation nur durch Admins, Code vor dem Einspielen prüfen.
- **Nachvollziehbarkeit:** Jede Aktion erzeugt eine JSON-Zeile im Log, mit SHA-256 des Inhalts bei Tools und Skills. Konnektor-Freigaben protokollieren vorher die alten Grants und den Hash der Verbindungsliste. Die Tabelle hält Antrag, Code und Entscheidung fest.
- **Rechte-Policy:** Ein eingebauter Compliance-Check vergleicht Standardrechte und alle Gruppen mit der Policy des Self-Service, siehe [sicherheit.md](sicherheit.md).

## Bewusste Grenzen

- Eigene Event-Namen lehnt Open WebUI ab (`event_name()` prüft gegen den Katalog). Benachrichtigt wird deshalb direkt über die Inbox.
- In der Prüfansicht lassen sich Zielgruppen nur abwählen. Erweitern geht nur für Admins über die API (`audience` im Freigabe-Aufruf).
- Offene Anträge für „Zu prüfen“ werden je Person nach Zuständigkeit gefiltert (bis 2000 offene Anträge, darüber werden ältere nicht mehr angezeigt).
- Für Wissensdatenbanken und Freigaben bekommen nur Mitglieder der Approver-Gruppen (samt Untergruppen) eine Inbox-Nachricht, Admins außerhalb dieser Gruppen nicht. Ist dort niemand, gehen sie ab 2.1.1 an die Admins, sofern `admins_can_approve` an ist. Tool- und Skill-Einreichungen gehen an alle Admins.
- „Eigene Modelle und Skills“ lädt alle Workspace-Modelle und Skills und filtert nach Owner. Für einige Hundert Einträge reicht das.
- Änderungen an geteilten Modellen wirken im Kopie-Modus erst nach einer neuen Freigabe. Erreicht die Kopie mehrere Fachbereiche, entscheidet die zentrale Freigabe (ab 1.0). Veröffentlichte Skills ändern nur Admins, eine Aktualisierung durch Nutzer:innen ist eine neue Einreichung.
- Konnektoren: Über den Self-Service erteilte Zugriffe entziehen Datenverantwortliche und Admins im Reiter „Rezertifizierung“ (ab 0.8), von Hand eingetragene nur nativ in den Admin-Einstellungen. Eine Anfrage nach einem neuen Konnektor ist noch keine Antragsart.
- Konnektoren: Für Konnektoren mit eigener OAuth-Anmeldung regelt die Freigabe nur, wer den Konnektor sehen darf. Die Anmeldung beim Dienst selbst bleibt persönlich.
- Admins können veröffentlichte Skills und Tools nativ bearbeiten. Das umgeht die Prüfung bewusst und ist nur über das Rollenkonzept abgesichert.
