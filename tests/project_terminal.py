"""A session of a project opens inside the project's page on a wide screen, on the throwaway
mute (tests/test-server, port 7710). Chromium by default, or the browser named second
(firefox needs `playwright install firefox` once). Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/project_terminal.py /tmp/shots [firefox]
"""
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
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" else ""))
    if not ok:
        fails.append(what)


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read() or b"null")


def full(s):
    """Whether the server keeps the session in full screen."""
    return next((x.get("full") for x in call("GET", "/api/state")["sessions"] if x["id"] == s), None)


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
pid = call("POST", "/api/projects", {"name": "Embed", "repo": ROOT})["id"]
sid = call("POST", "/api/sessions", {"project": pid, "name": "embedded-shell"})["id"]
made = [sid]

with sync_playwright() as pw:
    b = getattr(pw, BROWSER).launch()
    page = b.new_page(viewport={"width": 1600, "height": 1000})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}/#/project/{pid}")
    row = page.locator(f'#view .srow[data-sid="{sid}"]')
    row.wait_for()
    row.click()
    page.wait_for_selector("#view .tcard .tslot .xterm", timeout=8000)
    check("a click on the session opens it inside the project", page.evaluate("location.hash") == f"#/project/{pid}/{sid}")
    check("the project page is still there: its title", page.locator("#view h1").inner_text().startswith("Embed"))
    strip, tcard = page.locator("#view .card.watch").bounding_box(), page.locator("#view .tcard").bounding_box()
    check("the project's strip (PR, Wake, Tell it) is above it, as wide as it", strip and strip["y"] + strip["height"] <= tcard["y"]
          and abs(strip["x"] - tcard["x"]) < 2 and abs(strip["width"] - tcard["width"]) < 2, (strip, tcard))
    check("no right-hand column", page.locator("#view .cols > .side").count() == 0)
    check("the side panel stays", page.locator("#side .tree").is_visible())
    check("the Explorer marks the session, not the project",
          page.locator(f'#side .trow.sess[data-sid="{sid}"]').get_attribute("class").find("sel") >= 0
          and "sel" not in page.locator(f'#side .trow.proj[data-pid="{pid}"]').get_attribute("class"))
    main = page.evaluate("[...document.querySelectorAll('#view .cols > .main > *')].map(e => e.className)")
    check("the main column is the strip and the terminal: no Sessions, log or plan", main == ["card watch", "card tcard"], main)
    check("nothing of the project's data is left under it", not page.locator("#view .card", has_text="What happened").count()
          and not page.locator("#view .cardhead", has_text="Sessions").count())
    tb = page.locator("#view .tcard").bounding_box()
    pb = page.locator("#view .page").bounding_box()
    check("the terminal fills the height that is left", tb["height"] > 600 and abs((pb["y"] + pb["height"]) - (tb["y"] + tb["height"]) - 16) <= 2, (tb, pb))
    check("the page itself does not scroll", page.evaluate("(p => p.scrollHeight <= p.clientHeight)(document.querySelector('#view .page'))"))
    page.wait_for_timeout(800)
    page.keyboard.type("echo embedded-$((40+2))")
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('#view .tcard .xterm-rows')?.textContent.includes('embedded-42')", timeout=8000)
    check("typing reaches the shell and its output shows", True)
    page.screenshot(path=f"{OUT}/embedded-{BROWSER}.png")
    gone = []
    for i in range(20):
        page.wait_for_timeout(1000)
        if not page.evaluate("!!document.querySelector('#view .tcard .tslot .xterm')"):
            gone.append(i + 1)
    check("it stays for 20 s on a quiet page (the log's refresh once took it away)", not gone, f"gone at {gone} s")

    # Hide brings the project's data back; the Explorer opens the session again.
    page.locator("#view .tcard a", has_text="Hide").click()
    page.wait_for_timeout(300)
    check("Hide brings back the sessions and the log", page.evaluate("location.hash") == f"#/project/{pid}" and page.locator("#view .tcard").count() == 0
          and page.locator("#view .card", has_text="What happened").count() == 1 and row.count() == 1)
    page.locator(f'#side .trow.sess[data-sid="{sid}"] a.tl').click()
    page.wait_for_selector("#view .tcard .xterm", timeout=5000)
    check("the Explorer opens it inside the project too", page.evaluate("location.hash") == f"#/project/{pid}/{sid}")
    check("the terminal kept its output", "embedded-42" in page.locator("#view .tcard .xterm-rows").text_content())

    # A plugin's page and back: the Explorer's button brings back the terminal that was open.
    ex = page.locator('#activity [data-side="explorer"]')
    for plugin, ready in (("slack", "#view .page.slack"), ("vms", "#view .vtable")):
        page.click(f'#activity [data-side="{plugin}"]')
        page.wait_for_selector(ready, timeout=8000)
        ex.click()
        page.wait_for_selector("#view .tcard .xterm", timeout=5000)
        check(f"{plugin}, then the Explorer's button: the terminal is back in its project",
              page.evaluate("location.hash") == f"#/project/{pid}/{sid}" and page.locator("#side .tree").is_visible()
              and ex.get_attribute("aria-pressed") == "true" and "embedded-42" in page.locator("#view .tcard .xterm-rows").text_content(),
              (page.evaluate("location.hash"), ex.get_attribute("aria-pressed")))
    ex.click()
    page.wait_for_timeout(300)
    check("there, the Explorer's button still hides the panel", not page.locator("#side .tree").is_visible()
          and page.evaluate("location.hash") == f"#/project/{pid}/{sid}")
    ex.click()
    page.wait_for_timeout(300)
    check("and shows it again", page.locator("#side .tree").is_visible())
    page.wait_for_timeout(500)
    page.locator("#view .tcard .xterm").click()
    page.keyboard.type("echo back-$((50+5))")
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('#view .tcard .xterm-rows')?.textContent.includes('back-55')", timeout=8000)
    check("typing still reaches the shell after coming back", True)
    page.locator("#view .tcard a", has_text="Full screen").click()
    page.wait_for_selector("#view .tview .xterm", timeout=5000)
    check("Full screen gives it the whole main area", page.evaluate("location.hash") == f"#/t/{sid}")
    page.screenshot(path=f"{OUT}/full-screen.png")
    page.locator("#view .tview .thead a", has_text="Exit full screen").click()
    page.wait_for_selector("#view .tcard .xterm", timeout=5000)
    check("Exit full screen goes back with the terminal in the page", page.evaluate("location.hash") == f"#/project/{pid}/{sid}")
    page.locator("#view .tcard a", has_text="Full screen").click()
    page.wait_for_selector("#view .tview .xterm", timeout=5000)
    page.locator("#view .tview .thead a", has_text="Embed").click()
    page.wait_for_selector("#view .tcard .xterm", timeout=5000)
    check("so does its project link", page.evaluate("location.hash") == f"#/project/{pid}/{sid}")

    # Full screen is remembered for that session: every link opens it so, until Exit full screen.
    other = call("POST", "/api/sessions", {"project": pid, "name": "other-shell"})["id"]
    made.append(other)
    leaf = lambda s: page.locator(f'#side .trow.sess[data-sid="{s}"] a.tl')
    leaf(other).wait_for()
    page.locator("#view .tcard a", has_text="Full screen").click()
    page.wait_for_selector("#view .tview .xterm", timeout=5000)
    leaf(other).click()
    page.wait_for_selector("#view .tcard .xterm", timeout=5000)
    check("another session still opens inside its project", page.evaluate("location.hash") == f"#/project/{pid}/{other}")
    check("the Explorer's link to the full-screen one is its full screen", leaf(sid).get_attribute("href") == f"#/t/{sid}", leaf(sid).get_attribute("href"))
    leaf(sid).click()
    page.wait_for_selector("#view .tview .xterm", timeout=5000)
    check("back to it from the Explorer: full screen again", page.evaluate("location.hash") == f"#/t/{sid}")
    page.goto(f"{BASE}/#/project/{pid}")
    row.wait_for()
    check("so is its row on the project page", row.get_attribute("href") == f"#/t/{sid}", row.get_attribute("href"))
    page.goto(f"{BASE}/#/project/{pid}/{sid}")
    page.wait_for_selector("#view .tview .xterm", timeout=5000)
    check("an old link to it inside the project opens it full screen", page.evaluate("location.hash") == f"#/t/{sid}")
    page.reload()
    page.wait_for_selector("#view .tview .xterm", timeout=8000)
    check("a reload keeps it", page.evaluate("location.hash") == f"#/t/{sid}" and leaf(sid).get_attribute("href") == f"#/t/{sid}")
    check("the server keeps it, not the browser", full(sid) is True and page.evaluate("localStorage.getItem('mute.full')") is None, full(sid))
    other_browser = b.new_context(viewport={"width": 1600, "height": 1000})
    ob = other_browser.new_page()
    ob.goto(f"{BASE}/#/project/{pid}/{sid}")
    ob.wait_for_function(f"location.hash === '#/t/{sid}'", timeout=8000)
    check("another browser opens it full screen too", ob.evaluate("location.hash") == f"#/t/{sid}")
    other_browser.close()
    page.screenshot(path=f"{OUT}/full-screen-kept-{BROWSER}.png")
    page.locator("#view .tview .thead a", has_text="Exit full screen").click()
    page.wait_for_selector("#view .tcard .xterm", timeout=5000)
    page.wait_for_timeout(500)
    check("Exit full screen stays out of it", page.evaluate("location.hash") == f"#/project/{pid}/{sid}")
    check("and the server knows", full(sid) is False, full(sid))
    leaf(other).click()
    page.wait_for_selector(f"#view .tcard .thead:has-text('other-shell')", timeout=5000)
    leaf(sid).click()
    page.wait_for_function(f"location.hash === '#/project/{pid}/{sid}'", timeout=5000)
    check("and the Explorer opens it inside the project again", page.locator("#view .tcard .xterm").count() == 1)
    call("DELETE", f"/api/sessions/{other}")
    made.remove(other)
    page.locator("#view .tcard a", has_text="Hide").click()
    page.wait_for_timeout(300)
    check("Hide closes it, the session runs on", page.evaluate("location.hash") == f"#/project/{pid}" and any(s["id"] == sid for s in call("GET", "/api/state")["sessions"]))

    # New shell on the project page opens inside it.
    page.locator("#view .card", has_text="Sessions").locator('[data-act="new-shell"]').first.click()
    page.wait_for_function(f"location.hash.startsWith('#/project/{pid}/') && location.hash !== '#/project/{pid}/{sid}'", timeout=8000)
    new = page.evaluate("location.hash").rsplit("/", 1)[1]
    made.append(new)
    page.wait_for_selector("#view .tcard .xterm", timeout=5000)
    check("New shell on the project page opens inside it", True)
    page.locator("#view .tcard a", has_text="Full screen").click()
    page.wait_for_selector("#view .tview .xterm", timeout=5000)
    page.locator("#view .tview [data-act='kill']").click()
    page.locator('#dlg button[value="yes"]').click()
    page.wait_for_function(f"location.hash === '#/project/{pid}'", timeout=5000)
    check("closing it in full screen goes back to the project", page.locator("#view .tcard").count() == 0)
    check("and it is gone from the server, full screen and all", full(new) is None)
    made.remove(new)

    # What a browser kept before the server did (mute.full) goes to the server, then out of the browser.
    old = call("POST", "/api/sessions", {"project": pid, "name": "kept-by-the-browser"})["id"]
    made.append(old)
    page.evaluate(f"localStorage.setItem('mute.full', JSON.stringify(['{old}', 'long-gone', 'x1@nowhere']))")
    page.goto(f"{BASE}/#/project/{pid}")
    page.reload()
    page.wait_for_function("localStorage.getItem('mute.full') !== null && !localStorage.getItem('mute.full').includes('%s')" % old, timeout=8000)
    check("the browser's list goes to the server", full(old) is True, full(old))
    left = json.loads(page.evaluate("localStorage.getItem('mute.full') || '[]'"))
    check("a session gone is forgotten; one on a computer not connected is kept for later", left == ["x1@nowhere"], left)
    page.goto(f"{BASE}/#/project/{pid}/{old}")
    page.wait_for_function(f"location.hash === '#/t/{old}'", timeout=8000)
    check("and it opens full screen", True)
    page.evaluate("localStorage.removeItem('mute.full')")
    check("no page errors", not errors, errors)

    # A phone keeps the full-screen terminal.
    ctx = b.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    ph = ctx.new_page()
    ph.goto(f"{BASE}/#/project/{pid}")
    r = ph.locator(f'#view .srow[data-sid="{sid}"]')
    r.wait_for()
    check("phone: the row opens the terminal on its own", r.get_attribute("href") == f"#/t/{sid}", r.get_attribute("href"))
    ph.goto(f"{BASE}/#/project/{pid}/{sid}")
    ph.wait_for_timeout(800)
    check("phone: a link to it inside the project shows the project", ph.locator("#view .tcard").count() == 0 and ph.locator("#view h1").count() == 1)
    ctx.close()
    b.close()

for s in made:
    call("DELETE", f"/api/sessions/{s}")
call("DELETE", f"/api/projects/{pid}")
print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
