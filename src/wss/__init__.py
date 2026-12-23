"""
title: Workspace Self-Service – Anträge & Freigaben
author: dnhrtmn
version: 2.1.1
required_open_webui_version: 0.14.3
description: Self-Service-Portal mit Freigabeschritt für Wissensdatenbanken, das Teilen eigener Modelle, die Einreichung von Tools und Skills mit Prüfung durch Admins, einen Konnektor-Katalog mit Zugriffsanträgen und ab 2.0 einen Katalog geprüfter Inhalte („Plugins“) mit Eintrag in der Seitenleiste und Karten im Chat (mit Filter und Tool). Event-Function nach dem Prune-Muster (Classic298), nur Open WebUI, keine externen Dienste.
"""

# ---------------------------------------------------------------------------
# Diese Datei wird gebaut. Quellen: src/wss/ und ui/ im Repository OpenWebUI-Self-Service,
# Build: python tools/build.py. Bitte dort ändern, nicht hier (docs/entwicklung.md).
# Eine Bundle-Zeile aus einem Traceback ordnet python tools/build.py --where <zeile> zu.
#
# Antragsarten
#   knowledge  Neue Wissensdatenbank. Anlage nach Freigabe, Owner = Antragsteller:in.
#              Guard auf POST /api/v1/knowledge/create.
#   share      Eigenes Modell mit Gruppen/Teams teilen (Objekttypen per Valve
#              share_types, Standard nur Modelle).
#              Voraussetzung: sharing.models für Nutzer:innen aus.
#   tool       Tool-Code einreichen. Nur Admins prüfen und nehmen an; ab 1.0 wird
#              nichts installiert, das AI-Team setzt das Tool selbst um.
#   skill      Skill einreichen (eigener Skill oder SKILL.md). Nur Admins prüfen
#              und geben frei, Owner wird die freigebende Admin-Person. Skills werden in
#              Chats automatisch angeboten und können Ausführungswerkzeuge anleiten.
#   connector  Zugriff auf einen bestehenden Konnektor (MCP- oder OpenAPI-Tool-Server)
#              beantragen, für sich oder eigene Gruppen. Freigabe ergänzt die
#              access_grants der Verbindung in tool_server.connections.
#   access     Ab 2.0: Lesezugriff auf einen Katalogeintrag (Modell, Skill, Prompt-Vorlage,
#              Wissensdatenbank, Tool), für sich oder eigene Gruppen und Teams. Entscheidet
#              die Anbietergruppe des Eintrags. Konnektoren laufen weiter als connector.
#
# Dazu ein Konnektor-Katalog: alle Verbindungen mit Status je Person, Modellen, in
# denen sie hinterlegt sind, und Katalogangaben der Admins (eigene Tabelle).
#
# Härtung ab 0.7 (docs/sicherheit.md): Guard fail-closed, Health-Endpunkt, Prüfung zum
# Freigabezeitpunkt, atomare Anträge, Grants einzeln, Recovery, Drift-Erkennung für
# geteilte Modelle und Konnektoren, Compliance-Check der Open-WebUI-Rechte.
#
# Ab 0.8 (Phase 2): versionierte Modellfreigaben (veröffentlichte Kopie), Zuständigkeiten
# je Zielgruppe und Konnektor, Rezertifizierung von Konnektor-Zugriffen, Aufbewahrungsfristen,
# trennbare Datenbankmigrationen (sql/).
#
# Ab 2.0: Katalog „Plugins“ (eigene Tabelle) mit Suche, Details und Hinzufügen, gepflegt
# von Admins und der Anbietergruppe; Eintrag in der Seitenleiste über static/loader.js.
# Ab 2.0.0-phase1.2: Konnektor-Hinweis im Chat. Filter und Action liegen als eigene Functions unter
# functions/ (connector_hint_filter.py, connector_request_action.py) und nutzen app.state.wss_chat.
# Ab 2.1.0: Plugin Discovery. Das Tool workspace_tools/plugin_discovery.py zeigt Katalog, eigene Konnektoren
# und Anträge als Karte; der Filter schlägt passende Katalogeinträge vor.
#
# Aufbau (src/wss/, Reihenfolge im Bundle)
#   core.py         Konstanten, Labels, Zustand je Replica
#   db.py           Tabellen, Migration, atomare Zustandswechsel
#   settings.py     Valves, Präfix, Antragsarten an/aus
#   sidebar.py      Block in static/loader.js: Seitenleiste und Links aus Karten (ab 2.0)
#   access.py       Rollen, Zuständigkeiten, Zielgruppen, Grants
#   security.py     Herkunftsprüfung, Audit, Hashes, Rate-Limit
#   items.py        eigene Modelle und Skills
#   connectors.py   Konnektoren und Katalog
#   catalog.py      Katalog „Plugins“: Einträge, Sichtbarkeit, Pflegerechte (ab 2.0)
#   analysis/       statische Prüfung von Tools und Skills (ohne Ausführung)
#   notify.py       Open-WebUI-Inbox
#   submit.py       Anträge anlegen
#   rich_ui.py      Karten im Chat: eine Gestaltung für Hinweis, Discovery, Konnektoren, Anträge (ab 2.1.0)
#   chat.py         Self-Service im Chat: Schnittstelle app.state.wss_chat für Filter, Tool und Action
#   fingerprint.py  Fingerabdruck für die Drift-Erkennung
#   kinds/          Fachlogik je Antragsart
#   approval.py     Freigeben und Ablehnen
#   recert.py       Rezertifizierung von Konnektor-Zugriffen
#   ops/            Recovery, Drift, Compliance, archivierte Konten, Aufbewahrung, Hintergrund-Task, Health
#   web/            Seite, JSON-API, Guard, Einhängen der Routen
#   event.py        Event-Function
#   ui/             Portal-Seite (index.html, style.css, app.js), Seitenleiste (loader.js)
#
# Mit Integrationstests gegen Open WebUI 0.14.3 geprüft (tests/integration/), Mindestversion ab 2.1.1.
# Dokumentation: docs/ im Repository OpenWebUI-Self-Service.
# ---------------------------------------------------------------------------
