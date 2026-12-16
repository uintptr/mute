"""Text typed without keys, the way an emoji picker types it, on the throwaway mute (tests/test-server,
port 7710): into a terminal, and into a rename box. Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/input_ui.py /tmp/shots [firefox]

A picker that opens its own window (ChromeOS's, GNOME's, macOS's Character Viewer) takes the focus:
the page sees blur and focusout on the focused element, which stays document.activeElement. Opened
by a shortcut, the first keys' keydown reaches the page and their keyup does not. Once it closes,
it types the emoji as an insertText input, which is what Playwright's insert_text does.
"""
import glob
import json
import os
import sys
import urllib.request

from playwright.sync_api import sync_playwright

U = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []
DEACTIVATE = "el => { el.dispatchEvent(new FocusEvent('blur')); el.dispatchEvent(new FocusEvent('focusout', { bubbles: true })); }"


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(U + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def screen(sid):
    return "\n".join(call("GET", f"/api/sessions/{sid}/screen")["lines"])


def name_of(sid):
    return next(s for s in call("GET", "/api/state")["sessions"] if s["id"] == sid)["name"]


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def to_end(page):
    """The caret after the name (End does not move it in a text box on macOS)."""
    page.eval_on_selector("#side input.rename", "el => el.setSelectionRange(el.value.length, el.value.length)")


def rename_box(page, sid):
    page.locator(f'#side .trow.sess[data-sid="{sid}"]').dblclick()
    page.wait_for_selector("#side input.rename", timeout=3000)
    return page.locator("#side input.rename")


sid = call("POST", "/api/sessions", {"name": "inputtest", "cwd": "/tmp"})["id"]
try:
    with sync_playwright() as pw:
        b = launch(pw)
        page = b.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        # A terminal
        page.goto(f"{U}/#/t/{sid}")
        page.wait_for_selector(".xterm", timeout=8000)
        page.wait_for_timeout(1500)
        page.click(".xterm-screen")
        page.keyboard.type("echo ")
        page.keyboard.insert_text("🎉")
        page.wait_for_timeout(600)
        check("terminal: an emoji picked with the mouse is typed", "🎉" in screen(sid), screen(sid).splitlines()[-2:])
        page.keyboard.down("Shift")  # the picker's shortcut: this keydown arrives, its keyup will not
        page.eval_on_selector(".xterm-helper-textarea", DEACTIVATE)  # the picker's window takes the focus
        page.keyboard.insert_text("🎈")
        page.wait_for_timeout(600)
        page.keyboard.up("Shift")
        check("terminal: and one picked after a shortcut too", "🎈" in screen(sid), screen(sid).splitlines()[-2:])
        page.keyboard.type("x")
        page.wait_for_timeout(400)
        check("terminal: typing goes on as before", "🎉🎈x" in screen(sid), screen(sid).splitlines()[-2:])
        page.keyboard.press("Control+c")

        # A rename box, in the Explorer
        page.goto(f"{U}/#/projects")
        box = rename_box(page, sid)
        page.eval_on_selector("#side input.rename", DEACTIVATE)
        page.wait_for_timeout(200)
        check("rename: the box stays open while a picker's window has the focus", box.count() == 1)
        to_end(page)
        page.keyboard.insert_text("🎉")
        page.eval_on_selector("#side input.rename", "el => el.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', keyCode: 229, isComposing: true, bubbles: true }))")
        page.wait_for_timeout(200)
        check("rename: an input method's Enter does not end it", box.count() == 1)
        page.keyboard.press("Enter")
        page.wait_for_timeout(600)
        check("rename: the emoji is in the name", name_of(sid) == "inputtest🎉", name_of(sid))

        box = rename_box(page, sid)
        to_end(page)
        page.keyboard.type("2")
        page.click("#view")  # focus moves elsewhere in the page
        page.wait_for_timeout(600)
        check("rename: a click elsewhere in the page still ends it, and saves", box.count() == 0 and name_of(sid) == "inputtest🎉2", name_of(sid))
        box = rename_box(page, sid)
        page.keyboard.type("zzz")
        page.keyboard.press("Escape")
        page.wait_for_timeout(400)
        check("rename: Escape still leaves it as it was", box.count() == 0 and name_of(sid) == "inputtest🎉2", name_of(sid))
        page.screenshot(path=f"{OUT}/desk-emoji-rename.png")
        check("no page errors", not errors, errors[:3])
        b.close()
finally:
    call("DELETE", f"/api/sessions/{sid}")

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
