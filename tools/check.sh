#!/usr/bin/env bash
# Prüfungen für jeden Commit, lokal und in jeder CI gleich (GitHub Actions: .github/workflows/ci.yml).
#
#   tools/check.sh                       alles mit python3
#   PY=.venv/bin/python tools/check.sh
#
# Testziel ab 2.1.1: nur Open WebUI 0.14.3. Build und Build-Regeln brauchen nur Python 3.11+.
# Smoke-Test und SQL-Schema brauchen tests/requirements.txt (FastAPI 0.163.2 wie Open WebUI 0.14.3).
# Integrationstests (tests/integration/) laufen bei Releases und Open-WebUI-Upgrades, nicht hier.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-python3}

step() { printf '\n== %s\n' "$*"; }
step "Bundle aktuell und Build-Regeln";       "$PY" tools/build.py --check
step "Tests des Build-Skripts";                "$PY" tests/test_build.py
step "SQL-Schema aktuell";                     PYTHONPATH=tests/stubs "$PY" sql/generate_schema.py --check
step "Smoke-Test Open WebUI 0.14.3";           "$PY" tests/smoke_test.py
printf '\nAlle Prüfungen bestanden.\n'
