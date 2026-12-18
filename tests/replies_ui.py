"""Opening a terminal must not answer old questions (on the throwaway mute, tests/test-server, port 7710).

A program asks the terminal things as it starts (Claude Code: device attributes, the background
colour, modes); xterm.js answers by typing the answer in. A page that opens a terminal is replayed
its recent output, those questions included, and used to answer them all again: long after the
program that asked, into whatever runs now, which showed as `^[[?1;2c^[]11;rgb:0000/0000/0000^[\\`…
(seen on 2026-12-18). Here a shell prints such questions while no page is open, then records what
it is typed, raw, while a page opens it, and again after a reload: nothing may arrive. A question
asked while the page is open is still answered. Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/replies_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []
# Device attributes, the background colour, device status, a mode (synchronized output), the SGR
# setting: what Claude Code asks, as printf writes them.
QUESTIONS = r"\033[c\033]11;?\033\\\033[5n\033[?2026$p\033P$qm\033\\"


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def prompt(sid, timeout=15):
    """Wait for the shell's prompt."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        if any(line.strip() for line in call("GET", f"/api/sessions/{sid}/screen")["lines"]):
            return True
        time.sleep(0.3)
    return False


def read(path, wait=0.0):
    time.sleep(wait)
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def until(path, pred, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = read(path)
        if got is not None and pred(got):
            return got
        time.sleep(0.2)
    return read(path)


tmp = tempfile.mkdtemp(prefix="mute-replies.")
got_a, got_b = f"{tmp}/a", f"{tmp}/b"
pid = call("POST", "/api/projects", {"name": "Replies"})["id"]
a = call("POST", "/api/sessions", {"project": pid, "name": "asked-before", "cwd": "/tmp"})["id"]
b = call("POST", "/api/sessions", {"project": pid, "name": "asked-live", "cwd": "/tmp"})["id"]
try:
    check("the shells start", prompt(a) and prompt(b))
    # Asked with no page open: nobody answers, but the questions stay in what a page is replayed.
    call("POST", f"/api/sessions/{a}/send", {"text": f"printf '{QUESTIONS}'; stty raw -echo; command cat > {got_a}"})
    check("the shell records what it is typed", until(got_a, lambda g: True) == b"")

    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/t/{a}")
        page.wait_for_selector("#view .xterm-screen")
        page.wait_for_function("() => document.querySelector('#view .xterm-rows')?.textContent.includes('cat > ')", timeout=8000)
        got = read(got_a, wait=2)
        check("opening the terminal answers none of the old questions", got == b"", got)
        page.reload()
        page.wait_for_selector("#view .xterm-screen")
        page.wait_for_function("() => document.querySelector('#view .xterm-rows')?.textContent.includes('cat > ')", timeout=8000)
        got = read(got_a, wait=2)
        check("…nor does a reload (as after mute restarts)", got == b"", got)

        # Asked while the page is open: answered once.
        page.goto(f"{BASE}/#/t/{b}")
        page.wait_for_selector("#view .xterm-screen")
        time.sleep(0.5)
        call("POST", f"/api/sessions/{b}/send", {"text": f"stty raw -echo; printf '\\033[c'; command cat > {got_b}"})
        got = until(got_b, lambda g: b"c" in g)
        check("a question asked with the page open is answered", got is not None and got.startswith(b"\x1b[?") and got.endswith(b"c"), got)
        page.reload()
        page.wait_for_selector("#view .xterm-screen")
        page.wait_for_function("() => document.querySelector('#view .xterm-rows')?.textContent.includes('cat > ')", timeout=8000)
        got2 = read(got_b, wait=2)
        check("…and only once: not again when the page reloads", got2 == got, (got, got2))

        # Typing right after it opens still gets through.
        page.keyboard.type("hi")
        got3 = until(got_b, lambda g: g.endswith(b"hi"))
        check("what is typed still arrives", got3 is not None and got3.endswith(b"hi"), got3)
        page.screenshot(path=f"{OUT}/replies.png")
        check("no page errors", not errors, errors)
        browser.close()
finally:
    for s in (a, b):
        call("DELETE", f"/api/sessions/{s}")
    call("DELETE", f"/api/projects/{pid}")
    shutil.rmtree(tmp, ignore_errors=True)

print("ALL OK" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
