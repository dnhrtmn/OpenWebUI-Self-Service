# Architektur und Entscheidung

## Ausgangslage

Nutzer:innen sollen Wissensdatenbanken (Knowledge Bases) in Open WebUI selbst beantragen können. Angelegt wird erst nach einer Freigabe. Rahmenbedingungen:

- nur Open WebUI, keine externen Dienste (kein n8n, keine Mail-Gateways)
- air-gapped Betrieb, keine Ressourcen aus dem Internet
- mehrere Open-WebUI-Replicas, PostgreSQL als Datenbank
- nachvollziehbare Entscheidungen (wer hat was wann beantragt und freigegeben)

## Das eigentliche Problem

Open WebUI kennt für Wissensdatenbanken keine eigene „Anlegen“-Berechtigung. `workspace.knowledge` steuert zwei Dinge gleichzeitig:

| Wirkung | Fundstelle (0.13.0 und 0.14.0) |
|---|---|
| Backend: `POST /api/v1/knowledge/create` verlangt `workspace.knowledge` (oder Admin) | `routers/knowledge.py`, `create_new_knowledge` |
| Frontend: ohne `workspace.knowledge` leitet `/workspace/knowledge/...` auf `/` um, der Menüpunkt fehlt | `workspace/+layout.svelte` (0.13) bzw. `Workspace.svelte` (0.14) |

Das Hochladen von Dateien, Umbenennen oder Löschen einer bestehenden Wissensdatenbank prüft das Backend dagegen nur über Owner- bzw. Schreibrecht. Entzieht man `workspace.knowledge`, ist das Anlegen gesperrt, aber auch die Pflege über die Oberfläche. Die Lösung braucht deshalb zwei Teile: einen eigenen Antragsweg **und** einen Guard vor dem nativen Endpunkt.

## Bewertete Optionen

| Option | Bewertung |
|---|---|
| **Event-Function mit eigener Seite und Guard** (gewählt) | Volle Kontrolle über Formular und Freigabeansicht, echte Sperre vor der Anlage, mehrere Replicas, keine Abhängigkeiten. Nachteil: Der Guard überdeckt eine Core-Route und muss bei Upgrades geprüft werden. |
| Pipe als „virtuelles Modell“ mit `__event_call__` (input/confirmation) | Schnell gebaut, nur Standard-Primitive. Dialoge haben aber nur ein Eingabefeld, Approver bekommen keine Übersicht. Allein keine echte Sperre, da der native Endpunkt offen bleibt. |
| Event-Function, die auf `knowledge.created` reagiert und nachträglich sperrt | Kein echter Freigabeschritt: Die Wissensdatenbank existiert sofort, der Owner hat Zugriff. Events werden ohne Retry zugestellt. Verworfen. |
| Externer Workflow (z. B. n8n-Formular mit Admin-API-Key) | Freigabe außerhalb von Open WebUI, Admin-Schlüssel in einem Fremdsystem. Widerspricht der Vorgabe „nur Open WebUI“. Verworfen. |

## Vorbild Prune (Classic298)

Prune zeigt, wie eine Event-Function eine eigene Seite samt API in Open WebUI einhängt. Übernommen:

- Routen über `__app__` registrieren, sobald `system.startup.completed` bzw. das Aktivieren der Function eintrifft
- eigene Routen vor den SPA-Catch-all stellen, sonst liefert Open WebUI seine eigene Seite aus
- Seite nur nach Sitzungsprüfung ausliefern, sonst Redirect auf `/`
- bei jedem API-Aufruf prüfen, ob die Function noch aktiv ist (Routen überleben das Deaktivieren bis zum Neustart)
- veraltete eigene Routen nach einem Code-Update entfernen und neu einhängen
- zustandsändernde Aufrufe nur mit `Authorization: Bearer` (CSRF-Härtung)

Nicht übernommen: Redis-Claims und Live-Reload über Redis Pub/Sub. Die Koordination zwischen Replicas erledigen hier atomare Statuswechsel in der Datenbank, siehe [betrieb.md](betrieb.md).

## Komponenten

```mermaid
flowchart LR
    U[Nutzer:in] -->|/kb-antrag| P[Antragsseite]
    A[Approver] -->|/kb-antrag| P
    U -->|nativer Dialog| G[Guard<br/>POST /api/v1/knowledge/create]
    subgraph EF[Event-Function kb_self_service]
        P --> API[JSON-API<br/>/kb-antrag/api/*]
        G -->|capture| API
        API --> T[(Tabelle<br/>kb_selfservice_request)]
    end
    G -->|Admin / Approver| CORE[nativer Handler<br/>create_new_knowledge]
    API -->|Freigabe| KB[Knowledges.insert_new_knowledge<br/>+ Access Grants]
    API --> IN[Inbox<br/>system.announcement]
    API --> LOG[Audit-Log stdout]
```

## Ablauf

```mermaid
sequenceDiagram
    actor N as Nutzer:in
    participant S as /kb-antrag
    participant DB as kb_selfservice_request
    participant I as Inbox
    actor A as Approver
    participant OW as Open WebUI (intern)

    N->>S: Antrag (Name, Beschreibung, Begründung, Zielgruppen)
    S->>DB: INSERT status=pending
    S->>I: Nachricht an Approver-Gruppen
    A->>S: Freigeben (Kommentar)
    S->>DB: UPDATE pending→approving (atomar)
    S->>OW: insert_new_knowledge(owner = Antragsteller:in, Lesezugriff Zielgruppen)
    S->>OW: Metadaten-Embedding, Event knowledge.created
    S->>OW: Antragsteller:in → Pflege-Gruppe
    S->>DB: UPDATE approving→approved, knowledge_id
    S->>I: Nachricht an Antragsteller:in (Link zur Wissensdatenbank)
```

## Statusmodell

```mermaid
stateDiagram-v2
    [*] --> pending: Antrag
    pending --> approving: Freigabe
    pending --> rejected: Ablehnung
    pending --> withdrawn: Zurückziehen
    approving --> approved: Anlage erfolgreich
    approving --> failed: Anlage fehlgeschlagen
    failed --> approving: erneute Freigabe
    failed --> rejected: Ablehnung
```

Jeder Übergang ist ein `UPDATE … WHERE status IN (…) RETURNING`. Nur ein Aufruf gewinnt. Ein zweiter Klick auf „freigeben“, auch auf einer anderen Replica, erhält `409`.

## Datenmodell

Tabelle `kb_selfservice_request` in der Open-WebUI-Datenbank (Schema aus `DATABASE_SCHEMA`). Sie wird beim Start mit `create_all(checkfirst=True)` angelegt und liegt bewusst nicht in Open WebUIs Alembic-Metadaten.

| Spalte | Typ | Inhalt |
|---|---|---|
| `id` | Text, PK | UUID des Antrags |
| `user_id` | Text, Index | Antragsteller:in |
| `name` | Text | Name der Wissensdatenbank (max. 120 Zeichen) |
| `description` | Text | Beschreibung (max. 2000) |
| `justification` | Text | Begründung (max. 2000) |
| `audience` | JSON | `[{"type": "group"\|"team", "id": "…"}]`, erhalten Lesezugriff |
| `status` | Text, Index | `pending`, `approving`, `approved`, `rejected`, `failed`, `withdrawn` |
| `source` | Text | `portal` (Antragsseite) oder `native` (abgefangener nativer Dialog) |
| `decided_by` | Text | Entscheider:in |
| `decision_comment` | Text | Kommentar zur Entscheidung |
| `knowledge_id` | Text | ID der angelegten Wissensdatenbank |
| `created_at`, `decided_at` | BigInteger | Unix-Zeit |

## Guard

Die Function hängt eine eigene Route `POST /api/v1/knowledge/create` **vor** den Core-Router. Starlette nimmt die erste passende Route, also landet jeder Aufruf zuerst im Guard:

| Wer | Ergebnis |
|---|---|
| Admin, Mitglied einer Approver-Gruppe | Weiter an den Original-Handler, native Anlage wie gewohnt |
| Function deaktiviert oder `guard_native_create` aus | Weiter an den Original-Handler (Verhalten wie ohne Plugin) |
| alle anderen, Modus `capture` | Antrag aus Name, Beschreibung und Gruppen/Teams des nativen Dialogs, Antwort `403` mit Hinweistext (das Frontend zeigt ihn als Toast) |
| alle anderen, Modus `block` | `403` mit Verweis auf die Antragsseite |

Andere Wege, als Nicht-Admin eine Wissensdatenbank anzulegen, gibt es in 0.13.0 und 0.14.0 nicht. Die beiden Endpunkte für externe Wissensdatenbanken verlangen Admin-Rechte.

## Sicherheitskonzept

- **Authentifizierung:** Seite über die Open-WebUI-Sitzung (`get_current_user`), API über `get_verified_user`. Gesperrte Rollen (z. B. `pending`) werden abgewiesen.
- **CSRF:** Anlegen, Freigeben, Ablehnen und Zurückziehen nur mit `Authorization: Bearer`, nie allein per Cookie.
- **Rollen:** Approver-Status wird bei jedem Aufruf aus den Gruppenmitgliedschaften gelesen (inklusive vererbter Gruppen). Freigabelisten sehen nur Approver.
- **Vier-Augen-Prinzip:** Der eigene Antrag kann nicht freigegeben werden (abschaltbar über `allow_self_approval`).
- **Zielgruppen:** Antragsteller:innen können nur Gruppen und Teams wählen, in denen sie selbst Mitglied sind. Approver können beim Freigeben über die API jede existierende Gruppe oder jedes Team setzen. Öffentliche Freigaben (`anyone`) sind nicht möglich.
- **Rechte-Bypass mit Absicht:** Die Anlage läuft direkt über `Knowledges.insert_new_knowledge`. Die Sharing-Rechte der antragstellenden Person greifen dabei nicht. Über die Zielgruppe entscheidet der Approver.
- **Nach der Freigabe:** Ohne `sharing.knowledge` können Owner die Freigabe in der nativen Oberfläche nur vollständig entfernen, aber nicht erweitern oder umbauen (`validate_access_grants`).
- **XSS:** Alle Nutzereingaben werden auf der Seite per `textContent` ausgegeben, nie als HTML.
- **Missbrauch:** Längenlimits, maximal `max_open_requests_per_user` offene Anträge pro Person.
- **Vertrauenswürdiger Code:** Event-Functions laufen im Open-WebUI-Prozess mit vollen Rechten. Installation nur durch Admins, Code vor dem Einspielen prüfen.
- **Nachvollziehbarkeit:** Jede Aktion erzeugt eine JSON-Zeile im Log, und die Tabelle hält Antrag und Entscheidung dauerhaft fest (siehe [betrieb.md](betrieb.md)).

## Bewusste Grenzen

- Eigene Event-Namen (z. B. `kb_request.submitted`) lehnt Open WebUI ab (`event_name()` prüft gegen den Katalog). Benachrichtigt wird deshalb direkt über die Inbox.
- Die Freigabeansicht übernimmt die beantragten Zielgruppen unverändert. Anpassen ist nur über die API möglich (`audience` im Freigabe-Aufruf).
- Admins werden nur dann per Inbox benachrichtigt, wenn sie Mitglied einer Approver-Gruppe sind.
