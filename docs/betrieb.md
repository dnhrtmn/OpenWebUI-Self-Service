# Betrieb

## Verhalten bei mehreren Replicas

| Vorgang | Wirkung über die Replicas |
|---|---|
| Start (`system.startup.completed`) | Feuert auf jeder Replica, jede hängt Portal, API und Guard ein, legt bei Bedarf die Tabelle an und ergänzt fehlende Spalten |
| Function aktivieren, Code oder Valves speichern | Event kommt nur auf der Replica an, die den Klick verarbeitet. Diese hängt sofort neu ein, die anderen spätestens beim nächsten Event, das sie verarbeiten. Für sofortige Wirkung: Rolling Restart. |
| Valves ändern | Jede Replica liest die Valves bei Bedarf aus der Datenbank (Cache 15 s), wirkt also überall innerhalb von 15 s. Ausnahme: `route_prefix` (Neustart). |
| Function deaktivieren | Jede Replica prüft den Aktiv-Status aus der Datenbank (Cache 15 s): API antwortet `404`, Guard lässt durch. Die Routen selbst verschwinden erst beim Neustart. |
| Gleichzeitige Freigabe | Atomarer Statuswechsel in der Datenbank, genau ein Aufruf gewinnt, die anderen erhalten `409` |
| Tool-Freigabe | Der native Handler legt das Tool an und lädt das Modul auf der Replica, die die Freigabe verarbeitet. Die anderen Replicas laden es wie jedes Tool beim ersten Gebrauch aus der Datenbank. |
| Konnektor-Freigabe | Schreibt `tool_server.connections` in der Datenbank. Open WebUI liest die Liste bei jeder Zugriffsprüfung neu, die Freigabe wirkt sofort auf allen Replicas. |

Redis ist für die Function nicht nötig.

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

## Upgrades von Open WebUI

Der Guard überdeckt eine Core-Route, und die Function nutzt interne Schnittstellen. Vor jedem Upgrade die [Upgrade-Checkliste](kompatibilitaet.md#upgrade-checkliste) abarbeiten. Nach dem Start der neuen Version im Log nach dieser Warnung suchen:

```
self-service: Core-Handler create_new_knowledge nicht gefunden – Upgrade prüfen!
```

Taucht sie auf, ist der Guard wirkungslos oder der Pfad hat sich geändert. Dann `guard_native_create` prüfen und die Function anpassen.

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
| `submitted` | Antrag über das Portal oder den abgefangenen nativen Dialog |
| `approved` | Freigabe erfolgreich (Wissensdatenbank angelegt, Freigabe gesetzt, Tool installiert bzw. Skill veröffentlicht) |
| `rejected` | Ablehnung |
| `withdrawn` | Antragsteller:in hat zurückgezogen |
| `failed` | Ausführung der Freigabe fehlgeschlagen |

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

-- Freigegebener Tool-Code (Revision: was genau wurde installiert?)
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

| Symptom | Ursache | Lösung |
|---|---|---|
| Portal zeigt die normale Open-WebUI-Oberfläche oder „Seite nicht gefunden“ | Routen auf dieser Replica noch nicht eingehängt | Log auf `bereit unter` prüfen, Replica neu starten |
| Portal leitet auf `/` um | nicht angemeldet, Rolle `pending` oder Function deaktiviert | Anmeldung, Rolle bzw. Aktiv-Status prüfen |
| Reiter „Zu prüfen“ fehlt | weder Approver noch Admin | `approver_group_ids` (IDs, keine Namen!) bzw. `admins_can_approve` prüfen |
| Approver sieht keine Tool- oder Skill-Einreichungen | gewollt: Tools und Skills prüfen nur Admins | – |
| Admin sieht keine Wissensdatenbank- und Freigabe-Anträge | `admins_can_approve` aus | Valve einschalten oder Admin in die Approver-Gruppe aufnehmen |
| Keine Inbox-Nachrichten | `ENABLE_NOTIFICATIONS` aus, `notify_inbox` aus oder Empfänger nicht in einer Approver-Gruppe | Einstellungen prüfen. Tool-Einreichungen gehen an alle Admins. |
| Approver landet im nativen Dialog bei „Antrag eingereicht“ | Approver-Status nicht erkannt | `approver_group_ids` prüfen |
| Pflegende dürfen nativ anlegen | KB-Pflege hängt unter KB-Freigabe (Untergruppe zählt als Mitglied) | Gruppen nebeneinander anordnen |
| „Modell freigeben“ zeigt keine Einträge | Person besitzt keine Workspace-Modelle (oder ist nicht in der Modell-Autorengruppe) | – |
| Freigabe-Antrag für Skill endet mit `403` | gewollt: Skills laufen über „Skill einreichen“ (`share_types`) | Skill einreichen |
| „Skill einreichen“ bietet keinen eigenen Skill an | Person besitzt keine Skills | `SKILL.md` einfügen oder in die Skill-Autorengruppe aufnehmen |
| `409` bei Skill-Einreichung | Skill-ID oder Name vergeben bzw. schon eingereicht | andere ID bzw. anderen Namen wählen |
| Normale Nutzer:innen können Skills im Chat anlegen | `workspace.skills` oder `workspace.skills_import` über Standardrechte oder eine Gruppe aktiv | Rechte nur der Skill-Autorengruppe geben |
| Nutzer:innen können Modelle trotzdem selbst teilen | `sharing.models`/`sharing.skills` über Standardrechte oder eine Gruppe aktiv | Sharing-Rechte überall außer bei Admins ausschalten |
| `409` bei Tool-Einreichung | Tool-ID vergeben oder schon eingereicht | andere ID wählen |
| Tool-Freigabe endet mit „Anlage fehlgeschlagen: …“ | Modul lädt nicht (Importfehler, fehlende Pakete, pip offline) | Ursache in der Meldung und im Log, Paket bereitstellen, erneut freigeben oder ablehnen |
| Skill-Freigabe endet mit „Anlage fehlgeschlagen: …“ | ID oder Name inzwischen vergeben, ungültige Datei | Antrag ablehnen und mit anderer ID/anderem Namen neu einreichen lassen |
| Freigabe endet mit `409` „existiert nicht mehr“ / „nicht mehr Owner“ | Modell/Skill gelöscht oder Owner gewechselt | Antrag ablehnen, ggf. neu stellen lassen |
| `429 Zu viele offene Anträge` | Limit erreicht (alle Arten zusammen) | Entscheidung abwarten oder `max_open_requests_per_user` erhöhen |
| Antrag steht auf „Fehler“ | Ausführung der Freigabe gescheitert | Log prüfen, danach erneut freigeben |
| Antragsteller:in kann die freigegebene Wissensdatenbank nicht öffnen | nicht in KB-Pflege oder Gruppe ohne `workspace.knowledge` | `maintainer_group_id` und Gruppenrechte prüfen |
| Konnektor-Freigabe ist nach kurzer Zeit wieder weg | Admin hat zeitgleich in den Einstellungen die Verbindungen gespeichert (ältere Ansicht überschreibt die Liste) | Antrag erneut stellen und freigeben. Der Audit-Log zeigt die erste Freigabe. |
| Konnektor steht auf „nutzbar“, im Chat passiert nichts | Eigene OAuth-Anmeldung beim Dienst fehlt, oder der Tool-Server ist nicht erreichbar | Im Chat beim Konnektor anmelden, Log auf `Access denied`/Verbindungsfehler prüfen |
| Konnektor fehlt im Katalog | deaktiviert, verborgen oder Valve `enable_connector` aus | Admin-Ansicht im Portal prüfen |
| Owner kann die Zielgruppe nicht ändern | gewollt: ohne Sharing-Recht nur vollständiges Entfernen möglich | neuen Antrag stellen oder Admin ändert die Freigabe |

## Rückbau

1. Function deaktivieren. Die API antwortet ab sofort `404`, der Guard lässt durch (natives Verhalten).
2. Function löschen und alle Replicas neu starten, damit die Routen verschwinden.
3. Antragsdaten bei Bedarf sichern (inklusive Tool-Code für die Revision), dann optional `DROP TABLE kb_selfservice_request;` und `DROP TABLE selfservice_connector_meta;`.
4. Angelegte Wissensdatenbanken, gesetzte Freigaben, installierte Tools, veröffentlichte Skills und Konnektor-Zugriffe bleiben erhalten, ebenso die Mitgliedschaften in KB-Pflege.
