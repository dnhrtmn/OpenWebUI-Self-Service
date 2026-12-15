"""Stub für open_webui.config: nur STATIC_DIR (Static-Verzeichnis mit loader.js), vom Smoke-Test gesetzt."""
import tempfile
from pathlib import Path

STATIC_DIR = Path(tempfile.mkdtemp(prefix="wss-static-"))
