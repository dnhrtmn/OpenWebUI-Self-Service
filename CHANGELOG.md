# Changelog

## 0.3.1 – 2026-12-11

- Guard lässt Admins immer zum nativen Endpunkt durch, auch wenn `admins_can_approve` aus ist.
- Dokumentation und Smoke-Tests (Profile 0.13 und 0.14) ins Repository aufgenommen.

## 0.3.0 – 2026-12-11

- Webhook entfernt: Die Function nutzt ausschließlich Open WebUI, Benachrichtigungen laufen über die Inbox.
- Valves `webhook_url` und `webhook_auth_header` entfallen.

## 0.2.0 – 2026-12-11

- Kompatibel mit Open WebUI 0.14.0.
- Teams als Zielgruppe (Access-Grant-Typ `team`), automatisch aktiv, wenn das Modul vorhanden ist.
- Tabellenspalte `group_ids` durch `audience` ersetzt (Gruppen und Teams).
- Upgrade-Selbsttest durchsucht auch gekapselte Router neuerer FastAPI-Versionen.

## 0.1.0 – 2026-12-11

- Erste Version: Antragsseite `/kb-antrag`, Freigabe durch Approver-Gruppe, Vier-Augen-Prinzip, Guard für `POST /api/v1/knowledge/create`, Inbox-Benachrichtigung, Audit-Log, atomare Statuswechsel.
