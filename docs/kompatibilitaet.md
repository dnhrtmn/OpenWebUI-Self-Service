# Kompatibilität

Geprüft gegen den Quellcode der Tags `v0.13.0` und `v0.14.0` von Open WebUI.

## Unterschiede 0.13 / 0.14

| Thema | 0.13.0 | 0.14.0 | Folge für die Function |
|---|---|---|---|
| Event beim Aktivieren | `function.enable_started` | `function.enabling` | beide werden behandelt |
| Event beim Deaktivieren | `function.disable_started` | `function.disabling` | beide werden behandelt |
| Teams | gibt es nicht | neuer Access-Grant-Typ `team` (`ENABLE_TEAMS`) | Teams werden automatisch als Zielgruppe angeboten, wenn das Modul vorhanden ist |
| FastAPI | 0.136.3 | 0.163.2, eingebundene Router werden gekapselt (`_IncludedRouter`) | Routensuche durchläuft auch gekapselte Router |
| Ort der Functions im UI | Admin-Panel → Functions | Einstellungen → Functions | nur Installationsanleitung |
| `POST /api/v1/knowledge/create` | unverändert | unverändert | Guard funktioniert in beiden |
| eigene Event-Namen in `publish_event` | abgelehnt | abgelehnt | Benachrichtigung über die Inbox |

Unverändert in beiden Versionen und von der Function genutzt: `Knowledges.insert_new_knowledge`, `KnowledgeForm`, `embed_knowledge_base_metadata`, `insert_notifications` mit `system.announcement`, `get_current_user`, `get_verified_user`, `bearer_security`, Gruppen- und Function-Modelle, `get_async_db_context`, `engine`, `DATABASE_SCHEMA`, die Parameter des Event-Aufrufs (`__app__`, `__id__`, `__event_name__`) und der Modulname `function_<id>`.

## Genutzte interne Schnittstellen

| Modul | Verwendet |
|---|---|
| `open_webui.env` | `DATABASE_SCHEMA` |
| `open_webui.events` | `EVENTS.KNOWLEDGE_CREATED`, `publish_event` |
| `open_webui.internal.db` | `get_async_db_context`, `engine` |
| `open_webui.models.functions` | `Functions.get_function_by_id`, `Functions.get_function_valves_by_id` |
| `open_webui.models.groups` | `Groups.get_groups_by_member_id`, `get_group_user_ids_by_id`, `get_all_groups`, `add_users_to_group` |
| `open_webui.models.knowledge` | `KnowledgeForm`, `Knowledges.insert_new_knowledge` |
| `open_webui.models.notifications` | `insert_notifications`, `emit_changes` |
| `open_webui.models.teams` (ab 0.14, optional) | `Teams.get_teams_by_member_id`, `Teams.get_all_teams` |
| `open_webui.models.users` | `Users.get_user_by_id` |
| `open_webui.routers.knowledge` | `create_new_knowledge` (Guard), `embed_knowledge_base_metadata` |
| `open_webui.utils.auth` | `bearer_security`, `get_current_user`, `get_verified_user` |

## Upgrade-Checkliste

Vor jedem Upgrade von Open WebUI:

1. **Create-Endpunkt:** Heißt er noch `POST /api/v1/knowledge/create`, und ist er weiterhin der einzige Weg für Nicht-Admins, eine Wissensdatenbank anzulegen? (`grep -rn "insert_new_knowledge" backend/open_webui`)
2. **Berechtigung:** Gibt es inzwischen eine eigene „Anlegen“-Berechtigung? Dann lässt sich der Guard eventuell durch Bordmittel ersetzen.
3. **Signaturen:** Die Schnittstellen aus der Tabelle oben auf geänderte Parameter prüfen.
4. **Event-Namen:** Katalog in `backend/open_webui/events.py` auf Umbenennungen prüfen (`function.*`, `system.startup.completed`).
5. **FastAPI-Version:** In `pyproject.toml` nachsehen und den Smoke-Test mit genau dieser Version ausführen.
6. **Frontend:** Fehlermeldung von `createNewKnowledge` wird weiterhin als Toast angezeigt (`KnowledgeEditor.svelte`)?
7. **Dev-System:** Upgrade einspielen, Log auf `bereit unter` und auf die Warnung `Core-Handler create_new_knowledge nicht gefunden` prüfen, Abnahmetest aus [installation.md](installation.md#5-abnahmetest) durchführen.
