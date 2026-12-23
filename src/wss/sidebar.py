"""Eintrag „Plugins“ in der Seitenleiste von Open WebUI (ab 2.0).

Open WebUI lädt auf jeder Seite /static/loader.js, eine Datei für Anpassungen, die es bei jedem
Start neu aus dem Frontend kopiert. Die Function hängt dort einen markierten Block an, den
tools/build.py aus ui/loader.js erzeugt. Das Skript zeigt den Eintrag, wenn /api/sidebar
ihn meldet (Portal an, Person angemeldet, sidebar_enabled), und öffnet das Portal als Overlay.

Jede Replica hat ihr eigenes Static-Verzeichnis. Geschrieben wird beim Start (das Event kommt auf
jeder Replica), bei Änderungen an der Function und im Wartungs-Task, entfernt beim Deaktivieren.
"""

import hashlib
import json
import os
from pathlib import Path
from typing import Optional

from .core import _STATE, log
from .settings import _clean_prefix

SIDEBAR_BEGIN = "/* openwebui-self-service:begin */"
SIDEBAR_END = "/* openwebui-self-service:end */"
SIDEBAR_LABEL_MAX = 40


def _static_dir() -> Optional[Path]:
    try:
        from open_webui.config import STATIC_DIR

        return Path(STATIC_DIR)
    except Exception:
        return None


def _strip_sidebar(text: str) -> str:
    """Alle eigenen Blöcke entfernen, alles andere in loader.js bleibt, wie es ist."""
    while SIDEBAR_BEGIN in text and SIDEBAR_END in text[text.index(SIDEBAR_BEGIN):]:
        a = text.index(SIDEBAR_BEGIN)
        b = text.index(SIDEBAR_END, a) + len(SIDEBAR_END)
        head, tail = text[:a].rstrip("\n"), text[b:].lstrip("\n")
        text = head + ("\n" if head and tail else "") + tail
    return text + ("\n" if text and not text.endswith("\n") else "")


def _sidebar_label(v: dict) -> str:
    label = " ".join(str(v.get("sidebar_label") or "").split())[:SIDEBAR_LABEL_MAX]
    return label or "Plugins"


def _sidebar_block(prefix: str, label: str) -> str:
    # Nur Präfix und Beschriftung, JSON-escaped (ensure_ascii, kein "</"), sonst steht der Code fest im Bundle.
    cfg = json.dumps({"prefix": prefix, "label": label}).replace("</", "<\\/")
    return f"{SIDEBAR_BEGIN}\n{_LOADER_JS.replace('__WSS_CONFIG__', cfg)}{SIDEBAR_END}\n"  # noqa: F821, _LOADER_JS baut tools/build.py


def _write_atomic(path: Path, text: str) -> None:
    """Erst eine Nachbardatei schreiben, dann umbenennen: Browser lesen nie eine halbe Datei."""
    tmp = path.with_name(f".{path.name}.wss-{os.getpid()}")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def _sidebar_sync(v: dict, active: bool) -> dict:
    """Block schreiben oder entfernen, je nach Valves und Aktiv-Status. Ergebnis steht in _STATE["sidebar"]."""
    # Block für den Eintrag in der Seitenleiste oder (ab 2.0.0-phase1.2) für Links aus Karten im Chat.
    # Ob der Eintrag erscheint, entscheidet /api/sidebar (sidebar_enabled), nicht der Block.
    want = bool(active and v.get("portal_enabled", True) and (v.get("sidebar_enabled") or v.get("chat_links")))
    static = _static_dir()
    status = {"enabled": want, "installed": False, "static_dir": str(static) if static else None, "error": None,
              "sha256": None, "entry": bool(v.get("sidebar_enabled")), "chat_links": bool(v.get("chat_links"))}
    try:
        loader = static / "loader.js" if static is not None and static.is_dir() else None
        if loader is None:
            if want:
                raise FileNotFoundError("Static-Verzeichnis von Open WebUI nicht gefunden")
        else:
            current = loader.read_text(encoding="utf-8") if loader.exists() else ""
            new = _strip_sidebar(current)
            if want:
                block = _sidebar_block(_STATE.get("prefix") or _clean_prefix(v.get("route_prefix")), _sidebar_label(v))
                new = (new.rstrip("\n") + "\n\n" if new.strip() else "") + block
                status["sha256"] = hashlib.sha256(block.encode()).hexdigest()
            if new != current:
                _write_atomic(loader, new)
            status["installed"] = want
    except Exception as e:  # z. B. schreibgeschütztes Static-Verzeichnis: Portal läuft weiter, Health warnt
        status["error"] = f"{type(e).__name__}: {e}"[:300]
        if (_STATE.get("sidebar") or {}).get("error") != status["error"]:
            log.warning("self-service: Seitenleiste nicht aktualisiert: %s", status["error"])
    _STATE["sidebar"] = status
    return status
