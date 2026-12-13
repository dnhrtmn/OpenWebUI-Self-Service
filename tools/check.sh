#!/usr/bin/env bash
# Prüfungen für jeden Commit, lokal und in jeder CI gleich (GitHub Actions: .github/workflows/ci.yml).
#
#   tools/check.sh                       alles mit python3
#   PY013=.venv13/bin/python PY014=.venv14/bin/python tools/check.sh
#
# Build und Build-Regeln brauchen nur Python 3.11+. Smoke-Tests und SQL-Schema brauchen
# tests/requirements.txt, je Profil mit der passenden FastAPI-Version:
#   Profil 0.13: fastapi==0.136.3   Profil 0.14: fastapi==0.163.2
# Integrationstests (tests/integration/) laufen bei Releases und Open-WebUI-Upgrades, nicht hier.
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-python3}
PY013=${PY013:-$PY}
PY014=${PY014:-$PY}

step() { printf '\n== %s\n' "$*"; }
step "Bundle aktuell und Build-Regeln";       "$PY" tools/build.py --check
step "Tests des Build-Skripts";                "$PY" tests/test_build.py
step "SQL-Schema aktuell";                     PYTHONPATH=tests/stubs "$PY013" sql/generate_schema.py --check
step "Smoke-Test Profil 0.13";                 "$PY013" tests/smoke_test.py --profile 0.13
step "Smoke-Test Profil 0.14";                 "$PY014" tests/smoke_test.py --profile 0.14
printf '\nAlle Prüfungen bestanden.\n'
