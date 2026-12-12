"""Erzeugt sql/postgresql/schema.sql aus den Tabellendefinitionen der Function.

    PYTHONPATH=tests/stubs python sql/generate_schema.py            # schreibt die Datei
    PYTHONPATH=tests/stubs python sql/generate_schema.py --check    # prüft, ob sie aktuell ist (Smoke-Test)
"""
import importlib.util
import os
import sys

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "sql", "postgresql", "schema.sql")


def render() -> str:
    spec = importlib.util.spec_from_file_location("wss", os.path.join(ROOT, "functions", "workspace_self_service.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    d = postgresql.dialect()
    out = [
        f"-- Workspace Self-Service {m.VERSION}: Tabellen und Indizes für PostgreSQL.",
        "-- Erzeugt mit sql/generate_schema.py, nicht von Hand ändern.",
        "-- Idempotent: kann bei jedem Update erneut eingespielt werden.",
        "-- Bei gesetztem DATABASE_SCHEMA vorher: SET search_path TO <schema>;",
        "",
        "BEGIN;",
        "",
    ]
    md = type(m._META)()
    tables = [t.to_metadata(md, schema=None) for t in m._META.sorted_tables]  # ohne Schema-Präfix
    for t in tables:
        ddl = str(CreateTable(t, if_not_exists=True).compile(dialect=d)).strip()
        out += [ddl + ";", ""]
    out.append("-- Upgrade von Versionen vor 0.4")
    for col, typ in m._ADDED_COLUMNS.items():
        out.append(f'ALTER TABLE {m.T.name} ADD COLUMN IF NOT EXISTS "{col}" {typ};')
    out += ["", "-- Indizes, darunter die partiellen Unique-Indizes auf offene Anträge (ab 0.7)"]
    for t in tables:
        for idx in sorted(t.indexes, key=lambda i: i.name):
            out.append(str(CreateIndex(idx, if_not_exists=True).compile(
                dialect=d, compile_kwargs={"literal_binds": True})) + ";")
    out += ["", "COMMIT;", ""]
    return "\n".join(out)


if __name__ == "__main__":
    sql = render()
    if "--check" in sys.argv:
        current = open(OUT, encoding="utf-8").read() if os.path.exists(OUT) else ""
        print("aktuell" if current == sql else "VERALTET")
        sys.exit(0 if current == sql else 1)
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    open(OUT, "w", encoding="utf-8").write(sql)
    print("geschrieben:", OUT)
