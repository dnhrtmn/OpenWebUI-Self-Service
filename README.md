# OpenWebUI-Self-Service

Self-Service für **Wissensdatenbanken in Open WebUI mit Freigabeschritt**. Nutzer:innen beantragen eine Wissensdatenbank, eine Approver-Gruppe prüft den Antrag, und erst nach der Freigabe legt Open WebUI die Wissensdatenbank an. Die antragstellende Person wird Eigentümer:in.

Umgesetzt als **eine Event-Function** (Open WebUI ≥ 0.10), nach dem Muster des Plugins [Prune von Classic298](https://github.com/Classic298/open-webui-plugins/tree/main/prune). Alles läuft innerhalb von Open WebUI, ohne externe Dienste, und ist damit air-gapped-tauglich.

> **Status:** Proof of Concept, Version 0.3.1. Gegen den Quellcode von Open WebUI 0.13.0 und 0.14.0 geprüft und mit Smoke-Tests gegen nachgebaute Schnittstellen getestet. Ein Test gegen eine laufende Instanz steht noch aus.

## Warum nicht die native Funktion?

In Open WebUI steuert die Berechtigung `workspace.knowledge` zwei Dinge auf einmal: das Anlegen von Wissensdatenbanken (`POST /api/v1/knowledge/create`) **und** die gesamte Knowledge-Oberfläche. Eine eigene „Anlegen“-Berechtigung gibt es nicht. Wer Nutzer:innen das Anlegen nur nach Freigabe erlauben will, kann die Berechtigung also nicht einfach entziehen, ohne ihnen auch die Pflege ihrer freigegebenen Wissensdatenbanken zu nehmen. Details: [docs/architektur.md](docs/architektur.md).

## Funktionsumfang

- **Antragsseite** unter `/kb-antrag`: Name, Beschreibung, Begründung, Lesezugriff für eigene Gruppen (ab 0.14 auch Teams), Übersicht „Meine Anträge“ mit Status, Zurückziehen offener Anträge
- **Freigabe** auf derselben Seite für Mitglieder der Approver-Gruppe(n) und Admins, mit Kommentar, Vier-Augen-Prinzip
- **Anlage nach Freigabe** über die internen Open-WebUI-Funktionen: Antragsteller:in wird Owner, Zielgruppen erhalten Lesezugriff, Metadaten-Embedding und Event `knowledge.created` wie beim nativen Weg
- **Guard** auf dem nativen Endpunkt `POST /api/v1/knowledge/create`: Nicht-Approver werden abgefangen (Modus `capture`: Eingaben im nativen Dialog werden zum Antrag; Modus `block`: Verweis auf die Antragsseite)
- **Pflege-Gruppe:** Antragsteller:innen werden bei Freigabe automatisch in eine Gruppe mit `workspace.knowledge` aufgenommen und können ihre Wissensdatenbank in der nativen Oberfläche pflegen
- **Benachrichtigungen** über die Open-WebUI-Inbox an Approver und Antragsteller:innen
- **Audit-Log** als JSON-Zeilen auf stdout und vollständige Antragshistorie in einer eigenen Tabelle
- **Mehrere Replicas:** Statuswechsel sind atomar in der Datenbank, eine doppelte Anlage ist ausgeschlossen

## Kompatibilität

| Open WebUI | Status | Hinweise |
|---|---|---|
| 0.13.x | unterstützt | Zielgruppen nur Gruppen |
| 0.14.0 | unterstützt | Zielgruppen Gruppen und Teams |
| < 0.10 | nicht möglich | Event-Functions gibt es erst ab 0.10.0 |

Unterschiede im Detail: [docs/kompatibilitaet.md](docs/kompatibilitaet.md).

## Schnellstart

1. Gruppen **KB-Freigabe** (Approver) und **KB-Pflege** anlegen, Rechte wie in [docs/installation.md](docs/installation.md) setzen.
2. In den Standardrechten `workspace.knowledge` und `sharing.knowledge` für normale Nutzer:innen **ausschalten**.
3. `functions/kb_self_service.py` als Function einfügen (0.13: *Admin-Panel → Functions*, 0.14: *Einstellungen → Functions*), speichern, aktivieren.
4. Valves setzen: `approver_group_ids` und `maintainer_group_id` mit den **IDs** der beiden Gruppen.
5. Alle Replicas einmal neu starten und `/kb-antrag` aufrufen.

## Valves

| Valve | Standard | Bedeutung |
|---|---|---|
| `route_prefix` | `/kb-antrag` | Pfad der Seite und der API. Reservierte Pfade (`/api`, `/static`, `/workspace` …) werden auf den Standard zurückgesetzt. |
| `approver_group_ids` | leer | Kommagetrennte Gruppen-IDs. Mitglieder dürfen freigeben, ablehnen und nativ anlegen. |
| `admins_can_approve` | an | Admins dürfen freigeben. Nativ anlegen dürfen Admins immer. |
| `allow_self_approval` | aus | Aus = Vier-Augen-Prinzip, der eigene Antrag kann nicht freigegeben werden. |
| `maintainer_group_id` | leer | Gruppe, in die Antragsteller:innen bei Freigabe aufgenommen werden (Pflege in der nativen Oberfläche). |
| `guard_native_create` | an | Nativen Create-Endpunkt für Nicht-Approver abfangen. |
| `guard_mode` | `capture` | `capture`: nativer Dialog wird zum Antrag. `block`: Hinweis auf die Antragsseite. |
| `max_open_requests_per_user` | 3 | Maximale Zahl offener Anträge pro Person. |
| `notify_inbox` | an | Benachrichtigungen über die Open-WebUI-Inbox. |

## Repository

```
functions/kb_self_service.py   Event-Function (eine Datei, inkl. Seite)
docs/architektur.md            Ausgangslage, bewertete Optionen, Entscheidung, Ablauf, Sicherheit
docs/installation.md           Rechtekonzept, Installation, Abnahmetest
docs/betrieb.md                Replicas, Updates, Audit-Log, Fehlersuche, Rückbau
docs/api.md                    Endpunkte der Seite und des Guards
docs/kompatibilitaet.md        Unterschiede 0.13 / 0.14, Upgrade-Checkliste
tests/smoke_test.py            Smoke-Test gegen nachgebaute Schnittstellen (Profile 0.13 und 0.14)
```

## Tests

```bash
pip install -r tests/requirements.txt "fastapi==0.163.2"   # Profil 0.14
python tests/smoke_test.py --profile 0.14

pip install "fastapi==0.136.3"                              # Profil 0.13
python tests/smoke_test.py --profile 0.13
```

Die Stubs unter `tests/stubs/open_webui` bilden nur die Schnittstellen nach, die die Function nutzt. Sie ersetzen keinen Test gegen eine echte Instanz.
