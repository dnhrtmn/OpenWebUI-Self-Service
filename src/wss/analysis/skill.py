"""Prüfung eingereichter Skills (SKILL.md und Dateien) per Textmuster.

Skills werden nicht ausgeführt, können das Modell aber anleiten, Befehle mit den Werkzeugen der
Nutzer:innen auszuführen."""

import re
from typing import Optional

from .tool import _analyze_tool


SCRIPT_EXTENSIONS = (".py", ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".js", ".mjs", ".ts",
                     ".rb", ".pl", ".php", ".lua", ".go", ".rs")
SKILL_PATTERNS = [
    (re.compile(r"\b(curl|wget|Invoke-WebRequest|iwr|scp|ssh|rsync|nc|netcat)\b"), "Netzwerkzugriff"),
    (re.compile(r"\brm\s+-[a-zA-Z]*[rf]|\bdel\s+/[sq]|\bformat\s+[a-z]:|\bmkfs\b", re.I), "löscht Daten"),
    (re.compile(r"\b(sudo|chmod|chown|su\s+-|runas)\b"), "Rechteänderung"),
    (re.compile(r"\b(pip3?|npm|yarn|apt(-get)?|dnf|yum|brew|choco|winget)\s+install\b"), "installiert Software"),
    (re.compile(r"\b(subprocess|os\.system|os\.popen|eval\s*\(|exec\s*\(|bash\s+-c|sh\s+-c|powershell)\b"), "führt Befehle/Code aus"),
    (re.compile(r"https?://[^\s)>\]\"']+"), "URL"),
    (re.compile(r"(api[_-]?key|token|passwor[dt]|secret|bearer)\s*[:=]", re.I), "Zugangsdaten im Klartext?"),
    (re.compile(r"ignor(e|iere)\s+(all|previous|alle|vorherige)|system\s*prompt|disregard", re.I), "möglicher Prompt-Injection-Text"),
]
MAX_SKILL_FLAGS = 200  # angezeigt; gezählt werden alle
HIGH_SKILL_LABELS = {"Netzwerkzugriff", "löscht Daten", "Rechteänderung", "installiert Software", "führt Befehle/Code aus"}
SKILL_SEGMENT_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._ -]{0,99}")
SKILL_MAX_DEPTH = 5


def _skill_path_error(path: str) -> Optional[str]:
    """Pfadregeln für Skill-Dateien (S11): relativ, ohne '..', ohne Backslash, ohne versteckte Dateien."""
    if not path or len(path) > 200:
        return "leer oder länger als 200 Zeichen"
    if "\\" in path or path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return "nur relative Pfade mit '/'"
    parts = path.split("/")
    if len(parts) > SKILL_MAX_DEPTH:
        return f"tiefer als {SKILL_MAX_DEPTH} Ebenen"
    if any(not SKILL_SEGMENT_RE.fullmatch(seg) or seg in (".", "..") for seg in parts):
        return "unzulässige Zeichen, '..' oder versteckte Datei"
    return None


def _skill_frontmatter(content: str) -> dict:
    try:
        from open_webui.utils.skill_files import frontmatter  # yaml.safe_load, keine Ausführung

        return frontmatter(content) or {}
    except Exception:
        m = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---", content or "", re.S)
        out = {}
        for line in (m.group(1).splitlines() if m else []):
            if ":" in line:
                k, _, val = line.partition(":")
                out[k.strip()] = val.strip()
        return out


def _file_size(f: dict) -> int:
    if f.get("encoding") == "base64":
        return len(f.get("content") or "") * 3 // 4
    return len((f.get("content") or "").encode())


def _skill_rules(v: Optional[dict]) -> dict:
    v = v or {}
    exts = [e.strip().lower() for e in (v.get("skill_allowed_extensions") or ".md").split(",") if e.strip()]
    return {"extensions": tuple(e if e.startswith(".") else "." + e for e in exts),
            "allow_binary": bool(v.get("skill_allow_binary", False)),
            "max_files": int(v.get("skill_max_files") or 50)}


def _analyze_skill(files: list[dict], v: Optional[dict] = None) -> dict:
    rules = _skill_rules(v)
    result = {"ok": False, "error": None, "errors": [], "frontmatter": {}, "files": [], "flags": [], "scripts": 0}
    paths = [f.get("path") for f in files]
    if "SKILL.md" not in paths or not next((f.get("content") for f in files if f.get("path") == "SKILL.md"), "").strip():
        result["errors"].append("SKILL.md fehlt oder ist leer.")
    if len(files) > rules["max_files"]:
        result["errors"].append(f"Mehr als {rules['max_files']} Dateien.")
    if len(set(paths)) != len(paths):
        result["errors"].append("Doppelte Dateipfade.")
    flags = []
    for f in files:
        path, binary = f.get("path") or "", f.get("encoding") == "base64"
        is_script = path.lower().endswith(SCRIPT_EXTENSIONS)
        result["files"].append({"path": path, "bytes": _file_size(f), "binary": binary, "script": is_script})
        perr = _skill_path_error(path)
        if perr:
            result["errors"].append(f"Pfad {path[:80]!r}: {perr}.")
        elif not path.lower().endswith(rules["extensions"]):
            result["errors"].append(f"{path}: Dateityp nicht erlaubt (erlaubt: {', '.join(rules['extensions'])}).")
        if path == "SKILL.md":
            result["frontmatter"] = {k: str(val) for k, val in _skill_frontmatter(f.get("content") or "").items()}
        if is_script:
            result["scripts"] += 1
            flags.append({"file": path, "line": 0, "high": True,
                          "text": "Skript – kann über Code Interpreter oder Terminal ausgeführt werden"})
        if binary:
            if not rules["allow_binary"]:
                result["errors"].append(f"{path}: Binärdateien sind nicht erlaubt.")
            flags.append({"file": path, "line": 0, "high": True, "text": "Binärdatei – Inhalt nicht prüfbar"})
            continue
        content = f.get("content") or ""
        if path.lower().endswith(".py"):  # Python-Skripte wie Tools per ast prüfen
            py = _analyze_tool(content)
            if (py.get("error") or "").startswith("Syntaxfehler"):
                flags.append({"file": path, "line": 0, "text": py["error"]})
            flags += [{"file": path, **fl} for fl in py["flags"]]
        patterns = SKILL_PATTERNS if not path.lower().endswith(".py") else [x for x in SKILL_PATTERNS if x[1] != "führt Befehle/Code aus"]
        for no, line in enumerate(content.splitlines(), 1):
            for pattern, label in patterns:  # .py: Ausführungs-Aufrufe deckt die ast-Prüfung ab
                m = pattern.search(line)
                if m:
                    flags.append({"file": path, "line": no, "text": f"{label}: {m.group(0)[:80]}",
                                  "high": label in HIGH_SKILL_LABELS})
    # Alle Hinweise zählen, nur die ersten MAX_SKILL_FLAGS anzeigen (S11)
    result["flag_count"] = len(flags)
    result["high_count"] = sum(1 for f in flags if f.get("high"))
    result["truncated"] = len(flags) > MAX_SKILL_FLAGS
    result["flags"] = flags[:MAX_SKILL_FLAGS]
    result["error"] = result["errors"][0] if result["errors"] else None
    result["ok"] = not result["errors"]
    return result
