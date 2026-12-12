"""Statische Prüfung eingereichten Tool-Codes mit ast.parse, ohne Ausführung.

Hinweise mit hohem Risiko (HIGH_RISK) verlangen bei der Freigabe eine ausdrückliche Bestätigung (S02)."""

import ast


RISKY_MODULES = {
    "subprocess": "startet Prozesse",
    "os": "Betriebssystem-Zugriff",
    "sys": "Interpreter-Zugriff",
    "shutil": "Dateioperationen",
    "socket": "Netzwerk",
    "ctypes": "nativer Code",
    "pickle": "unsichere Deserialisierung",
    "marshal": "unsichere Deserialisierung",
    "importlib": "dynamische Imports",
    "multiprocessing": "startet Prozesse",
    "requests": "Netzwerk",
    "httpx": "Netzwerk",
    "aiohttp": "Netzwerk",
    "urllib": "Netzwerk",
    "http": "Netzwerk",
    "ftplib": "Netzwerk",
    "smtplib": "E-Mail-Versand",
    "paramiko": "SSH",
    "open_webui": "Zugriff auf Open-WebUI-Interna",
}
RISKY_CALLS = {
    "eval": "führt Code aus",
    "exec": "führt Code aus",
    "compile": "erzeugt Code",
    "__import__": "dynamischer Import",
    "open": "Dateizugriff",
    "system": "Shell-Befehl",
    "popen": "Shell-Befehl",
    "rmtree": "löscht Verzeichnisse",
    "loads": "Deserialisierung",
}
# Hinweise mit hohem Risiko verlangen bei der Freigabe eine ausdrückliche Bestätigung (S02).
HIGH_RISK = {"subprocess", "os", "socket", "ctypes", "pickle", "marshal", "importlib", "multiprocessing",
             "requests", "httpx", "aiohttp", "urllib", "http", "ftplib", "smtplib", "paramiko", "open_webui",
             "eval", "exec", "compile", "__import__", "system", "popen", "rmtree"}


def _frontmatter(content: str) -> dict:
    try:
        from open_webui.utils.plugin import extract_frontmatter  # reiner Regex-Parser

        return extract_frontmatter(content) or {}
    except Exception:
        return {}


def _analyze_tool(content: str) -> dict:
    result = {"ok": False, "error": None, "has_tools_class": False, "methods": [], "imports": [],
              "flags": [], "frontmatter": _frontmatter(content), "lines": content.count("\n") + 1}
    try:
        tree = ast.parse(content)
    except SyntaxError as e:
        result["error"] = f"Syntaxfehler in Zeile {e.lineno}: {e.msg}"
        return result
    imports = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imports.add(a.name.split(".")[0])
                if a.name.split(".")[0] in RISKY_MODULES:
                    result["flags"].append({"line": node.lineno, "text": f"import {a.name} – {RISKY_MODULES[a.name.split('.')[0]]}",
                                            "high": a.name.split(".")[0] in HIGH_RISK})
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            imports.add(root)
            if root in RISKY_MODULES:
                result["flags"].append({"line": node.lineno, "text": f"from {node.module} import … – {RISKY_MODULES[root]}",
                                        "high": root in HIGH_RISK})
        elif isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else fn.attr if isinstance(fn, ast.Attribute) else None
            if name in RISKY_CALLS:
                result["flags"].append({"line": node.lineno, "text": f"{name}(…) – {RISKY_CALLS[name]}",
                                        "high": name in HIGH_RISK})
        elif isinstance(node, ast.ClassDef) and node.name == "Tools":
            result["has_tools_class"] = True
            result["methods"] = [
                n.name for n in node.body
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and not n.name.startswith("_")
            ]
    result["imports"] = sorted(imports)
    result["flags"].sort(key=lambda f: f["line"])
    result["flag_count"] = len(result["flags"])
    result["high_count"] = sum(1 for f in result["flags"] if f.get("high"))
    result["ok"] = result["has_tools_class"]
    if not result["has_tools_class"]:
        result["error"] = "Klasse Tools fehlt."
    return result
