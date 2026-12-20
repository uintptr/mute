"""Folding in the Explorer, on the throwaway mute (tests/test-server, port 7710): a click on a
project's chevron folds it alone; Alt+click, or its menu, folds or unfolds everything inside it.
A click on its name folds or unfolds it too, and opens its page (not on a phone).
The server keeps the folds (PATCH /api/folds): another browser sees them at once, a new one with
no site data too, and nothing goes in the browser's storage.
Then a session's right-click menu: Rename, Waiting on… / Park, Close.
Chromium by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/fold_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import re
import sys
import urllib.error
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
os.makedirs(OUT, exist_ok=True)
fails = []
FOLD, UNFOLD = re.compile(r"^Fold everything inside"), re.compile(r"^Unfold everything inside")  # has_text alone is a substring, any case


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def unfold_all():
    f = call("GET", "/api/state")["folds"]
    call("PATCH", "/api/folds", {"projects": {i: False for i in f["projects"]}, "hosts": {h: False for h in f["hosts"]}})


def refused(body):
    try:
        call("PATCH", "/api/folds", body)
        return None
    except urllib.error.HTTPError as e:
        return e.code


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


# Top › (Mid › Deep), Side; a session in each, so each can fold. Lone has no sub-project.
pid, sid = {}, {}
for name, parent in (("Top", ""), ("Mid", "Top"), ("Deep", "Mid"), ("Side", "Top"), ("Lone", "")):
    pid[name] = call("POST", "/api/projects", {"name": f"Fold {name}", "parent": pid.get(parent, "")})["id"]
    sid[name] = call("POST", "/api/sessions", {"project": pid[name], "name": f"in-{name.lower()}", "cwd": "/tmp"})["id"]

try:
    with sync_playwright() as pw:
        br = launch(pw)
        page = br.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        unfold_all()
        page.goto(f"{BASE}/#/projects")

        prow = lambda n: page.locator(f'#side .trow.proj[data-pid="{pid[n]}"]')
        srow = lambda n: page.locator(f'#side .trow.sess[data-sid="{sid[n]}"]')
        chev = lambda n: prow(n).locator("button.tw")
        shown = lambda *ns: all(prow(n).count() == 1 for n in ns)
        hidden = lambda *ns: all(prow(n).count() == 0 for n in ns)
        # The server's folds, once this page's last fold is there (a snapshot agreed: foldWant empty).
        stored = lambda: (page.wait_for_function("foldWant.size === 0", timeout=5000), set(call("GET", "/api/state")["folds"]["projects"]))[1]
        srow("Deep").wait_for()
        check("everything starts open", shown("Top", "Mid", "Deep", "Side") and srow("Deep").count() == 1)
        check("a project with sub-projects says what Alt+click does", "Alt+click" in (chev("Top").get_attribute("title") or ""))
        check("one with none does not", not chev("Lone").get_attribute("title"), chev("Lone").get_attribute("title"))

        chev("Top").click(modifiers=["Alt"])
        page.wait_for_timeout(200)
        check("Alt+click folds it and everything inside", hidden("Mid", "Deep", "Side") and {pid["Top"], pid["Mid"], pid["Deep"], pid["Side"]} <= stored(), stored())
        check("the server keeps them, not the browser", page.evaluate("localStorage.length") == 0)
        fresh = br.new_context(viewport={"width": 1400, "height": 900}).new_page()  # no site data
        fresh.goto(f"{BASE}/#/projects")
        fresh.locator(f'#side .trow.proj[data-pid="{pid["Top"]}"]').wait_for()
        check("a browser with no site data has the same folds",
              all(fresh.locator(f'#side .trow.proj[data-pid="{pid[n]}"]').count() == 0 for n in ("Mid", "Deep", "Side")))
        chev("Top").click()
        page.wait_for_timeout(200)
        check("a click then opens it alone: its sub-projects stay folded",
              shown("Mid", "Side") and hidden("Deep") and srow("Top").count() == 1 and srow("Side").count() == 0
              and chev("Mid").get_attribute("aria-expanded") == "false")
        page.screenshot(path=f"{OUT}/fold-inside-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 400, "height": 400})
        chev("Top").click()
        page.wait_for_timeout(200)
        chev("Top").click(modifiers=["Alt"])
        page.wait_for_timeout(200)
        check("Alt+click on a folded one unfolds everything inside", shown("Mid", "Deep", "Side") and srow("Deep").count() == 1
              and not ({pid["Top"], pid["Mid"], pid["Deep"], pid["Side"]} & stored()), stored())
        fresh.locator(f'#side .trow.sess[data-sid="{sid["Deep"]}"]').wait_for(timeout=3000)
        check("another browser follows at once", all(fresh.locator(f'#side .trow.proj[data-pid="{pid[n]}"]').count() == 1 for n in ("Mid", "Deep", "Side")))
        fresh.context.close()
        check("the API refuses what isn't true or false", refused({"projects": {pid["Lone"]: "yes"}}) == 400
              and refused({"hosts": ["x"]}) == 400 and pid["Lone"] not in stored())
        call("PATCH", "/api/folds", {"projects": {"gone-long-ago": True, "x1@nowhere": True}})
        check("…and forgets projects that are gone, here or with their computer", not ({"gone-long-ago", "x1@nowhere"} & stored()), stored())

        def menu(name):
            prow(name).locator("a.tl").click(button="right")
            m = page.locator(".menu")
            m.wait_for()
            return m

        m = menu("Top")
        check("its menu: Fold everything inside, nothing to unfold", m.locator("button", has_text=FOLD).count() == 1
              and m.locator("button", has_text=UNFOLD).count() == 0)
        m.locator("button", has_text=FOLD).click()
        page.wait_for_timeout(200)
        check("which folds them all", hidden("Mid", "Deep", "Side") and chev("Top").get_attribute("aria-expanded") == "false")
        page.reload()
        prow("Top").wait_for()
        check("a reload keeps them folded", hidden("Mid", "Deep", "Side"))
        m = menu("Top")
        check("then: Unfold everything inside", m.locator("button", has_text=UNFOLD).count() == 1
              and m.locator("button", has_text=FOLD).count() == 0)
        m.locator("button", has_text=UNFOLD).click()
        page.wait_for_timeout(200)
        check("which opens them all", shown("Mid", "Deep", "Side") and srow("Deep").count() == 1)
        chev("Mid").click()
        page.wait_for_timeout(200)
        m = menu("Top")
        check("partly folded: both", m.locator("button", has_text=FOLD).count() == 1
              and m.locator("button", has_text=UNFOLD).count() == 1)
        page.screenshot(path=f"{OUT}/fold-menu-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 600, "height": 520})
        page.keyboard.press("Escape")
        page.wait_for_timeout(100)
        m = menu("Lone")
        check("a project without sub-projects has neither", m.locator("button", has_text="everything inside").count() == 0)
        page.keyboard.press("Escape")

        # A click on a project's name folds or unfolds it, and opens its page, as in VS Code
        # (asked for on 2026-12-18).
        name = lambda n: prow(n).locator("a.tl")
        where = lambda: page.evaluate("location.hash")
        name("Mid").click()
        page.wait_for_timeout(200)
        check("a click on a folded project's name unfolds it", shown("Deep") and chev("Mid").get_attribute("aria-expanded") == "true")
        check("…and opens its page", where() == f"#/project/{pid['Mid']}", where())
        name("Mid").click()
        page.wait_for_timeout(200)
        check("a second click folds it again, its page still shown", hidden("Deep") and pid["Mid"] in stored() and where() == f"#/project/{pid['Mid']}", where())
        name("Top").click(modifiers=["Alt"])
        page.wait_for_timeout(200)
        check("Alt+click on the name folds everything inside", hidden("Mid", "Deep", "Side") and {pid["Top"], pid["Mid"], pid["Side"]} <= stored(), stored())
        check("…without following the link", where() == f"#/project/{pid['Mid']}", where())
        name("Top").click(modifiers=["Alt"])
        page.wait_for_timeout(200)
        check("and unfolds everything inside again", shown("Mid", "Deep", "Side") and not ({pid["Top"], pid["Mid"], pid["Deep"], pid["Side"]} & stored()), stored())
        name("Lone").dblclick()
        prow("Lone").locator("input.rename").wait_for(timeout=3000)
        check("a double-click renames, and leaves it as it was (open)", pid["Lone"] not in stored(), stored())
        page.keyboard.press("Escape")
        # Two clicks inside the system's double-click time but slower than a quick double-click
        # (asked for on 2026-12-18): two folds, no rename.
        prow("Lone").locator("input.rename").wait_for(state="detached", timeout=3000)
        page.evaluate("window.dbls = 0; document.addEventListener('dblclick', () => window.dbls++, true)")
        box = name("Lone").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.up()
        page.wait_for_timeout(350)
        page.mouse.down(click_count=2)  # as the system says it, within its double-click time
        page.mouse.up(click_count=2)
        page.wait_for_timeout(300)
        dbls = page.evaluate("window.dbls")
        check("two clicks 350 ms apart, a double-click for the system: no rename, folded and unfolded",
              dbls == 1 and prow("Lone").locator("input.rename").count() == 0 and pid["Lone"] not in stored()
              and srow("Lone").count() == 1, (dbls, stored()))
        page.mouse.down()
        page.mouse.up()
        page.wait_for_timeout(120)
        page.mouse.down(click_count=2)
        page.mouse.up(click_count=2)
        check("120 ms apart: a rename", prow("Lone").locator("input.rename").count() == 1 and pid["Lone"] not in stored(), stored())
        page.keyboard.press("Escape")
        empty = call("POST", "/api/projects", {"name": "Fold Empty"})["id"]
        pid["Empty"] = empty
        prow("Empty").wait_for()
        name("Empty").click()
        page.wait_for_timeout(200)
        check("a project with nothing inside: opened, not marked folded", where() == f"#/project/{empty}" and empty not in stored(), stored())
        page.screenshot(path=f"{OUT}/fold-click-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 600, "height": 400})

        phone = br.new_page(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True)
        phone.goto(f"{BASE}/#/projects")
        phone.wait_for_function("S.now > 0")
        before = stored()
        phone.locator(f'.trow.proj[data-pid="{pid["Top"]}"] a.tl').tap()
        phone.wait_for_timeout(300)
        check("phone: a tap opens the project, folding nothing",
              phone.evaluate("location.hash") == f"#/project/{pid['Top']}" and stored() == before,
              phone.evaluate("location.hash"))
        phone.close()

        # A session's menu: Rename, Waiting on… / Park (or back), and Close.
        def smenu(name):
            srow(name).locator("a.tl").click(button="right")
            m = page.locator(".menu")
            m.wait_for()
            return m

        bucket = lambda name: next(s for s in call("GET", "/api/state")["sessions"] if s["id"] == sid[name])["bucket"]
        m = smenu("Lone")
        items = [" ".join(i.split()) for i in m.locator("[role=menuitem]").all_inner_texts()]
        check("a session's menu: rename, waiting on, park, close", items == ["Rename F2", "Waiting on…", "Park", "Close…"], items)
        m.locator("[data-act=pin]").click()
        page.wait_for_timeout(500)
        check("Park parks it", bucket("Lone") == "parked", bucket("Lone"))
        m = smenu("Lone")
        m.locator("[data-act=unpin]", has_text="Back from parked").click()
        page.wait_for_timeout(500)
        check("and Back from parked brings it back", bucket("Lone") != "parked", bucket("Lone"))
        smenu("Lone").locator("[data-act=rename-session]").click()
        box = srow("Lone").locator("input.rename")
        box.wait_for(timeout=3000)
        check("Rename gives the name's box in the tree", box.input_value() == "in-lone")
        page.keyboard.press("Escape")
        smenu("Lone").locator("[data-act=kill]").click()
        page.locator('#dlg button[value="yes"]').click()
        srow("Lone").wait_for(state="detached", timeout=5000)
        check("Close… asks, then closes it", all(s["id"] != sid["Lone"] for s in call("GET", "/api/state")["sessions"]))
        sid.pop("Lone")
        page.goto(f"{BASE}/#/project/{pid['Top']}")
        row = page.locator(f'#view .srow[data-sid="{sid['Top']}"]')
        row.click(button="right")
        m = page.locator(".menu")
        m.wait_for()
        check("a project page's session row has the menu too, renaming in a dialog",
              m.locator("[data-act=rename]").count() == 1 and m.locator("[data-act=kill]").count() == 1)
        page.screenshot(path=f"{OUT}/session-menu-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 1000, "height": 500})
        page.keyboard.press("Escape")
        check("no page errors", not errors, errors)
        br.close()
finally:
    unfold_all()
    for s in sid.values():
        call("DELETE", f"/api/sessions/{s}")
    for name in ("Deep", "Mid", "Side", "Top", "Lone", "Empty"):
        if name in pid:
            call("DELETE", f"/api/projects/{pid[name]}")

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
