"""The bell's "Push to my phone" switch on the throwaway mute (tests/test-server, port 7710): on at
first; turned off, the bell is crossed out, the server says off, another browser sees it at once
and a reload keeps it; turned on again, all as before. Chromium by default, or the browser named
second. Pictures of the panel (desktop, off; phone, on) go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/push_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import sys
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []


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


BELL = """() => { const b = document.querySelector('#bell'), shown = s => getComputedStyle(b.querySelector(s)).display !== 'none';
  const sw = document.querySelector('#notes .npush input');
  return { off: b.classList.contains('off'), on_icon: shown('.b-on'), off_icon: shown('.b-off'), title: b.title,
           checked: sw ? sw.checked : null, disabled: sw ? sw.disabled : null,
           text: document.querySelector('#notes .npush .muted')?.textContent ?? null }; }"""


def bell_is(page, off):
    page.wait_for_function("off => document.querySelector('#bell').classList.contains('off') === off", arg=off, timeout=5000)
    return page.evaluate(BELL)


if call("GET", "/api/state")["push"]["why"]:
    sys.exit("the test server can't push: " + call("GET", "/api/state")["push"]["why"])
call("PATCH", "/api/notifications", {"push": True})
try:
    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page(viewport={"width": 1300, "height": 800})
        page.goto(BASE + "/#/projects")
        page.wait_for_function("S.now > 0")
        b = page.evaluate(BELL)
        check("on at first: the plain bell", not b["off"] and b["on_icon"] and not b["off_icon"] and b["title"] == "Notifications", b)
        page.click("#bell")
        page.wait_for_selector("#notes .npush input")
        b = page.evaluate(BELL)
        check("the panel's switch is on and says when", b["checked"] and not b["disabled"] and b["text"] == "after 9 s unread", b)

        other = browser.new_page(viewport={"width": 1300, "height": 800})
        other.goto(BASE + "/#/projects")
        other.wait_for_function("S.now > 0")

        page.click("#notes .npush label")
        b = bell_is(page, True)
        check("turned off: the bell is crossed out", b["off_icon"] and not b["on_icon"], b)
        check("…its title says so", b["title"] == "Notifications (not pushed to your phone)", b)
        check("…the switch is off and says notes stay", b["checked"] is False and b["text"] == "off: notes stay here", b)
        page.wait_for_function("document.querySelector('#toast').textContent === 'Not pushing to your phone'", timeout=3000)
        check("…and the server says off", call("GET", "/api/state")["push"]["on"] is False)
        page.screenshot(path=f"{OUT}/push-off.png")
        b = bell_is(other, True)
        check("another browser sees it at once", b["off_icon"], b)

        page.reload()
        page.wait_for_function("S.now > 0")
        b = bell_is(page, True)
        check("a reload keeps it off", b["off_icon"], b)
        page.click("#bell")
        page.wait_for_selector("#notes .npush input")
        check("…the switch too", page.evaluate(BELL)["checked"] is False)

        page.click("#notes .npush label")
        b = bell_is(page, False)
        check("turned on again: the plain bell", b["on_icon"] and not b["off_icon"] and b["checked"], b)
        check("…and the server says on", call("GET", "/api/state")["push"]["on"] is True)
        check("…another browser too", not bell_is(other, False)["off"])

        phone = browser.new_page(viewport={"width": 390, "height": 760}, is_mobile=BROWSER != "firefox", has_touch=True)
        phone.goto(BASE + "/#/inbox")
        phone.wait_for_function("S.now > 0")
        phone.click("#bell")
        phone.wait_for_selector("#notes .npush input")
        # The row itself: the heading's Clear read sticks out 4 px at 390 px, with or without it.
        fit = phone.evaluate("""() => { const n = document.querySelector('#notes .npush'), r = n.getBoundingClientRect();
          return { over: n.scrollWidth - n.clientWidth, right: Math.max(...[...n.querySelectorAll('label, .muted')].map(e => e.getBoundingClientRect().right)) - r.right }; }""")
        check("on a phone the switch fits the panel", fit["over"] <= 0 and fit["right"] <= 0, fit)
        phone.screenshot(path=f"{OUT}/push-phone.png")
        browser.close()
finally:
    call("PATCH", "/api/notifications", {"push": True})
print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
