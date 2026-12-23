#!/usr/bin/env python3
"""Baut die ausgelieferte Event Function aus den Quellen unter src/ und ui/.

    python tools/build.py              Bundle schreiben: functions/workspace_self_service.py
    python tools/build.py --check      Quellen prüfen und vergleichen, ob das Bundle aktuell ist
    python tools/build.py --where 1423 Zeile des Bundles (z. B. aus einem Traceback) -> Quelldatei
    python tools/build.py --page-line 9 Zeile der ausgelieferten Seite (Browser-Konsole) -> ui/

Open WebUI speichert eine Function als eine Datei und führt sie als ein Modul aus. Andere
Dateien kann sie nicht importieren. Deshalb liegen die Quellen als Paket unter src/wss/ und
die Seite unter ui/, und dieses Skript fügt sie in fester Reihenfolge (MODULES) zu einer Datei
mit einem gemeinsamen Namensraum zusammen:

- relative Importe ("from .db import _get") werden auskommentiert, sie dienen IDE und Prüfung,
- wörtlich doppelte externe Importe werden auskommentiert,
- Modul-Docstrings werden zu Kommentaren,
- jede Quellzeile bleibt eine Zeile, damit --where exakt zurückrechnen kann,
- ui/index.html mit ui/style.css und ui/app.js wird zur Konstante _PAGE_HTML,
- ui/loader.js (Eintrag in der Seitenleiste, ab 2.0) zur Konstante _LOADER_JS.

--check setzt Regeln durch, ohne die das Bundle anders liefe, als die Quellen aussehen:

1. Jeder Name, den ein Modul global verwendet, ist dort definiert, extern importiert oder per
   "from .modul import name" aus einem anderen Quellmodul geholt.
2. Ein Name wird nur in einem Modul definiert (ein Namensraum im Bundle).
3. Relative Importe nur als "from .x import name" auf Modulebene, und der Name ist im Zielmodul
   definiert. Unbenutzte Importe sind Fehler. "global" nur für Namen des eigenen Moduls.
4. Alle Dateien unter src/wss/ stehen in MODULES, Unterpaket-__init__.py enthalten nur einen
   Docstring.
5. "version" im Kopf (src/wss/__init__.py) entspricht VERSION in core.py.
6. Die Seite hat genau ein <style> und ein <script> (CSP-Nonce) und einen __PREFIX_JSON__,
   ui/loader.js genau einen __WSS_CONFIG__ und keine Blockmarken.
7. Das Bundle enthält nirgends "from utils", "from apps", "from main" oder "from config": Open WebUI
   ersetzt diese Zeichenfolgen beim Laden im ganzen Text (utils/plugin.py, upgrade_source).
8. Das Bundle entspricht den Quellen.

Nur Standardbibliothek, Python 3.11 oder neuer (wie Open WebUI).
"""

from __future__ import annotations

import argparse
import ast
import builtins
import difflib
import pathlib
import re
import shutil
import subprocess
import symtable
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "wss"
UI = ROOT / "ui"
OUT = ROOT / "functions" / "workspace_self_service.py"

# Reihenfolge im Bundle. Sie zählt nur für Anweisungen, die beim Laden laufen (Konstanten,
# Tabellen, HANDLERS, Pydantic-Klassen); Funktionen lösen Namen erst beim Aufruf auf.
MODULES = [
    "core.py",
    "db.py",
    "settings.py",
    "sidebar.py",
    "access.py",
    "security.py",
    "items.py",
    "connectors.py",
    "catalog.py",
    "analysis/tool.py",
    "analysis/skill.py",
    "analysis/run.py",
    "notify.py",
    "submit.py",
    "rich_ui.py",
    "chat.py",
    "fingerprint.py",
    "kinds/knowledge.py",
    "kinds/share.py",
    "kinds/tool.py",
    "kinds/skill.py",
    "kinds/connector.py",
    "kinds/access.py",
    "approval.py",
    "recert.py",
    "ops/recovery.py",
    "ops/drift.py",
    "ops/policy.py",
    "ops/archived.py",
    "ops/retention.py",
    "ops/maintenance.py",
    "ops/health.py",
    "web/schemas.py",
    "web/common.py",
    "web/page.py",
    "web/api_portal.py",
    "web/api_requests.py",
    "web/api_admin.py",
    "web/api_recert.py",
    "web/api_catalog.py",
    "web/guard.py",
    "web/mount.py",
    "event.py",
]
BUILD_NAMES = {"_PAGE_HTML", "_LOADER_JS"}  # erzeugt dieses Skript aus ui/
MODULE_NAMES = {"__name__", "__file__", "__doc__"}
BUILTINS = set(dir(builtins))
BANNER = "# " + "=" * 75
CSS_TAG = '<link rel="stylesheet" href="style.css">'
JS_TAG = '<script src="app.js"></script>'
UPGRADE_SOURCE = ("from utils", "from apps", "from main", "from config")


class BuildError(Exception):
    pass


# ---------------------------------------------------------------------------
# Quellmodule lesen und analysieren
# ---------------------------------------------------------------------------
class Module:
    def __init__(self, rel: str):
        self.rel = rel
        self.path = SRC / rel
        self.text = self.path.read_text(encoding="utf-8")
        self.lines = self.text.split("\n")
        if self.lines and self.lines[-1] == "":
            self.lines.pop()
        self.tree = ast.parse(self.text, filename=str(self.path))
        self.package = rel.split("/")[:-1]
        self.defs: dict[str, int] = {}  # Name -> Zeile (def, class, Zuweisung)
        self.imports: dict[str, tuple] = {}  # Name -> Herkunft externer Import
        self.relative: list[tuple[ast.ImportFrom, str]] = []  # (Knoten, Zielmodul)
        self._collect(self.tree.body, top=True)

    def _collect(self, body, top: bool) -> None:
        for node in body:
            if isinstance(node, ast.ImportFrom) and node.level:
                if not top:
                    raise BuildError(f"{self.where(node)}: relative Importe nur auf Modulebene")
                self.relative.append((node, self._resolve(node)))
            elif isinstance(node, ast.Import):
                for a in node.names:
                    self.imports[a.asname or a.name.split(".")[0]] = ("import", a.name, a.asname)
            elif isinstance(node, ast.ImportFrom):
                for a in node.names:
                    if a.name == "*":
                        raise BuildError(f"{self.where(node)}: Stern-Import nicht erlaubt")
                    self.imports[a.asname or a.name] = ("from", node.module, a.name)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                self.defs.setdefault(node.name, node.lineno)
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    for n in ast.walk(t):
                        if isinstance(n, ast.Name):
                            self.defs.setdefault(n.id, node.lineno)
            # Verschachtelte Blöcke auf Modulebene (try/except-Importe, if)
            for field in ("body", "orelse", "finalbody"):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    self._collect(getattr(node, field, []) or [], top)
            for h in getattr(node, "handlers", []) or []:
                self._collect(h.body, top)

    def _resolve(self, node: ast.ImportFrom) -> str:
        if node.module is None:
            raise BuildError(f"{self.where(node)}: nur 'from .modul import name', keine Modulobjekte")
        base = self.package[: len(self.package) - (node.level - 1)] if node.level > 1 else list(self.package)
        if node.level - 1 > len(self.package):
            raise BuildError(f"{self.where(node)}: relativer Import verlässt src/wss")
        return "/".join(base + node.module.split(".")) + ".py"

    def where(self, node) -> str:
        return f"src/wss/{self.rel}:{node.lineno}"

    def bound(self) -> set[str]:
        names = set(self.defs) | set(self.imports)
        for node, _ in self.relative:
            names |= {a.asname or a.name for a in node.names}
        return names

    def global_refs(self) -> set[str]:
        """Alle Namen, die das Modul global nachschlägt (Modulebene und Funktionen)."""
        refs: set[str] = set()

        def walk(table, top: bool) -> None:
            for s in table.get_symbols():
                if s.is_referenced() and (top or s.is_global()):
                    refs.add(s.get_name())
            for child in table.get_children():
                walk(child, False)

        walk(symtable.symtable(self.text, str(self.path), "exec"), True)
        return refs

    def docstring_node(self):
        body = self.tree.body
        if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) \
                and isinstance(body[0].value.value, str):
            return body[0]
        return None


def load_modules() -> list[Module]:
    found = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py"))
    extra = [f for f in found if f not in MODULES and not f.endswith("__init__.py")]
    missing = [m for m in MODULES if not (SRC / m).exists()]
    if extra or missing:
        raise BuildError("MODULES passt nicht zu src/wss/: "
                         + (f"fehlt in MODULES: {', '.join(extra)}; " if extra else "")
                         + (f"Datei fehlt: {', '.join(missing)}" if missing else ""))
    for f in found:
        if f.endswith("__init__.py") and f != "__init__.py":
            tree = ast.parse((SRC / f).read_text(encoding="utf-8"))
            if len(tree.body) > 1 or (tree.body and not isinstance(tree.body[0], ast.Expr)):
                raise BuildError(f"src/wss/{f}: Unterpaket-__init__.py darf nur einen Docstring enthalten")
    return [Module(m) for m in MODULES]


def check_modules(mods: list[Module]) -> list[str]:
    errors: list[str] = []
    by_rel = {m.rel: m for m in mods}
    owner: dict[str, str] = {}
    origin: dict[str, tuple[tuple, str]] = {}
    for m in mods:
        for name in m.defs:
            if name in owner:
                errors.append(f"{name}: in {owner[name]} und {m.rel} definiert (ein Namensraum im Bundle)")
            owner.setdefault(name, m.rel)
    for m in mods:
        for name, org in m.imports.items():
            if name in owner and owner[name] != m.rel:  # im selben Modul: optionaler Import mit Fallback
                errors.append(f"{name}: in {owner[name]} definiert und in {m.rel} importiert")
            elif name in origin and origin[name][0] != org:
                errors.append(f"{name}: in {origin[name][1]} und {m.rel} aus verschiedenen Quellen importiert")
            origin.setdefault(name, (org, m.rel))

    used_elsewhere: set[tuple[str, str]] = set()  # (Zielmodul, Name), relativ importiert
    for m in mods:
        for node, target in m.relative:
            t = by_rel.get(target)
            if t is None:
                errors.append(f"{m.where(node)}: Modul {target} nicht in MODULES")
                continue
            for a in node.names:
                if a.asname and a.asname != a.name:
                    errors.append(f"{m.where(node)}: Umbenennen per 'as' geht im gemeinsamen Namensraum nicht")
                if a.name not in t.defs and a.name not in t.imports:
                    errors.append(f"{m.where(node)}: {a.name} ist in {target} nicht definiert")
                used_elsewhere.add((target, a.name))

    for m in mods:
        for node in ast.walk(m.tree):
            if isinstance(node, ast.Global):
                for name in node.names:
                    if name not in m.defs:
                        errors.append(f"{m.where(node)}: 'global {name}' für einen Namen aus einem anderen Modul; "
                                      "Zustand als veränderliches Objekt halten (z. B. _STATE[...])")
        refs = m.global_refs()
        bound = m.bound()
        for name in sorted(refs - bound - BUILTINS - MODULE_NAMES - BUILD_NAMES):
            src = owner.get(name) or (origin.get(name) or (None, None))[1]
            hint = f" (definiert in {src}, fehlt 'from ... import {name}')" if src else ""
            errors.append(f"src/wss/{m.rel}: {name} wird verwendet, aber nicht importiert{hint}")
        for node, _ in m.relative:
            for a in node.names:
                if a.name not in refs:
                    errors.append(f"{m.where(node)}: {a.name} importiert, aber nicht verwendet")
        for name in m.imports:
            if name not in refs and (m.rel, name) not in used_elsewhere:
                errors.append(f"src/wss/{m.rel}: Import {name} wird nicht verwendet")
    return errors


# ---------------------------------------------------------------------------
# Seite
# ---------------------------------------------------------------------------
def page_parts() -> tuple[str, str, str]:
    return tuple((UI / f).read_text(encoding="utf-8") for f in ("index.html", "style.css", "app.js"))


def page_html() -> str:
    html, css, js = page_parts()
    for tag, name in ((CSS_TAG, "style.css"), (JS_TAG, "app.js")):
        if html.count(tag) != 1:
            raise BuildError(f"ui/index.html: {tag} muss genau einmal vorkommen ({name})")
    if "</style" in css.lower() or "</script" in js.lower():
        raise BuildError("ui/: style.css bzw. app.js dürfen kein schließendes Tag enthalten")
    page = html.replace(CSS_TAG, "<style>\n" + css + "</style>").replace(JS_TAG, "<script>\n" + js + "</script>")
    # _render_page setzt die CSP-Nonce nur am ersten <style> und <script>.
    if page.count("<style") != 1 or page.count("<script") != 1:
        raise BuildError("ui/: die Seite braucht genau ein <style> und ein <script> (CSP-Nonce)")
    if page.count("__PREFIX_JSON__") != 1:
        raise BuildError("ui/: __PREFIX_JSON__ muss genau einmal vorkommen")
    return page


LOADER_MARKS = ("openwebui-self-service:begin", "openwebui-self-service:end")


def loader_js() -> str:
    js = (UI / "loader.js").read_text(encoding="utf-8")
    if js.count("__WSS_CONFIG__") != 1:
        raise BuildError("ui/loader.js: __WSS_CONFIG__ muss genau einmal vorkommen")
    if any(m in js for m in LOADER_MARKS):
        raise BuildError("ui/loader.js: darf die Blockmarken aus src/wss/sidebar.py nicht enthalten")
    if not js.endswith("\n"):
        raise BuildError("ui/loader.js: muss mit einem Zeilenumbruch enden")
    return js


def py_triple(value: str) -> str:
    """Python-Literal in drei Anführungszeichen, Zeilenumbrüche bleiben Zeilenumbrüche."""
    body = value.replace("\\", "\\\\").replace('"""', '\\"\\"\\"').replace("\r", "\\r")
    if body.endswith('"'):
        body = body[:-1] + '\\"'
    lit = '"""' + body + '"""'
    if ast.literal_eval(lit) != value:  # Absicherung
        raise BuildError("Seite lässt sich nicht als Python-Literal abbilden")
    return lit


# ---------------------------------------------------------------------------
# Bundle
# ---------------------------------------------------------------------------
def frontmatter_version(text: str) -> str | None:
    m = re.search(r"^version:\s*(\S+)\s*$", ast.get_docstring(ast.parse(text)) or "", re.M)
    return m.group(1) if m else None


def comment_out(lines: list[str], first: int, last: int, note: str = "") -> None:
    for i in range(first - 1, last):
        lines[i] = ("# " + lines[i]).rstrip() + (note if i == first - 1 and note else "")


def render_module(m: Module, seen_imports: set[str]) -> list[str]:
    lines = list(m.lines)
    doc = m.docstring_node()
    if doc is not None:
        for i in range(doc.lineno - 1, doc.end_lineno):
            raw = lines[i].replace('"""', "").rstrip()
            last = i == doc.end_lineno - 1
            lines[i] = ("# " + raw).rstrip() if raw.strip() else ("" if last else "#")
    for node in m.tree.body:
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        rest = lines[node.end_lineno - 1].encode()[node.end_col_offset:].decode().strip()
        if node.col_offset != 0 or (rest and not rest.startswith("#")):
            raise BuildError(f"{m.where(node)}: Import muss allein in seinen Zeilen stehen")
        if isinstance(node, ast.ImportFrom) and node.level:
            comment_out(lines, node.lineno, node.end_lineno)
        else:
            key = ast.dump(node)
            if key in seen_imports:
                comment_out(lines, node.lineno, node.end_lineno)
            seen_imports.add(key)
    return lines


def layout() -> tuple[str, list[tuple[int, int, str]]]:
    """Bundle-Text und Abschnitte (erste Zeile, Anzahl Zeilen, Quelle)."""
    head = (SRC / "__init__.py").read_text(encoding="utf-8").rstrip("\n").split("\n")
    tree = ast.parse("\n".join(head))
    if any(not isinstance(n, ast.Expr) for n in tree.body):
        raise BuildError("src/wss/__init__.py enthält nur den Kopf (Docstring mit Frontmatter und Kommentare)")
    out = list(head)
    parts = [(1, len(head), "src/wss/__init__.py")]
    seen: set[str] = set()
    for m in load_modules():
        out += ["", "", BANNER, f"# src/wss/{m.rel}", BANNER]
        body = render_module(m, seen)
        parts.append((len(out) + 1, len(body), f"src/wss/{m.rel}"))
        out += body
    html = page_html()
    _, css, js = page_parts()
    out += ["", "", BANNER, "# Seite aus ui/index.html, ui/style.css und ui/app.js (inline, keine externen",
            "# Ressourcen, air-gapped tauglich). Quellen bearbeiten, dann tools/build.py ausführen.", BANNER]
    start = len(out) + 1
    lit = "_PAGE_HTML = " + py_triple(html)
    out += lit.split("\n")
    js_loader = loader_js()
    out += ["", "", BANNER, "# Eintrag in der Seitenleiste aus ui/loader.js, src/wss/sidebar.py schreibt ihn in static/loader.js.",
            BANNER]
    loader_at = len(out) + 1
    out += ("_LOADER_JS = " + py_triple(js_loader)).split("\n")
    # Zeilen der Seite: index.html bis <style>, style.css, index.html, app.js, Rest
    css_at = start + html[: html.index("<style>")].count("\n") + 1
    js_at = start + html[: html.index("<script>")].count("\n") + 1
    parts += [(start, css_at - start, "ui/index.html"), (css_at, css.count("\n"), "ui/style.css"),
              (js_at, js.count("\n"), "ui/app.js"), (loader_at, js_loader.count("\n"), "ui/loader.js")]
    return "\n".join(out) + "\n", parts


def build_text() -> str:
    mods = load_modules()
    errors = check_modules(mods)
    core = next(m for m in mods if m.rel == "core.py")
    version = None
    for node in core.tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "VERSION" for t in node.targets):
            version = ast.literal_eval(node.value)
    head_version = frontmatter_version((SRC / "__init__.py").read_text(encoding="utf-8"))
    if version != head_version:
        errors.append(f"Version: Kopf {head_version} != VERSION {version} in core.py")
    if errors:
        raise BuildError("\n".join(errors))
    text, parts = layout()
    for i, line in enumerate(text.split("\n"), 1):
        for bad in UPGRADE_SOURCE:
            if bad in line:
                errors.append(f"Bundle-Zeile {i} ({where_parts(i, parts)}): '{bad}' würde Open WebUI beim Laden umschreiben")
    if errors:
        raise BuildError("\n".join(errors))
    compile(text, str(OUT), "exec")
    return text


def where(line: int) -> str:
    return where_parts(line)


def where_parts(line: int, parts=None) -> str:
    if parts is None:
        _, parts = layout()
    for start, count, src in sorted(parts, key=lambda p: -p[0]):
        if line >= start:
            if src.startswith("ui/") or src.endswith("__init__.py"):
                if line < start + count:
                    return f"{src}:{line - start + 1}"
                return "ui/index.html (Rahmen der Seite)" if src.startswith("ui/") else "Trennkommentar"
            if line >= start + count:
                return f"Bundle-Zeile {line}: Trennkommentar zwischen Modulen"
            src_line = line - start + 1
            path = ROOT / src
            func = innermost_def(ast.parse(path.read_text(encoding="utf-8")), src_line)
            return f"{src}:{src_line}" + (f" in {func}" if func else "")
    return f"Bundle-Zeile {line} nicht gefunden"


def innermost_def(tree, line: int) -> str | None:
    best = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) \
                and node.lineno <= line <= node.end_lineno:
            if best is None or node.lineno >= best.lineno:
                best = node
    return best.name if best else None


def node_check() -> str | None:
    node = shutil.which("node")
    if not node:
        return "node nicht gefunden, ui/app.js nicht auf Syntax geprüft"
    for name in ("app.js", "loader.js"):
        r = subprocess.run([node, "--check", str(UI / name)], capture_output=True, text=True)
        if r.returncode:
            raise BuildError(f"ui/{name}: " + (r.stderr.strip().splitlines() or ["Syntaxfehler"])[-1])
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--check", action="store_true", help="prüfen, nichts schreiben")
    ap.add_argument("--where", type=int, metavar="ZEILE", help="Bundle-Zeile auf Quelle abbilden")
    ap.add_argument("--page-line", type=int, metavar="ZEILE", help="Zeile der Seite im Browser auf ui/ abbilden")
    args = ap.parse_args()
    try:
        if args.page_line:
            _, parts = layout()
            page_start = min(start for start, _, src in parts if src.startswith("ui/"))
            print(where_parts(page_start + args.page_line - 1, parts))
            return 0
        if args.where:
            print(where(args.where))
            if OUT.read_text(encoding="utf-8") != build_text():
                print("Hinweis: Bundle ist nicht aktuell, Zuordnung gilt für einen frischen Build.")
            return 0
        text = build_text()
        if args.check:
            note = node_check()
            current = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
            if current != text:
                diff = list(difflib.unified_diff(current.split("\n"), text.split("\n"), "Bundle", "Quellen",
                                                 n=1, lineterm=""))
                print("Bundle ist nicht aktuell, bitte python tools/build.py ausführen:")
                print("\n".join(diff[:30]))
                return 1
            print(f"OK: {len(MODULES)} Module, Bundle aktuell ({text.count(chr(10))} Zeilen)"
                  + (f"; {note}" if note else ""))
            return 0
        OUT.write_text(text, encoding="utf-8")
        print(f"{OUT.relative_to(ROOT)} geschrieben ({text.count(chr(10))} Zeilen, {len(MODULES)} Module)")
        return 0
    except BuildError as e:
        print(f"Build fehlgeschlagen:\n{e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
