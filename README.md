# OpenWebUI-Self-Service

Self-Service-Portal für Open WebUI mit **Freigabeschritt**. Nutzer:innen stellen Anträge, Prüfende entscheiden, und erst danach wird etwas angelegt oder geteilt. Drei Antragsarten:

| Antragsart | Was passiert nach der Freigabe | Wer prüft |
|---|---|---|
| **Wissensdatenbank** | Wissensdatenbank wird angelegt, Antragsteller:in wird Owner, Zielgruppen bekommen Lesezugriff | Approver-Gruppe |
| **Freigabe für Modell oder Skill** | Ein eigenes, bisher privates Modell oder ein Skill wird mit Gruppen/Teams geteilt (Lesezugriff) | Approver-Gruppe |
| **Tool-Einreichung** | Der eingereichte Python-Code wird als Tool installiert. Owner wird die freigebende Admin-Person, Antragsteller:in und Zielgruppen bekommen Lesezugriff. | nur Admins |

Umgesetzt als **eine Event-Function** (Open WebUI ≥ 0.10), nach dem Muster des Plugins [Prune von Classic298](https://github.com/Classic298/open-webui-plugins/tree/main/prune). Alles läuft innerhalb von Open WebUI, ohne externe Dienste, und ist damit air-gapped-tauglich.

> **Status:** Version 0.4.0, erster Entwurf des Portals. Gegen den Quellcode von Open WebUI 0.13.0 und 0.14.0 geprüft und mit Smoke-Tests gegen nachgebaute Schnittstellen getestet (60 Checks je Profil). Die Wissensdatenbank-Anträge aus 0.3 laufen auf einer echten Instanz, Freigabe- und Tool-Anträge sind dort noch nicht getestet.

## Warum so und nicht nativ?

- **Wissensdatenbanken:** `workspace.knowledge` schaltet Oberfläche und Anlegen gleichzeitig frei. Eine eigene „Anlegen“-Berechtigung gibt es nicht. Deshalb fängt ein Guard den nativen Create-Endpunkt ab.
- **Modelle und Skills:** Ein privates Modell oder ein privater Skill kostet nichts und ist nur für die Person selbst sichtbar. Geregelt wird deshalb das **Teilen**, über die nativen Rechte `sharing.models` und `sharing.skills` (aus) und einen Freigabe-Antrag im Portal. Core-Routen werden dafür nicht angefasst.
- **Tools:** Tools sind Python-Code, der im Open-WebUI-Prozess läuft, schon beim Anlegen und bei jeder Änderung. Nutzer:innen bekommen deshalb kein `workspace.tools`. Sie reichen Code ein, Admins prüfen und installieren.

Details: [docs/architektur.md](docs/architektur.md).

## Funktionsumfang

- **Portal** unter `/self-service` mit Reitern je Antragsart, „Meine Anträge“ und „Zu prüfen“. Der alte Pfad `/kb-antrag` leitet weiter.
- **Wissensdatenbanken:** Antrag über das Portal oder den abgefangenen nativen Dialog (`capture`), Pflege-Gruppe für die native Oberfläche
- **Freigaben:** Auswahl eigener Modelle und Skills mit Anzeige der aktuellen Freigabe. Bestehende Freigaben bleiben erhalten, neue Lesezugriffe kommen hinzu.
- **Tools:** Prüfung beim Einreichen ohne Ausführung (Syntax, Klasse `Tools`, Methoden, auffällige Imports und Aufrufe, `requirements` im Frontmatter), Code-Ansicht mit Zeilennummern für Admins
- **Für alle Arten:** Vier-Augen-Prinzip, Inbox-Benachrichtigungen, Audit-Log als JSON auf stdout, atomare Statuswechsel über mehrere Replicas, erneute Freigabe nach Fehlern

## Kompatibilität

| Open WebUI | Status | Hinweise |
|---|---|---|
| 0.13.x | unterstützt | Zielgruppen nur Gruppen |
| 0.14.0 | unterstützt | Zielgruppen Gruppen und Teams |
| < 0.10 | nicht möglich | Event-Functions gibt es erst ab 0.10.0 |

Unterschiede im Detail: [docs/kompatibilitaet.md](docs/kompatibilitaet.md).

## Schnellstart

1. Gruppen **KB-Freigabe** (Approver) und **KB-Pflege** anlegen, Rechte wie in [docs/installation.md](docs/installation.md) setzen.
2. Standardrechte für Nutzer:innen: `sharing.*` für Wissensdatenbanken, Modelle und Skills **aus**, `workspace.tools` **aus**.
3. Wer schon 0.3 installiert hat: den Code der bestehenden Function durch `functions/workspace_self_service.py` ersetzen (ID bleibt gleich). Neu: als Function einfügen (0.13: *Admin-Panel → Functions*, 0.14: *Einstellungen → Functions*), speichern, aktivieren.
4. Valves setzen: `approver_group_ids` und `maintainer_group_id` mit den **IDs** der beiden Gruppen. Bestehende Installationen behalten ihren gespeicherten `route_prefix` (meist `/kb-antrag`), bis er geändert wird.
5. Alle Replicas einmal neu starten und das Portal aufrufen.

## Valves

| Valve | Standard | Bedeutung |
|---|---|---|
| `route_prefix` | `/self-service` | Pfad des Portals. `/kb-antrag` leitet dorthin um. |
| `enable_knowledge` | an | Anträge auf Wissensdatenbanken |
| `enable_share` | an | Freigabe-Anträge für Modelle und Skills |
| `enable_tool` | an | Tool-Einreichungen |
| `approver_group_ids` | leer | Gruppen-IDs der Approver für Wissensdatenbanken und Freigaben (dürfen auch nativ anlegen) |
| `admins_can_approve` | an | Admins genehmigen Wissensdatenbanken und Freigaben. Tools prüfen Admins immer. |
| `allow_self_approval` | aus | Aus = Vier-Augen-Prinzip für alle Antragsarten |
| `maintainer_group_id` | leer | Gruppe, in die Antragsteller:innen bei Freigabe einer Wissensdatenbank aufgenommen werden |
| `guard_native_create` | an | Nativen Create-Endpunkt für Wissensdatenbanken abfangen |
| `guard_mode` | `capture` | `capture`: nativer Dialog wird zum Antrag. `block`: Hinweis aufs Portal. |
| `max_open_requests_per_user` | 3 | Offene Anträge pro Person, alle Arten zusammen |
| `tool_max_kb` | 256 | Maximale Größe eingereichten Tool-Codes |
| `notify_inbox` | an | Benachrichtigungen über die Open-WebUI-Inbox |

## Repository

```
functions/workspace_self_service.py   Event-Function (eine Datei, inkl. Portalseite)
docs/architektur.md                   Entscheidungen, Abläufe, Datenmodell, Sicherheit
docs/installation.md                  Rechtekonzept, Installation, Abnahmetest
docs/betrieb.md                       Replicas, Updates, Migration, Audit-Log, Fehlersuche, Rückbau
docs/api.md                           Endpunkte des Portals und des Guards
docs/kompatibilitaet.md               Unterschiede 0.13 / 0.14, genutzte Schnittstellen, Upgrade-Checkliste
tests/smoke_test.py                   Smoke-Test gegen nachgebaute Schnittstellen (Profile 0.13 und 0.14)
```

## Tests

```bash
pip install -r tests/requirements.txt "fastapi==0.163.2"   # Profil 0.14
python tests/smoke_test.py --profile 0.14

pip install "fastapi==0.136.3"                              # Profil 0.13
python tests/smoke_test.py --profile 0.13
```

Die Stubs unter `tests/stubs/open_webui` bilden nur die Schnittstellen nach, die die Function nutzt. Sie ersetzen keinen Test gegen eine echte Instanz.
