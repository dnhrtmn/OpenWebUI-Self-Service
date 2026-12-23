# Entwicklung

Ab 0.9 liegt der Quellcode in Modulen unter `src/wss/` (Python) und `ui/` (Portalseite). `tools/build.py` fügt daraus die eine Datei zusammen, die in Open WebUI eingespielt wird: `functions/workspace_self_service.py`. Am Betrieb ändert sich nichts. Admins spielen weiterhin genau diese eine Datei ein.

## Warum gebaut wird

Open WebUI speichert eine Function als eine einzige Datei in der Datenbank und führt sie mit `exec` als ein Modul aus (`utils/plugin.py`, `load_function_module_by_id`). Importe aus Nachbardateien sind dort nicht möglich, nur Pakete, die im Image installiert sind. Der Code als Paket im Image hätte echte Module, aber jedes Update bräuchte ein neues Image und einen Neustart. Mit `OFFLINE_MODE` installiert Open WebUI auch keine `requirements` aus dem Frontmatter.

Deshalb gilt:

- **Quellen** sind in überschaubare Module geteilt, mit expliziten Importen, die IDE und Linter auswerten können.
- **Ausgeliefert** wird eine reproduzierbar gebaute Datei mit einem gemeinsamen Namensraum.

```
src/wss/__init__.py      Kopf der Function: Frontmatter (title, version, …) und Überblick
src/wss/**/*.py          Python-Module, siehe unten
ui/index.html            Rahmen der Portalseite
ui/style.css, ui/app.js  Styles und Skript, werden inline eingesetzt (CSP-Nonce, air-gapped)
ui/loader.js             Eintrag in der Seitenleiste (ab 2.0), wird zur Konstante _LOADER_JS
tools/build.py           Build, Prüfregeln, Zuordnung von Bundle-Zeilen
tools/compare_ast.py     Vergleich zweier Fassungen auf Syntaxbaum-Ebene (für Reviews)
functions/…service.py    gebaut, eingecheckt, wird eingespielt
```

## Ablauf

```bash
# 1. Quellen unter src/wss/ oder ui/ ändern
# 2. Bundle bauen
python tools/build.py
# 3. Prüfen: alles, was auch die CI prüft
tools/check.sh                              # Build-Regeln, Build-Tests, SQL-Schema, Smoke-Test Open WebUI 0.14.3
# 4. Quellen und Bundle gemeinsam committen
```

Testziel ist ab 2.1.1 nur noch Open WebUI 0.14.3. `tools/check.sh` nimmt `python3` für alles, eine andere Umgebung mit `PY=… tools/check.sh`. Smoke-Test und SQL-Schema brauchen `tests/requirements.txt` (FastAPI 0.163.2 und Pydantic 2.13.4 wie Open WebUI 0.14.3). Einzeln: `python tools/build.py --check`, `python tests/test_build.py`, `python tests/smoke_test.py`.

## CI

`.github/workflows/ci.yml` führt bei jedem Push und Pull Request dieselben Schritte aus: Build und Build-Regeln, dann SQL-Schema und Smoke-Test für Open WebUI 0.14.3. Für eine interne CI (GitLab, Jenkins) genügt ein Job, der `tools/check.sh` aufruft. Die Integrationstests unter `tests/integration/` brauchen echte Instanzen und laufen bei Releases und Open-WebUI-Upgrades, nicht bei jedem Commit.

`python tools/build.py --check` ist rot, wenn das Bundle nicht zu den Quellen passt oder eine Regel verletzt ist. Ist `node` installiert, prüft er zusätzlich die Syntax von `ui/app.js` und `ui/loader.js`. Das Build-Skript braucht nur Python 3.11 oder neuer, keine Pakete.

Das Bundle wird eingecheckt. Admins brauchen dadurch keinen Build-Schritt, und `code_sha256` im Health-Endpunkt lässt sich direkt mit `sha256sum functions/workspace_self_service.py` vergleichen.

## Module

Reihenfolge wie im Bundle (`MODULES` in `tools/build.py`):

| Modul | Inhalt |
|---|---|
| `core.py` | Konstanten, Labels, Zustand je Replica (`_STATE`, `_RATE`) |
| `db.py` | Tabellen, Migration, atomare Zustandswechsel (`_insert_checked`, `_transition`) |
| `settings.py` | Valves lesen, Routen-Präfix prüfen, Antragsarten an oder aus |
| `sidebar.py` | Block in `static/loader.js` schreiben und entfernen (Seitenleiste „Plugins“, ab 2.0) |
| `access.py` | Rollen, Zuständigkeiten, Zielgruppen, Hilfen für `access_grants` |
| `security.py` | Herkunftsprüfung für schreibende Aufrufe, Audit-Log, Inhalts-Hashes, Rate-Limit |
| `items.py` | eigene Modelle und Skills der Antragsteller:innen |
| `connectors.py` | Konnektoren aus `tool_server.connections`, Katalog ohne Geheimnisse |
| `catalog.py` | Katalog „Plugins“ (ab 2.0): Einträge, Sichtbarkeit, Pflegerechte, aufnehmbare Objekte, Stand je Person |
| `analysis/tool.py`, `analysis/skill.py`, `analysis/run.py` | statische Prüfung von Tools und Skills, Ausführung im Thread-Pool mit Zeitlimit |
| `notify.py` | Open-WebUI-Inbox |
| `submit.py` | Anträge anlegen: Limits, Konflikte, Benachrichtigung |
| `rich_ui.py` | Karten im Chat (ab 2.1.0): eine Gestaltung, escaped, feste Ziele |
| `chat.py` | Self-Service im Chat: Erkennung, Discovery, Konnektoren, Anträge, Schnittstelle `app.state.wss_chat` für Filter, Tool und Action |
| `fingerprint.py` | Fingerabdruck für die Drift-Erkennung |
| `kinds/knowledge.py`, `share.py`, `tool.py`, `skill.py`, `connector.py`, `access.py` | Fachlogik je Antragsart, aufgerufen über `HANDLERS` (`access`: Lesezugriff auf einen Katalogeintrag, ab 2.0) |
| `approval.py` | Freigeben und Ablehnen, Prüfung zum Freigabezeitpunkt |
| `recert.py` | Rezertifizierung von Konnektor-Zugriffen |
| `ops/recovery.py`, `drift.py`, `policy.py`, `archived.py`, `retention.py`, `maintenance.py`, `health.py` | Betrieb (`archived.py` ab 2.1.1: offene Anträge archivierter Konten) |
| `web/schemas.py`, `web/common.py` | Request-Bodies, gemeinsame Hilfen der Routen |
| `web/page.py`, `api_portal.py`, `api_requests.py`, `api_admin.py`, `api_recert.py`, `api_catalog.py`, `guard.py` | Routengruppen (`_routes_*`) |
| `web/mount.py` | Routen einhängen (Prune-Muster), Selbsttest des Guards |
| `event.py` | Event-Function, Valves, Reaktion auf Events |

Die Routengruppen werden nacheinander registriert. Ihre Reihenfolge spielt keine Rolle, solange kein eigener Pfad einen anderen mit derselben Methode treffen kann. Das prüft der Smoke-Test („Eigene Routen überschneiden sich nicht“).

## Regeln

Im Bundle teilen sich alle Module einen Namensraum. Die Quellen sollen trotzdem so lesbar sein, als wären es echte Module. Deshalb prüft `tools/build.py` vor jedem Build:

1. **Jedes Modul importiert, was es benutzt.** Namen aus anderen Quellmodulen kommen über `from ..db import _get`, externe Namen über normale Importe. Fehlt ein Import, nennt die Meldung das Modul, in dem der Name definiert ist. Unbenutzte Importe sind Fehler.
2. **Jeder Name wird nur in einem Modul definiert.** Zwei gleichnamige Funktionen würden sich im Bundle gegenseitig überschreiben.
3. **Relative Importe nur als `from .modul import name`** auf Modulebene, ohne `as`. Modulobjekte wie `from . import db` gibt es im Bundle nicht.
4. **Zustand als veränderliches Objekt halten** (`_STATE["x"] = …`, `_STATE.update(…)`). `global` nur für Namen des eigenen Moduls: In den Quellen sähe eine Neubindung lokal aus, im Bundle träfe sie alle Module.
5. **Neue Dateien in `MODULES` eintragen.** Die Reihenfolge zählt nur für Code, der beim Laden läuft: Konstanten, Tabellen, `HANDLERS`, Pydantic-Klassen, Valves. Funktionen lösen Namen erst beim Aufruf auf.
6. **Unterpaket-`__init__.py` enthalten nur einen Docstring**, `src/wss/__init__.py` nur den Kopf. `version` im Kopf muss zu `VERSION` in `core.py` passen.
7. **Die Seite hat genau ein `<style>` und ein `<script>`**, denn `_render_page` setzt die CSP-Nonce nur am ersten. Externe Ressourcen gibt es nicht.
8. **Keine Zeichenfolgen `from utils`, `from apps`, `from main`, `from config`**, auch nicht in Kommentaren oder Texten. Open WebUI ersetzt sie beim Laden im ganzen Code (`upgrade_source`).

Importe von Open WebUI stehen direkt im Modul, seit 2.1.1 gibt es nur noch eine unterstützte Version. `try/except` umschließt nur, worauf die Function verzichten kann (z. B. `frontmatter`, `DEFAULT_USER_PERMISSIONS`).

## Fehlersuche: vom Traceback zur Quelle

Open WebUI führt den Code mit `exec` aus. Tracebacks zeigen deshalb Zeilen des Bundles, zum Beispiel `File "<string>", line 1563, in _do_share`. Funktionsnamen sind eindeutig, die Zeile übersetzt der Build:

```bash
python tools/build.py --where 1563
# src/wss/kinds/share.py:125 in _do_share
```

Für Fehler in der Browser-Konsole gibt `--page-line` die Zeile der ausgelieferten Seite an:

```bash
python tools/build.py --page-line 109
# ui/app.js:2
```

Die Zuordnung ist exakt, weil der Build keine Zeilen innerhalb eines Moduls hinzufügt oder entfernt. Relative Importe und doppelte Importe werden nur auskommentiert, Docstrings zu Kommentaren.

## Review

Reviews lesen die Quellen unter `src/wss/` und `ui/`. Dass das Bundle genau aus diesen Quellen entsteht, belegt `python tools/build.py --check`. Für Umbauten zeigt `tools/compare_ast.py`, was sich im Verhalten geändert haben kann:

```bash
git show main:functions/workspace_self_service.py > /tmp/alt.py
python tools/compare_ast.py /tmp/alt.py functions/workspace_self_service.py
```

Verschobener Code taucht dort nicht auf, weil Kommentare, Leerzeilen und Positionen nicht zählen. Beim Umbau auf 0.9 blieben bis auf `_mount`, `VERSION` und den Kopf alle 252 Funktionen, Klassen, Konstanten und Importe gleich. Neu waren nur die sechs Routengruppen, entfallen ist ein unbenutzter Import.
