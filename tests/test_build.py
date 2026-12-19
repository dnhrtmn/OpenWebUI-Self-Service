"""Prüft tools/build.py: Fehler in den Quellen müssen auffallen, bevor ein Bundle entsteht.

Aufruf (aus dem Repo-Root, nur Standardbibliothek):
    python tests/test_build.py

Jeder Fall arbeitet auf einer Kopie von src/, ui/, tools/ und functions/ in einem
temporären Verzeichnis, ändert dort eine Kleinigkeit und erwartet die passende Meldung.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ok = 0


def check(name, cond, extra=""):
    global ok
    print(("PASS " if cond else "FAIL ") + name, "" if cond else extra)
    if not cond and not os.environ.get("KEEP_GOING"):
        sys.exit(1)
    ok += 1


def copy() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="wss-build-"))
    for d in ("src", "ui", "tools", "functions"):
        shutil.copytree(ROOT / d, tmp / d)
    return tmp


def build(tmp: Path, *args: str) -> tuple[int, str]:
    r = subprocess.run([sys.executable, str(tmp / "tools" / "build.py"), *args], capture_output=True, text=True)
    return r.returncode, r.stdout + r.stderr


def edit(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text, (path, old)
    path.write_text(text.replace(old, new, count), encoding="utf-8")


def expect_error(name: str, change, pattern: str) -> None:
    tmp = copy()
    try:
        change(tmp)
        code, out = build(tmp, "--check")
        check(name, code != 0 and re.search(pattern, out) is not None, out[-600:])
    finally:
        shutil.rmtree(tmp)


# Ausgangslage
code, out = build(ROOT, "--check")
check("Bundle im Repository ist aktuell", code == 0, out)

tmp = copy()
code, out = build(tmp)
check("Build aus einer Kopie ergibt dasselbe Bundle",
      code == 0 and (tmp / "functions/workspace_self_service.py").read_bytes()
      == (ROOT / "functions/workspace_self_service.py").read_bytes(), out)
shutil.rmtree(tmp)

# Regel 1: fehlender Import
expect_error("Fehlender Import fällt auf",
             lambda t: edit(t / "src/wss/kinds/tool.py", "from ..notify import _describe\n", ""),
             r"kinds/tool\.py: _describe wird verwendet, aber nicht importiert \(definiert in notify\.py")

# Regel 2: ein Name in zwei Modulen
expect_error("Doppelte Definition fällt auf",
             lambda t: edit(t / "src/wss/notify.py", '"""Benachrichtigungen', '_now = None\n"""Benachrichtigungen'),
             r"_now: in core\.py und notify\.py definiert")

# Regel 3: unbenutzter und falscher relativer Import
expect_error("Unbenutzter relativer Import fällt auf",
             lambda t: edit(t / "src/wss/kinds/tool.py", "from ..notify import _describe\n",
                            "from ..notify import _describe, _inbox\n"),
             r"_inbox importiert, aber nicht verwendet")
expect_error("Import eines Namens, den das Zielmodul nicht hat, fällt auf",
             lambda t: edit(t / "src/wss/kinds/tool.py", "from ..notify import _describe\n",
                            "from ..notify import _describe\nfrom ..db import _describe_x\n"),
             r"_describe_x ist in db\.py nicht definiert")
expect_error("Modulobjekt-Import fällt auf",
             lambda t: edit(t / "src/wss/kinds/tool.py", "from ..notify import _describe\n",
                            "from ..notify import _describe\nfrom .. import db\n"),
             r"keine Modulobjekte")

expect_error("'global' auf einen Namen aus einem anderen Modul fällt auf",
             lambda t: edit(t / "src/wss/notify.py", "async def _inbox(",
                            "def _set_state():\n    global _STATE\n    _STATE = {}\n\n\nasync def _inbox("),
             r"'global _STATE' für einen Namen aus einem anderen Modul")

# Regel 4: Datei fehlt in MODULES
expect_error("Neue Datei ohne Eintrag in MODULES fällt auf",
             lambda t: (t / "src/wss/neu.py").write_text('"""Neu."""\n', encoding="utf-8"),
             r"fehlt in MODULES: neu\.py")

# Regel 5: Version
expect_error("Abweichende Version fällt auf",
             lambda t: edit(t / "src/wss/core.py", 'VERSION = "', 'VERSION = "9'),
             r"Version: Kopf")

# Regel 6: Seite
expect_error("Zweites <script> in der Seite fällt auf (CSP-Nonce)",
             lambda t: edit(t / "ui/index.html", "</title>", "</title><script>x()</script>"),
             r"genau ein <style> und ein <script>")

expect_error("ui/loader.js ohne Platzhalter für die Konfiguration fällt auf",
             lambda t: edit(t / "ui/loader.js", "const CFG = __WSS_CONFIG__;", "const CFG = {};"),
             r"__WSS_CONFIG__ muss genau einmal vorkommen")

# Regel 7: Zeichenfolgen, die Open WebUI beim Laden ersetzt
expect_error("'from config' im Code fällt auf",
             lambda t: edit(t / "src/wss/notify.py", '"""Benachrichtigungen', '# Werte from config\n"""Benachrichtigungen'),
             r"'from config' würde Open WebUI beim Laden umschreiben")

# Regel 8: Bundle von Hand geändert
expect_error("Handänderung am Bundle fällt auf",
             lambda t: edit(t / "functions/workspace_self_service.py", "async def _do_share(",
                            "async def _do_share_x("),
             r"Bundle ist nicht aktuell")

# --where
bundle = (ROOT / "functions/workspace_self_service.py").read_text(encoding="utf-8").split("\n")
line = next(i for i, l in enumerate(bundle, 1) if l.startswith("async def _do_share("))
src = (ROOT / "src/wss/kinds/share.py").read_text(encoding="utf-8").split("\n")
src_line = next(i for i, l in enumerate(src, 1) if l.startswith("async def _do_share("))
code, out = build(ROOT, "--where", str(line + 3))
check("--where bildet Bundle-Zeilen auf Quelldatei und Zeile ab",
      out.strip() == f"src/wss/kinds/share.py:{src_line + 3} in _do_share", out)
line = next(i for i, l in enumerate(bundle, 1) if l.startswith("const P=__PREFIX_JSON__"))
code, out = build(ROOT, "--where", str(line))
check("--where bildet Zeilen der Seite auf ui/app.js ab", out.strip().startswith("ui/app.js:"), out)

page = (ROOT / "ui/index.html").read_text(encoding="utf-8")
code, out = build(ROOT, "--page-line", "3")
check("--page-line bildet Zeilen der Seite (Browser) auf ui/ ab",
      out.strip() == "ui/index.html:3" and page.split("\n")[2].startswith("<title>"), out)

print(f"ALL PASS ({ok} Checks)")
