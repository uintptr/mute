"""The page keeps nothing in the browser (asked for on 2026-12-19): what it remembers is the
server's, the same in every browser. On the throwaway mute (tests/test-server, port 7710):
- no script uses localStorage, sessionStorage, IndexedDB or cookies (static/ and plugins/);
- PATCH /api/prefs: names checked, null forgets, a size limit;
- the side panel's width, view and hidden state go to the server; a browser with no site data
  gets them, another one follows at once;
- after the Explorer, a project, a terminal, the VMs, Slack and the bell, the browser's storage
  is still empty and it has no cookie.
Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/storage_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []
EMPTY = "() => ({ local: localStorage.length, session: sessionStorage.length, cookie: document.cookie })"


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def status(body):
    try:
        call("PATCH", "/api/prefs", body)
        return 200
    except urllib.error.HTTPError as e:
        return e.code


def prefs():
    return call("GET", "/api/state")["prefs"]


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


# The scripts: the page's and the plugins' (not vendored xterm.js, which only reads a cookie).
STORAGE = re.compile(r"\b(localStorage|sessionStorage|indexedDB)\s*[.\[]|document\.cookie|\bcaches\.open")
used = [f"{p.relative_to(ROOT)}:{n}" for p in [*ROOT.glob("static/*.js"), *ROOT.glob("plugins/*/static/*.js")]
        for n, line in enumerate(p.read_text().splitlines(), 1) if STORAGE.search(line)]
check("no script uses the browser's storage", not used, used)

KEYS = ("side", "sideHidden", "sideWidth", "test.thing")
call("PATCH", "/api/prefs", {k: None for k in KEYS})
check("a name that isn't one is refused", status({"no spaces": 1}) == 400 and status({"": 1}) == 400 and status({"x" * 65: 1}) == 400)
check("so is something that isn't an object", status(["side"]) == 400)
check("and too much", status({"test.thing": "x" * 300_000}) == 400 and "test.thing" not in prefs())
call("PATCH", "/api/prefs", {"test.thing": {"a": [1, 2]}})
check("a value is kept as it is", prefs().get("test.thing") == {"a": [1, 2]}, prefs())
call("PATCH", "/api/prefs", {"test.thing": None})
check("null forgets it", "test.thing" not in prefs(), prefs())

pid = call("POST", "/api/projects", {"name": "Storage"})["id"]
sid = call("POST", "/api/sessions", {"project": pid, "name": "stored-nowhere", "cwd": "/tmp"})["id"]
try:
    with sync_playwright() as pw:
        br = launch(pw)
        a = br.new_context(viewport={"width": 1400, "height": 900}).new_page()
        errors = []
        a.on("pageerror", lambda e: errors.append(str(e)))
        a.goto(f"{BASE}/#/projects")
        a.wait_for_selector(f'#side .trow.proj[data-pid="{pid}"]')
        width = lambda p: p.evaluate("Math.round(document.querySelector('#side').getBoundingClientRect().width)")
        w0 = width(a)
        box = a.locator("#grip").bounding_box()
        a.mouse.move(box["x"] + box["width"] / 2, box["y"] + 200)
        a.mouse.down()
        a.mouse.move(box["x"] + 90, box["y"] + 200, steps=5)
        a.mouse.up()
        a.wait_for_function("prefWant.size === 0", timeout=5000)
        w1 = width(a)
        check("dragging the side panel's edge: its width goes to the server", w1 > w0 + 50 and abs(prefs().get("sideWidth", 0) - w1) <= 2, (w0, w1, prefs()))

        b = br.new_context(viewport={"width": 1400, "height": 900}).new_page()  # no site data
        b.goto(f"{BASE}/#/projects")
        b.wait_for_selector(f'#side .trow.proj[data-pid="{pid}"]')
        check("a browser with no site data has the same width", abs(width(b) - w1) <= 2, (width(b), w1))

        a.locator('#activity [data-side="slack"]').click()
        a.wait_for_selector("#side .slack-side", timeout=8000)
        a.wait_for_function("prefWant.size === 0", timeout=5000)
        check("the side panel's view goes to the server", prefs().get("side") == "slack", prefs())
        b.goto(f"{BASE}/#/project/{pid}")  # a project's page leaves the side panel as it is (the overview shows the Explorer)
        b.reload()
        b.wait_for_selector("#side .slack-side", timeout=8000)
        check("a reload elsewhere shows it", True)

        phone = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True).new_page()
        phone.goto(f"{BASE}/#/projects")
        phone.wait_for_selector(f'.trow.proj[data-pid="{pid}"]')
        phone.wait_for_timeout(500)
        check("a phone's Projects page leaves the side panel's view alone", prefs().get("side") == "slack", prefs())
        check("…and keeps nothing either", phone.evaluate(EMPTY) == {"local": 0, "session": 0, "cookie": ""}, phone.evaluate(EMPTY))
        phone.context.close()

        a.locator('#activity [data-side="slack"]').click()  # the button of the view shown hides the panel
        b.wait_for_function("document.body.classList.contains('side-hidden')", timeout=5000)
        check("hidden in one browser, hidden in the other at once", prefs().get("sideHidden") is True, prefs())
        a.locator('#activity [data-side="explorer"]').click()
        b.wait_for_selector(f'#side .trow.proj[data-pid="{pid}"]', timeout=5000)
        check("shown again, the Explorer in both", prefs().get("side") == "explorer" and prefs().get("sideHidden") is False, prefs())

        # Around the page: nothing goes in the browser.
        for where in (f"#/project/{pid}", f"#/project/{pid}/{sid}", f"#/t/{sid}", "#/vms", "#/slack", "#/inbox", "#/projects"):
            a.evaluate(f"location.hash = '{where}'")
            a.wait_for_timeout(700)
        a.click("#bell")
        a.wait_for_timeout(300)
        a.click("#bell")
        got = a.evaluate(EMPTY), b.evaluate(EMPTY)
        check("after all that, the browser's storage is empty and it has no cookie",
              all(g == {"local": 0, "session": 0, "cookie": ""} for g in got), got)
        check("no page errors", not errors, errors)
        br.close()
finally:
    call("DELETE", f"/api/sessions/{sid}")
    call("DELETE", f"/api/projects/{pid}")
    call("PATCH", "/api/prefs", {k: None for k in KEYS})

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
