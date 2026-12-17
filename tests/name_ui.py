"""This computer's name in mute (the top bar's "mute <name>"), set from the page.

    uv run --no-project --with playwright==1.63.0 python -I tests/name_ui.py /tmp/shots [firefox]

Runs its own throwaway mute on port 7719 (its own state and config in /tmp; never 1984), since it
restarts it. Other computers go through tests/fake/ssh; the one added is `unreachable`, which
never connects.
- PATCH /api/here: a name, spaces squeezed; refused: not text, over 40 characters, a control
  character, another computer's name; empty gives back the hostname. Adding a computer with this
  one's new name is refused too.
- The page: the top bar, the tab's title, the status bar and "Projects @ <name>" follow it.
  Double-click the name: Enter saves, Escape cancels, empty gives back the hostname; F2 and
  focus leaving save. "Rename this computer…" in the heading's menu asks in a dialog.
- A second browser sees it; it is kept through a restart, in state/settings.json.
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

PORT = 7719
BASE = f"http://127.0.0.1:{PORT}"
ROOT = Path(__file__).resolve().parent.parent
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    """(status, reply): the reply's JSON, or its text when refused."""
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def state():
    return call("GET", "/api/state")[1]


def up():
    try:
        urllib.request.urlopen(BASE + "/api/state", timeout=2)
        return True
    except Exception:
        return False


def start():
    if up():
        sys.exit(f"something already answers on {PORT}")
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(st), "--config", str(cfg),
                             "--log", str(tmp / "mute.log")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(120):
        if up():
            return proc
        time.sleep(0.5)
    sys.exit("mute did not start; see " + str(tmp / "mute.log"))


def stop(proc):
    proc.terminate()  # uv, which passes it on to server.py
    proc.wait(timeout=30)
    for _ in range(40):
        if not up():
            return
        time.sleep(0.25)


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def shown(page):
    """What the page calls this computer: the top bar, the tab's title, the status bar, the Explorer's heading."""
    return page.evaluate("""() => ({
      top: document.querySelector('#host')?.textContent,
      title: document.title.replace(/^\\(\\d+\\) /, ''),
      status: document.querySelector('#status .sb.host')?.textContent,
      heading: document.querySelector("#side .tsec.host[data-host=''] .hn")?.textContent,
    })""")


def wait_name(page, name, timeout=6000):
    try:
        page.wait_for_function("n => document.querySelector('#host')?.textContent === n", arg=name, timeout=timeout)
        return True
    except Exception:
        return False


tmp = Path(tempfile.mkdtemp(prefix="mute-nm.", dir="/tmp"))
st, cfg = tmp / "state", tmp / "config.toml"
cfg.write_text(f'[ntfy]\npush_cmd = ""\n[remote]\nssh = "{ROOT}/tests/fake/ssh"\ndir = ".mute-far"\nclaude_version = "none"\n')
proc = start()
try:
    s0 = state()
    host = s0["host"]
    check("at first the name is the hostname", s0.get("name") == host, s0.get("name"))

    # The API.
    code, r = call("PATCH", "/api/here", {"name": "  Studio   Mac "})
    check("a name, spaces squeezed", code == 200 and r["name"] == "Studio Mac" and state()["name"] == "Studio Mac", (code, r))
    check("the hostname stays as it was", state()["host"] == host)
    for bad, why in ((5, "not text"), ("x" * 41, "41 characters"), ("a\x07b", "a control character")):
        code, r = call("PATCH", "/api/here", {"name": bad})
        check(f"refused: {why}", code == 400, (code, r))
    check("the refusals changed nothing", state()["name"] == "Studio Mac")
    code, r = call("POST", "/api/hosts", {"name": "unreachable", "ssh": "unreachable"})
    check("a computer added (it never connects)", code == 200, (code, r))
    code, r = call("PATCH", "/api/here", {"name": "Unreachable"})
    check("refused: another computer's name, in any case", code == 409, (code, r))
    call("PATCH", "/api/here", {"name": "far-box"})
    code, r = call("POST", "/api/hosts", {"name": "far-box", "ssh": "unreachable"})
    check("adding a computer with this one's name is refused", code == 400 and "own name" in r, (code, r))
    code, r = call("PATCH", "/api/here", {"name": ""})
    check("empty gives back the hostname", code == 200 and r["name"] == host, (code, r))
    check("…and leaves no name in settings.json", "name" not in json.loads((st / "settings.json").read_text()))
    call("PATCH", "/api/here", {"name": "Studio Mac"})

    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/projects")
        page.wait_for_selector("#side .tsec.host")
        got = shown(page)
        check("the top bar, title, status bar and heading show it",
              got == {"top": "Studio Mac", "title": "mute · Studio Mac", "status": "Studio Mac", "heading": "Studio Mac"}, got)
        check("the top bar's tooltip gives the hostname too", host in (page.get_attribute("#host", "title") or ""))
        check("the name is no longer inside the home link", page.locator(".brand #host").count() == 0)

        # Double-click: Enter saves.
        page.dblclick("#host")
        box = page.locator("#host input.rename")
        box.wait_for(timeout=3000)
        check("double-click gives a box with the name, selected",
              box.input_value() == "Studio Mac" and page.evaluate("() => { const i = document.querySelector('#host input'); return i.selectionStart === 0 && i.selectionEnd === i.value.length && document.activeElement === i }"))
        box.fill("Laptop Two")
        page.screenshot(path=f"{OUT}/name-box.png", clip={"x": 0, "y": 0, "width": 700, "height": 120})
        box.press("Enter")
        check("Enter saves", wait_name(page, "Laptop Two") and state()["name"] == "Laptop Two", state()["name"])
        check("…the hash did not move (no home link followed)", page.evaluate("location.hash") == "#/projects", page.evaluate("location.hash"))
        page.wait_for_function("() => document.title.endsWith('mute · Laptop Two')", timeout=5000)
        got = shown(page)
        check("everything follows", set(got.values()) == {"Laptop Two", "mute · Laptop Two"}, got)
        page.screenshot(path=f"{OUT}/name-top.png", clip={"x": 0, "y": 0, "width": 700, "height": 300})

        # Escape cancels.
        page.dblclick("#host")
        box.wait_for(timeout=3000)
        box.fill("nope")
        box.press("Escape")
        page.wait_for_timeout(500)
        check("Escape cancels", shown(page)["top"] == "Laptop Two" and state()["name"] == "Laptop Two")

        # F2, then focus moving elsewhere saves.
        page.focus("#host")
        page.keyboard.press("F2")
        box.wait_for(timeout=3000)
        box.fill("Desk")
        page.click(".jump")
        check("F2, then focus leaving, saves", wait_name(page, "Desk") and state()["name"] == "Desk", state()["name"])
        page.keyboard.press("Escape")

        # Empty: the hostname.
        page.dblclick("#host")
        box.wait_for(timeout=3000)
        box.fill("")
        box.press("Enter")
        check("empty gives back the hostname", wait_name(page, host) and state()["name"] == host, state()["name"])

        # Too long: refused, said so.
        page.dblclick("#host")
        box.wait_for(timeout=3000)
        check("the box takes 40 characters at most", box.get_attribute("maxlength") == "40")
        box.press("Escape")

        # The heading's menu.
        page.click("#side .tsec.host[data-host=''] [data-act=host-menu]")
        item = page.locator(".menu [data-act=rename-here]")
        check("the heading's menu has Rename this computer…", item.count() == 1)
        item.click()
        page.wait_for_selector("dialog[open] input[name=v]")
        check("the dialog has the name in it", page.input_value("dialog[open] input[name=v]") == host)
        page.fill("dialog[open] input[name=v]", "Kitchen")
        page.click("dialog[open] button[value=ok]")
        check("the dialog renames it", wait_name(page, "Kitchen") and state()["name"] == "Kitchen", state()["name"])
        check("the Explorer's heading follows", page.locator("#side .tsec.host[data-host=''] .hn").inner_text() == "Kitchen")
        page.screenshot(path=f"{OUT}/name-explorer.png")

        other = browser.new_page(viewport={"width": 1440, "height": 900})
        other.goto(f"{BASE}/#/projects")
        check("a second browser sees it", wait_name(other, "Kitchen"))
        other.close()

        phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.on("pageerror", lambda e: errors.append(str(e)))
        phone.goto(f"{BASE}/#/projects")
        phone.wait_for_selector("#side .tsec.host, .tsec.host")
        check("phone: the top bar hides the name, as before", not phone.is_visible("#host"))
        check("phone: the heading shows it", phone.locator(".tsec.host[data-host=''] .hn").first.inner_text() == "Kitchen")
        phone.close()
        check("no page errors", not errors, errors)

        # Kept through a restart.
        stop(proc)
        proc = start()
        check("kept through a restart", state()["name"] == "Kitchen", state()["name"])
        page.reload()
        check("…and shown after it", wait_name(page, "Kitchen"))
        browser.close()
finally:
    try:
        call("DELETE", "/api/hosts/unreachable")
    except Exception:
        pass
    stop(proc)
    shutil.rmtree(tmp, ignore_errors=True)

print("ALL OK" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
