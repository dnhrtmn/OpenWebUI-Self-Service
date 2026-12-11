# Installation und Rechtekonzept

## Voraussetzungen

- Open WebUI **0.13.x oder 0.14.0** (Event-Functions ab 0.10.0, getestete Schnittstellen 0.13.0/0.14.0)
- `ENABLE_FUNCTIONS` aktiv (Standard)
- Inbox aktiv: `ENABLE_NOTIFICATIONS=True` (Standard), sonst gibt es keine Benachrichtigungen
- PostgreSQL oder SQLite als Open-WebUI-Datenbank. Die Function legt ihre Tabelle selbst an, der DB-User braucht dafür `CREATE`-Rechte im Schema.

## Rechtekonzept

| Wer | `workspace.knowledge` | `sharing.knowledge` | Rolle im Ablauf |
|---|---|---|---|
| Standardrechte (alle Nutzer:innen) | aus | aus | stellen Anträge über `/kb-antrag` |
| Gruppe **KB-Pflege** | an | aus | Owner freigegebener Wissensdatenbanken, pflegen Dateien in der nativen Oberfläche |
| Gruppe **KB-Freigabe** (Approver) | an | nach Bedarf | geben frei, dürfen nativ anlegen |
| Admins | immer | immer | dürfen nativ anlegen, freigeben, wenn `admins_can_approve` an ist |

Hinweise:

- Rechte addieren sich: Open WebUI kombiniert Standardrechte und alle Gruppen, das großzügigste Recht gewinnt. **KB-Pflege darf deshalb kein Sharing-Recht haben**, sonst könnten Owner die Zielgruppe selbst erweitern.
- Mitglieder von KB-Pflege sehen den nativen „Neu“-Dialog. Der Guard fängt ihn ab (`capture` oder `block`).
- Ab 0.14 gibt es zusätzlich `access_grants.allow_teams`. Für die Freigabe spielt es keine Rolle, weil der Approver die Zielgruppe festlegt.

### Standardrechte per Umgebungsvariable

```bash
USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS=False
USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ALLOW_SHARING=False
USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ALLOW_PUBLIC_SHARING=False
```

Das sind auch die Standardwerte von Open WebUI. Sind die Rechte bereits in der Datenbank gespeichert, gelten die Werte aus dem Admin-Panel (Benutzer → Berechtigungen).

## Schritt für Schritt

### 1. Gruppen anlegen

In der Gruppenverwaltung des Admin-Panels (Berechtigungen der Gruppe):

1. **KB-Freigabe** anlegen, Approver als Mitglieder eintragen, `workspace.knowledge` an.
2. **KB-Pflege** anlegen, ohne Mitglieder, `workspace.knowledge` an, `sharing.knowledge` und `sharing.public_knowledge` aus.
3. Die **IDs** beider Gruppen notieren. Die Valves erwarten IDs, keine Namen. Abrufbar z. B. als Admin über `GET /api/v1/groups/`.

### 2. Function einspielen

1. Inhalt von `functions/kb_self_service.py` kopieren.
2. Open WebUI 0.13: *Admin-Panel → Functions → +*. Open WebUI 0.14: *Einstellungen → Functions → +*.
3. Einfügen, speichern. Open WebUI erkennt den Typ „Event“ an der Klasse `Event`.
4. Function **aktivieren**.

### 3. Valves setzen

| Valve | Wert |
|---|---|
| `approver_group_ids` | ID von KB-Freigabe (mehrere kommagetrennt möglich) |
| `maintainer_group_id` | ID von KB-Pflege |
| `guard_mode` | `capture` (nativer Dialog wird zum Antrag) oder `block` (nur Hinweis) |

Alle weiteren Valves sind im [README](../README.md#valves) beschrieben.

### 4. Replicas neu starten

Beim Aktivieren hängt nur die Replica, die den Klick verarbeitet hat, die Routen sofort ein. Die übrigen holen das beim nächsten Event nach, das sie verarbeiten (z. B. ein Login). Damit Antragsseite und Guard sofort überall greifen: **alle Replicas einmal neu starten** (Rolling Restart genügt). Danach steht im Log jeder Replica:

```
kb-self-service bereit unter /kb-antrag (guard=True/capture)
```

### 5. Abnahmetest

| # | Schritt | Erwartung |
|---|---|---|
| 1 | Als normale:r Nutzer:in `/kb-antrag` öffnen | Formular und „Meine Anträge“, keine Freigabeansicht |
| 2 | Antrag mit einer eigenen Gruppe stellen | Status „offen“, Approver erhalten eine Inbox-Nachricht |
| 3 | Als Approver `/kb-antrag` öffnen | Abschnitt „Offene Anträge“ mit dem Antrag |
| 4 | Als Antragsteller:in den eigenen Antrag freigeben (falls auch Approver) | Abgelehnt: Vier-Augen-Prinzip |
| 5 | Als anderer Approver freigeben | Status „freigegeben“, Inbox-Nachricht mit Link an die antragstellende Person |
| 6 | Als Antragsteller:in den Link öffnen | Wissensdatenbank öffnet sich, Dateien lassen sich hochladen |
| 7 | Als Mitglied der Zielgruppe im Chat eine Wissensdatenbank anhängen (`#` oder Plus-Menü) | Wissensdatenbank ist auswählbar |
| 8 | Als Antragsteller:in im nativen Dialog eine weitere Wissensdatenbank anlegen | Toast „Antrag … wurde zur Freigabe eingereicht“ (bzw. Hinweis bei `block`), keine Anlage |
| 9 | Als Approver nativ anlegen | Anlage wie gewohnt |
| 10 | Log prüfen | `AUDIT`-Zeilen für `submitted` und `approved` |
