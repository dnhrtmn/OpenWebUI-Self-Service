# Betrieb

## Verhalten bei mehreren Replicas

| Vorgang | Wirkung über die Replicas |
|---|---|
| Start (`system.startup.completed`) | Feuert auf jeder Replica, jede hängt Seite, API und Guard ein und legt bei Bedarf die Tabelle an |
| Function aktivieren, Code oder Valves speichern | Event kommt nur auf der Replica an, die den Klick verarbeitet. Diese hängt sofort neu ein, die anderen spätestens beim nächsten Event, das sie verarbeiten. Für sofortige Wirkung: Rolling Restart. |
| Valves ändern | Jede Replica liest die Valves bei Bedarf aus der Datenbank (Cache 15 s), wirkt also überall innerhalb von 15 s |
| Function deaktivieren | Jede Replica prüft den Aktiv-Status aus der Datenbank (Cache 15 s): API antwortet `404`, Guard lässt durch. Die Routen selbst verschwinden erst beim Neustart. |
| Gleichzeitige Freigabe | Atomarer Statuswechsel in der Datenbank, genau ein Aufruf gewinnt, die anderen erhalten `409` |

Redis ist für die Function nicht nötig.

## Updates der Function

1. Neue Version aus `functions/kb_self_service.py` in der Function einfügen und speichern.
2. Die Replica, auf der gespeichert wurde, entfernt die alten Routen und hängt die neuen ein (`function.updated`).
3. **Rolling Restart** aller Replicas, damit überall dieselbe Version läuft.
4. Log prüfen: `kb-self-service bereit unter …` auf jeder Replica.

Ein geänderter `route_prefix` wirkt auf den übrigen Replicas erst nach dem Neustart.

## Upgrades von Open WebUI

Der Guard überdeckt eine Core-Route, und die Function nutzt interne Schnittstellen. Vor jedem Upgrade die [Upgrade-Checkliste](kompatibilitaet.md#upgrade-checkliste) abarbeiten. Nach dem Start der neuen Version im Log nach dieser Warnung suchen:

```
kb-self-service: Core-Handler create_new_knowledge nicht gefunden – Upgrade prüfen!
```

Taucht sie auf, ist der Guard wirkungslos oder der Pfad hat sich geändert. Dann `guard_native_create` prüfen und die Function anpassen.

## Audit-Log

Jede Aktion schreibt eine Zeile über den Logger `kb_self_service` (Level INFO) ins Container-Log:

```
AUDIT {"component": "kb_self_service", "action": "approved", "request_id": "…", "kb_name": "Vertrieb FAQ",
       "requester_id": "…", "actor_id": "…", "actor_email": "approver@example.org", "status": "approved",
       "knowledge_id": "…", "audience": [{"type": "group", "id": "…"}], "ts": 1765440000}
```

| `action` | Auslöser |
|---|---|
| `submitted` | Antrag über die Seite oder den abgefangenen nativen Dialog |
| `approved` | Freigabe, Wissensdatenbank angelegt |
| `rejected` | Ablehnung |
| `withdrawn` | Antragsteller:in hat zurückgezogen |
| `failed` | Anlage bei der Freigabe fehlgeschlagen |

Auswerten z. B. mit:

```bash
podman logs open-webui 2>&1 | grep 'AUDIT {"component": "kb_self_service"'
```

Damit die Zeilen erscheinen, muss das Logging von Open WebUI INFO-Meldungen ausgeben (`GLOBAL_LOG_LEVEL`).

## Auswertungen in der Datenbank (PostgreSQL)

```sql
-- Anträge je Status
SELECT status, count(*) FROM kb_selfservice_request GROUP BY status;

-- Entscheidungen mit Personen
SELECT r.name,
       u.email                     AS antragsteller,
       a.email                     AS entscheider,
       r.status,
       to_timestamp(r.created_at)  AS beantragt,
       to_timestamp(r.decided_at)  AS entschieden,
       r.decision_comment
FROM kb_selfservice_request r
JOIN "user" u      ON u.id = r.user_id
LEFT JOIN "user" a ON a.id = r.decided_by
ORDER BY r.created_at DESC;

-- Offene Anträge älter als 3 Tage
SELECT name, to_timestamp(created_at) FROM kb_selfservice_request
WHERE status = 'pending' AND created_at < extract(epoch FROM now() - interval '3 days');
```

Bei gesetztem `DATABASE_SCHEMA` den Tabellennamen entsprechend qualifizieren.

## Fehlersuche

| Symptom | Ursache | Lösung |
|---|---|---|
| `/kb-antrag` zeigt die normale Open-WebUI-Oberfläche oder „Seite nicht gefunden“ | Routen auf dieser Replica noch nicht eingehängt | Log auf `bereit unter` prüfen, Replica neu starten |
| `/kb-antrag` leitet auf `/` um | nicht angemeldet, Rolle `pending` oder Function deaktiviert | Anmeldung, Rolle bzw. Aktiv-Status prüfen |
| Approver sieht keine „Offenen Anträge“ | Gruppe nicht in `approver_group_ids` (IDs, keine Namen!) oder `admins_can_approve` aus | Valve mit Gruppen-ID setzen |
| Keine Inbox-Nachrichten | `ENABLE_NOTIFICATIONS` aus, `notify_inbox` aus oder Empfänger nicht in einer Approver-Gruppe | Einstellungen prüfen. Admins außerhalb der Approver-Gruppen werden nicht benachrichtigt. |
| Approver landet im nativen Dialog bei „Antrag eingereicht“ | Approver-Status nicht erkannt | `approver_group_ids` prüfen |
| `429 Zu viele offene Anträge` | Limit erreicht | Entscheidung abwarten oder `max_open_requests_per_user` erhöhen |
| Antrag steht auf „Fehler“ | Anlage bei der Freigabe gescheitert | Log `Anlage fehlgeschlagen` prüfen, danach erneut freigeben |
| Antragsteller:in kann die freigegebene Wissensdatenbank nicht öffnen | nicht in KB-Pflege oder Gruppe ohne `workspace.knowledge` | `maintainer_group_id` und Gruppenrechte prüfen |
| Owner kann die Zielgruppe nicht ändern | gewollt: ohne `sharing.knowledge` nur vollständiges Entfernen möglich | neuen Antrag stellen oder Approver/Admin ändert die Freigabe |

## Rückbau

1. Function deaktivieren. Die API antwortet ab sofort `404`, der Guard lässt durch (natives Verhalten).
2. Function löschen und alle Replicas neu starten, damit die Routen verschwinden.
3. Antragsdaten bei Bedarf sichern, dann optional `DROP TABLE kb_selfservice_request;`.
4. Angelegte Wissensdatenbanken bleiben erhalten, ebenso die Mitgliedschaften in KB-Pflege.
