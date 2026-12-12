#!/usr/bin/env python3
"""Vergleicht zwei Fassungen der Function auf Ebene des Syntaxbaums, ohne Kommentare und Zeilen.

    python tools/compare_ast.py ALT.py NEU.py

Beispiel, Bundle gegen den Stand auf main:

    git show main:functions/workspace_self_service.py > /tmp/alt.py
    python tools/compare_ast.py /tmp/alt.py functions/workspace_self_service.py

Listet Funktionen, Klassen, Konstanten und Importe, die neu sind, entfallen oder sich geändert
haben, auch verschachtelte Funktionen wie die Routen. Für Reviews von Umbauten: Code zwischen
Modulen zu verschieben ändert den Baum nicht, Verhalten zu ändern schon.
"""

from __future__ import annotations

import ast
import sys


def items(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}

    def add(key: str, node) -> None:
        if key.startswith(("import ", "from ")) and key in out:
            return  # derselbe Import mehrfach (je Quellmodul) ist gleichwertig
        n, k = 2, key
        while k in out:
            k, n = f"{key}#{n}", n + 1
        out[k] = ast.dump(node, include_attributes=False)

    for node in tree.body:
        if isinstance(node, ast.Import):
            for a in node.names:
                add(f"import {a.name}" + (f" as {a.asname}" if a.asname else ""), a)
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                add(f"from {'.' * node.level}{node.module or ''} import {a.name}", a)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            add(" = ".join(ast.unparse(t) for t in targets), node)
        elif isinstance(node, ast.Expr) and isinstance(getattr(node, "value", None), ast.Constant):
            add("Docstring" if node is tree.body[0] else f"Ausdruck {ast.unparse(node)[:40]}", node)
        elif not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            add(f"{type(node).__name__} {ast.unparse(node).splitlines()[0][:60]}", node)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            add(("class " if isinstance(node, ast.ClassDef) else "def ") + node.name, node)
    return out


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    old, new = (items(ast.parse(open(p, encoding="utf-8").read())) for p in sys.argv[1:])
    gone = sorted(set(old) - set(new))
    added = sorted(set(new) - set(old))
    changed = sorted(k for k in set(old) & set(new) if old[k] != new[k])
    for title, keys in (("entfallen", gone), ("neu", added), ("geändert", changed)):
        print(f"{title} ({len(keys)}):")
        for k in keys:
            print(f"  {k}")
    print(f"unverändert: {len(set(old) & set(new)) - len(changed)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
