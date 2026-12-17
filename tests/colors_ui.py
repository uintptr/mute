"""A session's colour, on the throwaway mute (tests/test-server, port 7710): set from its menu
(right-click in the Explorer or on a project page's Sessions card) with a swatch, a colour of one's
own, or No colour; its rows and its terminal's bar are tinted with it, on a phone too. The API
takes #rrggbb (any case) or "", nothing else.
Chromium by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/colors_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import sys
import urllib.error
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


def status(method, path, body):
    try:
        call(method, path, body)
        return 200
    except urllib.error.HTTPError as e:
        return e.code


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def color_of(sid):
    return next(s for s in call("GET", "/api/state")["sessions"] if s["id"] == sid).get("color")


pid = call("POST", "/api/projects", {"name": "Colours"})["id"]
sid = {n: call("POST", "/api/sessions", {"project": pid, "name": n, "cwd": "/tmp"})["id"] for n in ("c1", "c2")}

try:
    # The API: #rrggbb in any case, saved lower case; "" for none; anything else refused.
    check("a colour is taken", call("PATCH", f"/api/sessions/{sid['c2']}", {"color": "#38BDF8"})["color"] == "#38bdf8")
    for bad in ("red", "#38bdf", "#38bdf8; background:url(x)", "javascript:x"):
        check(f"{bad!r} is refused", status("PATCH", f"/api/sessions/{sid['c2']}", {"color": bad}) == 400)
    check("a refused colour leaves the one it had", color_of(sid["c2"]) == "#38bdf8", color_of(sid["c2"]))
    check("\"\" takes it away", call("PATCH", f"/api/sessions/{sid['c2']}", {"color": ""})["color"] == "")

    with sync_playwright() as pw:
        br = launch(pw)
        page = br.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/project/{pid}")
        page.evaluate("localStorage.removeItem('mute.folded'); localStorage.removeItem('mute.full')")
        page.reload()
        leaf = lambda n: page.locator(f'#side .trow.sess[data-sid="{sid[n]}"]')
        card = lambda n: page.locator(f'#view .srow[data-sid="{sid[n]}"]')
        leaf("c1").wait_for()
        check("no colour: a plain row", "colored" not in leaf("c1").get_attribute("class"))

        # From the Explorer's menu: a swatch.
        leaf("c1").click(button="right")
        menu = page.locator(".menu")
        menu.wait_for()
        check("the session's menu offers colours", menu.locator(f'.swatches .sw[data-sid="{sid["c1"]}"]').count() == 13,
              menu.locator(".swatches .sw").count())
        page.screenshot(path=f"{OUT}/colors-menu-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 700, "height": 420})
        menu.locator('.sw[data-color="#f472b6"]').click()
        page.wait_for_function("sid => document.querySelector(`#side .trow.sess[data-sid='${sid}']`)?.classList.contains('colored')", arg=sid["c1"], timeout=5000)
        check("a swatch sets it", color_of(sid["c1"]) == "#f472b6", color_of(sid["c1"]))
        check("its Explorer row is tinted with it", "--pc:#f472b6" in leaf("c1").get_attribute("style"), leaf("c1").get_attribute("style"))
        check("and its row in the Sessions card", "colored" in card("c1").get_attribute("class") and "--pc:#f472b6" in (card("c1").get_attribute("style") or ""))
        check("the other session stays plain", "colored" not in leaf("c2").get_attribute("class"))
        bg = lambda loc: loc.evaluate("e => getComputedStyle(e).backgroundColor")
        check("the tint shows", bg(leaf("c1")) != bg(leaf("c2")), (bg(leaf("c1")), bg(leaf("c2"))))

        # The menu again marks the current one.
        leaf("c1").click(button="right")
        menu.wait_for()
        check("the menu marks the colour it has", "on" in menu.locator('.sw[data-color="#f472b6"]').get_attribute("class"))
        page.keyboard.press("Escape")

        # From the Sessions card's menu: a colour of one's own.
        card("c2").click(button="right")
        menu.wait_for()
        menu.locator(f'input[type=color][data-sid="{sid["c2"]}"]').fill("#123abc")
        page.wait_for_function("sid => document.querySelector(`#side .trow.sess[data-sid='${sid}']`)?.classList.contains('colored')", arg=sid["c2"], timeout=5000)
        check("a colour of one's own sets it", color_of(sid["c2"]) == "#123abc", color_of(sid["c2"]))

        # Its terminal's bar, open inside the project's page.
        page.goto(f"{BASE}/#/project/{pid}/{sid['c1']}")
        head = page.locator("#view .thead")
        head.wait_for()
        check("its terminal's bar is tinted", "colored" in head.get_attribute("class") and "--pc:#f472b6" in (head.get_attribute("style") or ""),
              (head.get_attribute("class"), head.get_attribute("style")))
        page.wait_for_timeout(500)
        page.screenshot(path=f"{OUT}/colors-desktop-{BROWSER}.png")

        # No colour.
        leaf("c1").click(button="right")
        menu.wait_for()
        menu.locator(".sw.none").click()
        page.wait_for_function("sid => !document.querySelector(`#side .trow.sess[data-sid='${sid}']`)?.classList.contains('colored')", arg=sid["c1"], timeout=5000)
        check("No colour takes it away", color_of(sid["c1"]) == "", color_of(sid["c1"]))
        check("and its bar is plain again", "colored" not in page.locator("#view .thead").get_attribute("class"))
        check("no page errors", not errors, errors)

        # A phone: its Projects page lists the session tinted, and the terminal's bar too.
        call("PATCH", f"/api/sessions/{sid['c1']}", {"color": "#a3e635"})
        phone = br.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.on("pageerror", lambda e: errors.append(str(e)))
        phone.goto(f"{BASE}/#/projects")
        row = phone.locator(f'.trow.sess[data-sid="{sid["c1"]}"], .srow[data-sid="{sid["c1"]}"]').first
        row.wait_for()
        check("on a phone, its row is tinted", "colored" in row.get_attribute("class"), row.get_attribute("class"))
        phone.screenshot(path=f"{OUT}/colors-phone-{BROWSER}.png")
        phone.goto(f"{BASE}/#/t/{sid['c2']}")
        ph = phone.locator(".thead")
        ph.wait_for()
        check("and its terminal's bar", "colored" in ph.get_attribute("class"))
        phone.wait_for_timeout(500)
        phone.screenshot(path=f"{OUT}/colors-phone-term-{BROWSER}.png")
        check("no page errors on the phone", not errors, errors)
        br.close()
finally:
    for s in sid.values():
        call("DELETE", f"/api/sessions/{s}")
    call("DELETE", f"/api/projects/{pid}")

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
