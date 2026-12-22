"""The page's scripts parse, and none declares the same function twice.

    python3 tests/js_test.py

`node --check static/app.js` lets a second function of the same name through: in a plain script it
silently replaces the first. That is how the phone's bar (e5d0040, 2026-12-21) blanked the Inbox:
its tellForm replaced the Inbox's. In a module it is a syntax error, so each file is checked as one.
"""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
fails = 0


def check(source):
    """What node says against it as a module; empty when it is fine."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "check.mjs"
        f.write_text(source)
        r = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        return "" if r.returncode == 0 else next((x for x in r.stderr.splitlines() if "Error" in x), r.stderr.strip() or "failed")


for path in [ROOT / "static/app.js", *sorted(ROOT.glob("plugins/*/static/plugin.js"))]:
    why = check(path.read_text())
    print(("FAIL " if why else "ok   ") + str(path.relative_to(ROOT)) + (f": {why}" if why else ""))
    fails += bool(why)
if not check("function a() {}\nfunction a(b) {}\n"):
    print("FAIL this node lets a function declared twice through")
    fails += 1
print(f"{fails} failed" if fails else "all good")
sys.exit(1 if fails else 0)
