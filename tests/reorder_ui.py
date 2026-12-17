"""Reordering sessions, on the throwaway mute (tests/test-server, port 7710): in the Explorer, a
session dropped on the top or bottom half of another goes before or after it, in that one's
project; dropped on a project, it goes last there. The same in a project page's Sessions card and
the Projects page's "Not in a project", and Move up / Move down in a session's menu.
Chromium by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/reorder_ui.py /tmp/shots [firefox]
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


# Project A with a1, a2, a3 (made in that order), project B with b1, and l1, l2 in no project.
pid, sid = {}, {}
for name in ("A", "B"):
    pid[name] = call("POST", "/api/projects", {"name": f"Order {name}"})["id"]
for name, where in (("a1", "A"), ("a2", "A"), ("a3", "A"), ("b1", "B"), ("l1", ""), ("l2", "")):
    sid[name] = call("POST", "/api/sessions", {"project": pid.get(where, ""), "name": name, "cwd": "/tmp"})["id"]
names = {v: k for k, v in sid.items()}


def server_order(p):
    """A project's sessions as the server lists them."""
    pv = next(x for x in call("GET", "/api/state")["projects"] if x["id"] == pid[p])
    return [names.get(s, s) for s in pv["sessions"]]


try:
    with sync_playwright() as pw:
        br = launch(pw)
        page = br.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/projects")
        page.evaluate("localStorage.removeItem('mute.folded')")
        page.reload()

        leaf = lambda n: page.locator(f'#side .trow.sess[data-sid="{sid[n]}"]')
        prow = lambda p: page.locator(f'#side .trow.proj[data-pid="{pid[p]}"]')

        def tree(*only):
            """Our sessions in the Explorer, top to bottom (only those named, when given)."""
            ids = page.locator("#side .trow.sess").evaluate_all("els => els.map(e => e.dataset.sid)")
            got = [names[i] for i in ids if i in names]
            return [n for n in got if not only or n in only]

        def drop(src, target, half):
            """Drag `src` onto the top or bottom half of `target`, and wait for the tree to change."""
            box = target.bounding_box()
            before = tree()
            src.drag_to(target, target_position={"x": box["width"] / 2, "y": box["height"] * (0.2 if half == "top" else 0.8)})
            page.wait_for_function("n => JSON.stringify([...document.querySelectorAll('#side .trow.sess')].map(e => e.dataset.sid)) !== n",
                                   arg=json.dumps([sid[n] for n in before]), timeout=5000)
            page.wait_for_timeout(200)

        leaf("a3").wait_for()
        check("a project lists its sessions as they were made", tree("a1", "a2", "a3") == ["a1", "a2", "a3"], tree())

        # Mid-drag: the line shows where it will go.
        box = leaf("a1").bounding_box()
        leaf("a3").hover()
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.3, steps=8)
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.2, steps=2)
        check("dragging over a session's top half marks a line above it", "drop-before" in (leaf("a1").get_attribute("class") or ""),
              leaf("a1").get_attribute("class"))
        page.screenshot(path=f"{OUT}/reorder-drag-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 700, "height": 420})
        page.mouse.up()
        page.wait_for_timeout(300)
        page.reload()
        leaf("a3").wait_for()
        order = tree("a1", "a2", "a3")
        if order != ["a3", "a1", "a2"]:  # a mouse drag that did not take: do it the plain way
            drop(leaf("a3"), leaf("a1"), "top")
        check("a3 dropped on a1's top half goes first", tree("a1", "a2", "a3") == ["a3", "a1", "a2"], tree())
        check("and the server lists them so", server_order("A") == ["a3", "a1", "a2"], server_order("A"))

        drop(leaf("a3"), leaf("a2"), "bottom")
        check("a3 dropped on a2's bottom half goes last", tree("a1", "a2", "a3") == ["a1", "a2", "a3"], tree())
        drop(leaf("a1"), leaf("a2"), "bottom")
        check("a1 dropped below a2 goes between a2 and a3", server_order("A") == ["a2", "a1", "a3"], server_order("A"))

        drop(leaf("b1"), leaf("a1"), "top")
        check("b1 dropped above a session of A moves into A, at that place", server_order("A") == ["a2", "b1", "a1", "a3"], server_order("A"))
        check("and leaves B", server_order("B") == [], server_order("B"))

        drop(leaf("a1"), prow("B"), "middle")
        drop(leaf("a2"), prow("B"), "middle")
        check("sessions dropped on a project go last there, whenever they were made", server_order("B") == ["a1", "a2"], server_order("B"))

        drop(leaf("l2"), leaf("l1"), "top")
        check("sessions in no project reorder too", tree("l1", "l2") == ["l2", "l1"], tree())
        drop(leaf("l1"), leaf("b1"), "bottom")
        check("one in no project dropped beside a session of A goes into A", server_order("A") == ["b1", "l1", "a3"], server_order("A"))

        # The Session's menu: Move up only when something is above it, Move down only when below.
        def menu_items(n):
            leaf(n).click(button="right")
            m = page.locator(".menu")
            m.wait_for()
            return m, [" ".join(i.split()) for i in m.locator("[role=menuitem]").all_inner_texts()]

        m, items = menu_items("b1")
        check("the first session's menu has Move down, not Move up", "Move down" in items and "Move up" not in items, items)
        m.locator("[data-act=move-session][data-to=down]").click()
        page.wait_for_timeout(500)
        check("Move down puts it below the next one", server_order("A") == ["l1", "b1", "a3"], server_order("A"))
        m, items = menu_items("a3")
        check("the last one's has Move up only", "Move up" in items and "Move down" not in items, items)
        m.locator("[data-act=move-session][data-to=up]").click()
        page.wait_for_timeout(500)
        check("Move up puts it above the one before", server_order("A") == ["l1", "a3", "b1"], server_order("A"))
        m, items = menu_items("l2")
        check("a session alone in its list has neither", not any(i.startswith("Move") for i in items), items)
        page.keyboard.press("Escape")

        # A project page's Sessions card, with the Explorer hidden, so the card is the only list.
        page.goto(f"{BASE}/#/project/{pid['A']}")
        card = lambda n: page.locator(f'#view .rows[data-reorder] > .srow[data-sid="{sid[n]}"]')
        card("b1").wait_for()
        rows = lambda: [names.get(i, i) for i in page.locator("#view .rows[data-reorder] > .srow").evaluate_all("els => els.map(e => e.dataset.sid)")]
        check("the Sessions card lists them in the same order", rows() == ["l1", "a3", "b1"], rows())
        box = card("l1").bounding_box()
        card("b1").drag_to(card("l1"), target_position={"x": box["width"] / 2, "y": box["height"] * 0.2})
        page.wait_for_function("() => document.querySelector('#view .rows[data-reorder] > .srow')?.dataset.sid === '%s'" % sid["b1"], timeout=5000)
        check("a row dropped on the top half of the first goes first there", rows() == ["b1", "l1", "a3"], rows())
        page.screenshot(path=f"{OUT}/reorder-card-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 1400, "height": 500})
        check("no page errors", not errors, errors)
        br.close()
finally:
    for s in sid.values():
        call("DELETE", f"/api/sessions/{s}")
    for p in pid.values():
        call("DELETE", f"/api/projects/{p}")

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
