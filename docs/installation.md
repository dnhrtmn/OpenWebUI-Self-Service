# Installation und Rechtekonzept

## Voraussetzungen

- Open WebUI **0.14.3** (getestet). 0.13.x und 0.14.0 laufen mit 2.1.1 noch, werden aber nicht mehr getestet. Event-Functions gibt es ab 0.10.0.
- `ENABLE_FUNCTIONS` aktiv (Standard)
- Inbox aktiv: `ENABLE_NOTIFICATIONS=True` (Standard), sonst gibt es keine Benachrichtigungen
- PostgreSQL oder SQLite als Open-WebUI-Datenbank. Die Function legt ihre Tabelle selbst an und ergänzt bei Updates fehlende Spalten. Der DB-User braucht dafür `CREATE`- und `ALTER`-Rechte im Schema.
- Im air-gapped Betrieb: `ENABLE_PIP_INSTALL_FRONTMATTER_REQUIREMENTS=False`. Die Function selbst installiert ab 1.0 keine Tools mehr, die Einstellung schützt aber alle anderen Wege, über die Tools in Open WebUI landen.

## Rechtekonzept

### Wissensdatenbanken

| Wer | `workspace.knowledge` | `sharing.knowledge` | Rolle im Ablauf |
|---|---|---|---|
| Standardrechte (alle Nutzer:innen) | aus | aus | stellen Anträge im Portal |
| Gruppe **KB-Pflege** | an | aus | Owner freigegebener Wissensdatenbanken, pflegen Dateien in der nativen Oberfläche |
| Gruppe **KB-Freigabe** (Approver) | an | nach Bedarf | geben frei, dürfen nativ anlegen |
| Admins | immer | immer | dürfen nativ anlegen, genehmigen, wenn `admins_can_approve` an ist |

### Modelle und Skills: Autorengruppen

Eigene Modelle und Skills bauen nur ausgewählte Personen. Dafür je eine Gruppe, z. B. **Modell-Autoren** und **Skill-Autoren**:

| Recht | Standardrechte | Modell-Autoren | Skill-Autoren |
|---|---|---|---|
| `workspace.models` | aus | an | – |
| `workspace.models_import` | aus | nach Bedarf | – |
| `workspace.skills` | aus | – | an |
| `workspace.skills_import` | aus | – | nach Bedarf |
| `sharing.models`, `sharing.public_models` | aus | aus | aus |
| `sharing.skills`, `sharing.public_skills` | aus | aus | aus |

- **Import-Rechte zählen mit:** Open WebUI lässt das Anlegen auch mit `*_import` zu. Für alle anderen müssen sie deshalb aus sein.
- **Chat-Built-ins (0.14):** Das Anlegen von Skills und Modellen im Chat hängt an denselben Rechten, steht also nur den Autor:innen offen.
- **Gruppenhierarchie:** Eine Autorengruppe nie über andere Gruppen hängen, sonst erben alle Mitglieder der Untergruppen die Autorenrechte.
- **Teilen:** Modelle über den Freigabe-Antrag (Approver-Gruppe), Skills über die Skill-Einreichung (Admins). Private Skills werden nur in den eigenen Chats angeboten.

Die Approver-Gruppe braucht für Freigabe-Anträge keine zusätzlichen Rechte. Die Function setzt die Freigabe selbst.

### Tools

| Recht (Standardrechte und alle Gruppen außer Admins) | Einstellung | Grund |
|---|---|---|
| `workspace.tools` | **aus** | Anlegen nur per Einreichung und Admin-Prüfung |
| `workspace.tools_import` | **aus** | Open WebUI lässt das Anlegen auch mit diesem Recht zu |
| `sharing.tools`, `sharing.public_tools` | aus | Nutzer:innen besitzen keine Tools |

Tool- und Skill-Einreichungen prüfen ausschließlich Admins, unabhängig von `approver_group_ids`.

### Konnektoren

Verbindungen zu Tool-Servern (MCP, OpenAPI) legen nur Admins an. An den Rechten ändert sich nichts. Empfehlungen:

- Jeder Verbindung in den Admin-Einstellungen eine **ID** geben. Sie wird Teil des Katalog-Schlüssels (`mcp:<id>`) und der Tool-ID in Modellen.
- Bestehende Gruppenfreigaben bleiben, wie sie sind. Der Self-Service ergänzt nur.
- Konnektoren mit sensiblen Daten in den Katalogangaben auf „keine Anträge“ stellen oder verbergen.
- `ENABLE_PERSISTENT_CONFIG` muss an sein (Standard). Sonst kann die Function keine Freigaben speichern und sperrt Anträge.
- Ab 0.14 braucht, wer ein Modell mit Konnektor speichert, selbst Zugriff auf den Konnektor. Autorengruppen also bei Bedarf freigeben lassen.

### Allgemeine Hinweise

- Rechte addieren sich: Open WebUI kombiniert Standardrechte und alle Gruppen, das großzügigste Recht gewinnt. **Keine Gruppe** außer Admins sollte Sharing-Rechte oder `workspace.tools` haben, sonst lässt sich der Freigabeschritt umgehen.
- Mitglieder einer Untergruppe zählen auch zur übergeordneten Gruppe. KB-Pflege darf deshalb **nicht** unter KB-Freigabe hängen, sonst gelten alle Pflegenden als Approver.
- Ab 0.14 gibt es zusätzlich `access_grants.allow_teams`. Für die Freigabe spielt es keine Rolle, weil die Prüfenden die Zielgruppe festlegen.

### Standardrechte per Umgebungsvariable

```bash
# Wissensdatenbanken
USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ACCESS=False
USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ALLOW_SHARING=False
USER_PERMISSIONS_WORKSPACE_KNOWLEDGE_ALLOW_PUBLIC_SHARING=False
# Modelle und Skills: nur Autorengruppen bauen, niemand teilt nativ
USER_PERMISSIONS_WORKSPACE_MODELS_ACCESS=False
USER_PERMISSIONS_WORKSPACE_MODELS_IMPORT=False
USER_PERMISSIONS_WORKSPACE_MODELS_ALLOW_SHARING=False
USER_PERMISSIONS_WORKSPACE_MODELS_ALLOW_PUBLIC_SHARING=False
USER_PERMISSIONS_WORKSPACE_SKILLS_ACCESS=False
USER_PERMISSIONS_WORKSPACE_SKILLS_IMPORT=False
USER_PERMISSIONS_WORKSPACE_SKILLS_ALLOW_SHARING=False
USER_PERMISSIONS_WORKSPACE_SKILLS_ALLOW_PUBLIC_SHARING=False
# Tools: nur per Einreichung
USER_PERMISSIONS_WORKSPACE_TOOLS_ACCESS=False
USER_PERMISSIONS_WORKSPACE_TOOLS_IMPORT=False
```

Sind die Rechte bereits in der Datenbank gespeichert, gelten die Werte aus dem Admin-Panel (Benutzer → Berechtigungen).

## Schritt für Schritt

### 1. Gruppen anlegen

In der Gruppenverwaltung des Admin-Panels (Berechtigungen der Gruppe):

1. **KB-Freigabe** anlegen, Approver als Mitglieder eintragen, `workspace.knowledge` an.
2. **KB-Pflege** anlegen, ohne Mitglieder, `workspace.knowledge` an, `sharing.knowledge` und `sharing.public_knowledge` aus. Beide Gruppen nebeneinander, nicht ineinander.
3. Bei Bedarf **Modell-Autoren** und **Skill-Autoren** wie oben beschrieben anlegen.
4. Die **IDs** von KB-Freigabe und KB-Pflege notieren. Die Valves erwarten IDs, keine Namen. Abrufbar z. B. als Admin über `GET /api/v1/groups/`.

Für den Kopie-Modus zusätzlich ein Service-Konto anlegen (Admin-Panel → Benutzer, Rolle `user`, z. B. `self-service@…`). Es besitzt die veröffentlichten Modellkopien und braucht keine weiteren Rechte.

### 2. Function einspielen

**Neuinstallation:**

1. Inhalt von `functions/workspace_self_service.py` kopieren.
2. Open WebUI 0.13: *Admin-Panel → Functions → +*. Open WebUI 0.14: *Einstellungen → Functions → +*.
3. Einfügen, speichern. Open WebUI erkennt den Typ „Event“ an der Klasse `Event`.
4. Function **aktivieren**.

**Update von 0.3.x (KB Self-Service):**

1. Die bestehende Function öffnen und ihren Code vollständig durch `functions/workspace_self_service.py` ersetzen. Die ID bleibt gleich, dadurch auch die gespeicherten Valves.
2. Speichern. Beim nächsten Start ergänzt die Function die neuen Tabellenspalten, offene Anträge bleiben erhalten.
3. Der gespeicherte `route_prefix` bleibt (meist `/kb-antrag`). Für den neuen Pfad den Valve auf `/self-service` ändern. `/kb-antrag` leitet dann automatisch weiter.
4. Neue Valves prüfen: `enable_knowledge`, `enable_share`, `share_types`, `enable_tool`, `enable_skill`, `tool_max_kb`, `skill_max_kb`.

### 3. Valves setzen

| Valve | Wert |
|---|---|
| `approver_group_ids` | ID von KB-Freigabe (mehrere kommagetrennt möglich) |
| `maintainer_group_id` | ID von KB-Pflege |
| `guard_mode` | `capture` (nativer Dialog wird zum Antrag) oder `block` (nur Hinweis) |
| `enable_share`, `enable_tool`, `enable_skill` | Antragsarten nach Bedarf ein- oder ausschalten |
| `share_types` | `model` (Skills laufen über die Einreichung) |
| `author_group_ids` | IDs der Modell- und Skill-Autorengruppen (für den Compliance-Check) |
| `policy_exempt_permissions` | leer lassen; nur bewusst freigegebene Rechte aus Open WebUI 0.14.1 eintragen, z. B. `sharing.canvas` |
| `share_drift_action` | `revoke` (Standard) oder `notify` |
| `share_mode` | `copy` (Standard ab 0.8): veröffentlichte Kopie, Original bleibt privat |
| `publisher_user_id` | ID eines Service-Kontos als Owner der Kopien (Schritt 1) |
| `retention_days` | Frist nach Vorgabe von Datenschutz und Revision, 0 = unbegrenzt |
| `recertify_days` | z. B. `90`, 0 = keine Erinnerung |

Alle weiteren Valves sind im [README](../README.md#valves) beschrieben. Für den ersten produktiven Stand empfiehlt die Sicherheitsstrategie `enable_tool` und `enable_skill` aus und `guard_mode` = `block`.

### 4. Replicas neu starten

Beim Aktivieren oder Speichern hängt nur die Replica, die den Klick verarbeitet hat, die Routen sofort ein. Die übrigen holen das beim nächsten Event nach, das sie verarbeiten (z. B. ein Login). Damit Portal und Guard sofort überall greifen: **alle Replicas einmal neu starten** (Rolling Restart genügt). Danach steht im Log jeder Replica:

```
self-service bereit unter /self-service (guard=True/capture, arten=knowledge,share,tool,skill)
```

Danach Zuständigkeiten im Reiter „Betrieb“ setzen, falls Fachbereiche selbst entscheiden sollen (Zielgruppe → Approver-Gruppe, Konnektor → Datenverantwortliche).

Danach den Healthcheck einrichten (Quadlet und Load Balancer), siehe [sicherheit.md](sicherheit.md#health-endpunkt-und-readiness). Prüfen: `curl -s http://<replica>:8080/self-service/api/health` liefert JSON mit `"status": "ok"`.

### 5. Abnahmetest

**Wissensdatenbank**

| # | Schritt | Erwartung |
|---|---|---|
| 1 | Als normale:r Nutzer:in das Portal öffnen | Reiter für die aktiven Antragsarten und „Meine Anträge“, kein „Zu prüfen“ |
| 2 | Wissensdatenbank mit einer eigenen Gruppe beantragen | Status „offen“, Approver erhalten eine Inbox-Nachricht |
| 3 | Als Approver „Zu prüfen“ öffnen und freigeben | Status „freigegeben“, Inbox-Nachricht mit Link an die antragstellende Person |
| 4 | Als Antragsteller:in den Link öffnen | Wissensdatenbank öffnet sich, Dateien lassen sich hochladen |
| 5 | Als Antragsteller:in im nativen Dialog eine weitere Wissensdatenbank anlegen | Toast „Antrag … wurde zur Freigabe eingereicht“ (bzw. Hinweis bei `block`), keine Anlage |

**Freigabe Modell**

| # | Schritt | Erwartung |
|---|---|---|
| 6 | Als Mitglied von Modell-Autoren im Workspace ein Modell anlegen und versuchen, es zu teilen | Teilen nicht möglich (Sharing-Recht fehlt) |
| 7 | Im Portal „Modell freigeben“: Modell und eine Gruppe wählen, beantragen | „Aktuell freigegeben für: niemanden (privat)“, Antrag offen |
| 8 | Als Approver freigeben | Mitglieder der Gruppe sehen das Modell in der Modellauswahl |

**Tool**

| # | Schritt | Erwartung |
|---|---|---|
| 9 | Als Nutzer:in im Portal Tool-Code einfügen, „Code prüfen“ | Funktionen, Imports und Hinweise werden angezeigt |
| 10 | Einreichen | Alle Admins erhalten eine Inbox-Nachricht |
| 11 | Als Approver ohne Admin-Rolle „Zu prüfen“ öffnen | Tool-Einreichung erscheint nicht |
| 12 | Als Admin Code ansehen und annehmen | Status „angenommen“, unter Workspace → Tools gibt es kein neues Tool (ab 1.0), Antragsteller:in erhält eine Inbox-Nachricht |
| 13 | Log prüfen | `AUDIT`-Zeilen mit `kind` für `submitted` und `approved` |

**Skill**

| # | Schritt | Erwartung |
|---|---|---|
| 14 | Als normale:r Nutzer:in den Workspace öffnen | kein Bereich Skills, im Chat kein „Skill erstellen“ |
| 15 | Als Mitglied von Skill-Autoren einen Skill mit Skript anlegen | Skill ist privat und wird nur in eigenen Chats angeboten |
| 16 | Im Portal „Skill einreichen“: Quelle „eigener Skill“, Zielgruppe wählen, „Inhalt prüfen“ | ID und Name vorbelegt, Dateien und Hinweise (z. B. Skript) werden angezeigt |
| 17 | Einreichen und als Admin freigeben | Neuer Skill mit Admin als Owner, Mitglieder der Zielgruppe bekommen ihn im Chat angeboten |
| 18 | Original-Skill ändern | Veröffentlichte Fassung bleibt unverändert |

**Konnektoren**

| # | Schritt | Erwartung |
|---|---|---|
| 19 | Als normale:r Nutzer:in den Reiter „Konnektoren“ öffnen | Alle aktiven Verbindungen mit Anmeldeart, Zugriff, Status und Modellen. Keine URLs, keine Schlüssel. |
| 20 | Als Admin Katalogangaben eines Konnektors pflegen (Anbindung, Verantwortlich, Datenklasse) | Angaben erscheinen bei Nutzer:innen |
| 21 | Als Nutzer:in ohne Zugriff „Zugriff beantragen“ → „für mich“ | Status „Antrag offen“, alle Admins erhalten eine Inbox-Nachricht |
| 22 | Als Admin in „Zu prüfen“ freigeben | Admin-Einstellungen → Verbindungen: Person steht in den Zugriffsrechten der Verbindung |
| 23 | Als Antragsteller:in einen Chat öffnen | Konnektor ist im Werkzeug-Menü wählbar bzw. im Modell aktiv, ohne Neustart, auf allen Replicas |
| 24 | Antrag für eine eigene Gruppe stellen und freigeben | Gruppe steht in den Zugriffsrechten, andere Felder der Verbindung (Key, Header) unverändert |

**Härtung (ab 0.7)**

| # | Schritt | Erwartung |
|---|---|---|
| 25 | `/self-service/api/health` ohne Anmeldung abrufen | `"status": "ok"`, `"guard": "active"`, `code_sha256` passt zum Repository (`sha256sum functions/workspace_self_service.py`) |
| 26 | Function deaktivieren, als Nutzer:in nativ eine Wissensdatenbank anlegen | abgelehnt („derzeit gesperrt“), Health meldet `function_inactive`; danach wieder aktivieren |
| 27 | Antrag mit Gruppe stellen, Person aus der Gruppe entfernen, freigeben | `409` „nicht mehr Mitglied“; nach Abwählen der Gruppe in der Prüfkarte klappt die Freigabe |
| 28 | Als Approver beim Freigeben per API eine zusätzliche Gruppe setzen | `403` „nur einschränken“ |
| 29 | Freigegebenes Modell im Workspace ändern (z. B. Systemprompt) | spätestens nach einer Stunde Status „entzogen“, Gruppe hat keinen Zugriff mehr, Inbox an Owner und Approver |
| 30 | Einer Gruppe testweise `workspace.tools` geben, im Reiter „Betrieb“ „Rechte jetzt prüfen“ | Abweichung gelistet, Health-Warnung `policy_violations`, Inbox an Admins; danach zurücksetzen |
| 31 | Tool freigeben ohne Haken „geprüft“ | Freigabe abgelehnt mit Hinweis |

**Phase 2 (ab 0.8)**

| # | Schritt | Erwartung |
|---|---|---|
| 32 | Modell-Autor:in beantragt die Freigabe eines eigenen Modells, Approver gibt frei | Kopie `<ID>-freigabe` mit Owner Service-Konto, Zielgruppe sieht nur die Kopie, Original bleibt privat |
| 33 | Original ändern (Systemprompt), neuen Antrag stellen, in der Prüfkarte „Änderungen …“ öffnen | Diff zeigt alten und neuen Systemprompt; nach Freigabe Version 2, Modell-Historie der Kopie zeigt „Self-Service: Version 2“ |
| 34 | Zielgruppe einem Fachbereich zuordnen, Antrag mit dieser Zielgruppe stellen | Inbox an den Fachbereich; zentrale Approver erhalten `403`, Fachbereich gibt frei |
| 35 | Konnektor Datenverantwortlichen zuordnen, Zugriff beantragen und freigeben, dann im Reiter „Rezertifizierung“ entziehen | Grant verschwindet aus der Verbindung, Antragsteller:in erhält Inbox |
| 36 | Integrationstest gegen die Testumgebung ([integrationstests.md](integrationstests.md)) | alle Prüfungen bestanden |

### 6. Version 2 einrichten (optional)

Ab 2.0 kommen der Katalog „Plugins“, ein Eintrag in der Seitenleiste und Hinweise im Chat dazu. Alles ist optional; ohne die Einstellungen unten sehen Nutzer:innen davon nichts.

- **Katalog „Plugins“:** Valve `catalog_provider_group_ids` auf die Gruppe des AI-Teams setzen, Einträge im Reiter „Katalog pflegen“ anlegen ([betrieb.md](betrieb.md#katalog-plugins-ab-20)).
- **Seitenleiste:** Valve `sidebar_enabled` an. Braucht ein beschreibbares `STATIC_DIR` ([betrieb.md](betrieb.md#seitenleiste-plugins-ab-20)).
- **Konnektor-Hinweis im Chat:** Filter `functions/connector_hint_filter.py` einspielen, Valve `chat_links` an ([chat-hinweis.md](chat-hinweis.md)).
- **Plugin Discovery im Chat:** Tool `workspace_tools/plugin_discovery.py` einspielen ([discovery.md](discovery.md#einrichtung)).
