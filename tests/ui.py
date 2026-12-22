"""Helpers for the browser tests: the throwaway mute (tests/test-server, port 7710) and its pages.
A test run with `python -I` adds this folder to its path itself."""
import glob
import json
import os
import subprocess
import sys
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp/shots"
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
WIDE, PHONE = {"width": 1440, "height": 900}, {"width": 390, "height": 844}
os.makedirs(OUT, exist_ok=True)
fails, errors, made = [], [], []


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""), flush=True)
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


def project(name, **extra):
    made.append(("projects", call("POST", "/api/projects", {"name": name, **extra})["id"]))
    return made[-1][1]


def session(name, **extra):
    made.append(("sessions", call("POST", "/api/sessions", {"name": name, "cwd": "/tmp", **extra})["id"]))
    return made[-1][1]


def sess(sid):
    return next((x for x in call("GET", "/api/state")["sessions"] if x["id"] == sid), None)


def screen(sid):
    return "".join(call("GET", f"/api/sessions/{sid}/screen")["lines"]).replace(" ", "")


def hook(sid, name, **ev):
    subprocess.run([str(ROOT / "bin/mute-hook")], check=True, timeout=5,
                   input=json.dumps({"session_id": sid, "transcript_path": "/nonexistent", "hook_event_name": name, **ev}).encode(),
                   env={**os.environ, "MUTE_SESSION": sid, "MUTE_URL": BASE})


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def watch(page):
    page.on("pageerror", lambda e: errors.append(str(e)))
    return page


def finish():
    """Close what the test made, last first, and say how it went. Called in a `finally`: the exit would
    hide what stopped the test halfway, which then passed (2026-12-22)."""
    stopped = sys.exc_info()[1]
    if stopped:
        traceback.print_exception(stopped)
        check(f"the test ran to its end ({type(stopped).__name__})", False)
    for kind, i in reversed(made):
        try:
            call("DELETE", f"/api/{kind}/{i}")
        except OSError:
            pass
    check("no script error", not errors, errors[:3])
    print(f"{len(fails)} failed: {fails}" if fails else "ALL OK")
    sys.exit(1 if fails else 0)
