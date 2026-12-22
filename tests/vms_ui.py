"""The VMs plugin's page parts, on the throwaway mute (tests/test-server, port 7710), whose
[plugins.vms] runs tests/fake/vmtop.py, and its gcloud tests/fake/bin/gcloud (searches logged
in <test dir>/gcloud.log). Desktop and phone; screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/vms_ui.py /tmp/vms-shots [firefox]
"""
import atexit
import glob
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

U = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = "firefox" if "firefox" in sys.argv[2:] else "chromium"
os.makedirs(OUT, exist_ok=True)
exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
             + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))[-1]
fails = 0
GCLOUD_LOG = os.path.join(max(glob.glob("/tmp/mute-test.*/"), key=os.path.getmtime), "gcloud.log")


def set_prefs(**prefs):
    """What the page remembers is the server's (PATCH /api/prefs), not the browser's."""
    req = urllib.request.Request(U + "/api/prefs", method="PATCH", data=json.dumps(prefs).encode(),
                                 headers={"Content-Type": "application/json"})
    urllib.request.urlopen(req).read()


def side_hidden(page):
    """The side panel is out of the way (the VMs page has the whole width)."""
    return page.evaluate("document.body.classList.contains('side-hidden')") and not page.locator("#side").is_visible()


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra else ""))



def reset_side():
    """The side panel's view, width and hidden state are the server's (2026-12-19), shared by
    every test on the test server: put them back, so a test after this one finds the Explorer."""
    urllib.request.urlopen(urllib.request.Request(U + "/api/prefs", method="PATCH", headers={"Content-Type": "application/json"},
                                                  data=json.dumps({"side": None, "sideHidden": None, "sideWidth": None}).encode())).read()


reset_side()
atexit.register(reset_side)  # crashed too

with sync_playwright() as pw:
    br = pw.firefox.launch() if BROWSER == "firefox" else pw.chromium.launch(executable_path=exe)

    # ---- desktop
    ctx = br.new_context(viewport={"width": 1500, "height": 900})
    page = ctx.new_page()
    errors, polls = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.on("request", lambda r: "/api/plugins/vms" in r.url and polls.append(time.time()))
    page.goto(U + "/#/inbox")
    b = page.locator('#activity [data-side="vms"]')
    b.wait_for(timeout=5000)
    check("activity button added, under the Explorer and Files (no Inbox or Sessions by state)",
          page.evaluate("""() => { const bs = [...document.querySelectorAll('#activity [data-side]')].map(b => b.dataset.side); return bs.join(','); }""").startswith("explorer,files,vms"))
    check("no polling while the VMs are not shown", not polls)
    b.click()
    page.wait_for_selector(".vtable tr.vm", timeout=10000)
    check("button opens #/vms", page.evaluate("location.hash") == "#/vms")
    check("button is on", b.get_attribute("aria-pressed") == "true")
    rows = page.locator(".vtable tr.vm")
    check("5 VM rows", rows.count() == 5, rows.count())
    groups = page.locator(".vtable tr.vgroup").all_inner_texts()
    check("groups: Google Cloud, bender, max", len(groups) == 3 and "Google Cloud" in groups[0] and "bender" in groups[1] and "max" in groups[2], groups)
    check("max not answering note", "is the Mac asleep" in page.inner_text(".vms"))
    check("the table has the whole width: no side panel", side_hidden(page))
    check("no other activity button is on", page.locator('#activity [data-side][aria-pressed="true"]').count() == 1)
    check("sparklines drawn", page.locator(".vtable .spark svg").count() >= 7, page.locator(".vtable .spark svg").count())
    check("incomplete price marked +", "+" in page.inner_text(".vtable tfoot"))
    check("tiles", page.locator(".vtile").count() == 4)
    check("status bar says running", "running" in page.inner_text("#status"), page.inner_text("#status"))
    page.screenshot(path=f"{OUT}/desk-table.png")
    rows.nth(0).click()
    page.wait_for_selector(".vmore .vdetail", timeout=3000)
    check("row opens its detail", "#/vms/101" == page.evaluate("location.hash"))
    check("detail has ssh", "alice@203.0.113.10" in page.inner_text(".vmore"))
    check("detail has big graphs", page.locator(".vmore .spark.big").count() >= 2)
    check("detail: the owner and its label", "alice owner label alice-1f2e" in page.inner_text(".vmore"), page.inner_text(".vmore .vfacts"))
    page.screenshot(path=f"{OUT}/desk-detail.png")
    page.locator(".vtable tr.vm", has_text="u24-arm-spot").click()
    try:  # the audit log's answer can take a poll or two
        page.wait_for_function("location.hash === '#/vms/103' && document.querySelector('.vmore')?.innerText.includes('carol@example.com')", timeout=10000)
    except PlaywrightTimeout:
        pass  # the check below says what was there
    check("detail: who created it, from the audit log", "carol@example.com created it, says the audit log" in page.inner_text(".vmore"), page.inner_text(".vmore .vfacts"))
    page.locator(".vtable tr.vm", has_text="u24-arm-spot").click()
    page.wait_for_timeout(300)
    check("clicking it again closes it", page.evaluate("location.hash") == "#/vms" and page.locator(".vmore").count() == 0)

    # Row height: drag the bottom edge of a row; every row follows, and the graphs grow.
    heights = lambda: page.evaluate("[...document.querySelectorAll('.vtable tr.vm')].map(r => Math.round(r.getBoundingClientRect().height))")
    graph_h = lambda: page.evaluate("Math.max(...[...document.querySelectorAll('.vtable .spark svg')].map(s => s.getBoundingClientRect().height))")
    before = heights()
    box = page.locator(".vtable tr.vm").nth(1).bounding_box()
    edge_y = box["y"] + box["height"] - 2
    page.mouse.move(box["x"] + 300, edge_y)
    check("resize: the edge says so", "edge" in (page.get_attribute(".vtable", "class") or ""))
    page.mouse.down()
    page.mouse.move(box["x"] + 300, edge_y + 30, steps=5)
    page.mouse.move(box["x"] + 300, edge_y + 60, steps=5)
    page.mouse.up()
    page.wait_for_timeout(300)
    after = heights()
    check("resize: every row is taller", all(a >= b + 50 for a, b in zip(after, before)) and len(set(after)) == 1, f"{before} -> {after}")
    check("resize: graphs grew, with their time axis", graph_h() > 40 and page.locator(".vtable .spark.big .axis").count() >= 4, graph_h())
    check("resize: the drag did not open a VM", page.evaluate("location.hash") == "#/vms" and page.locator(".vmore").count() == 0)
    page.screenshot(path=f"{OUT}/desk-tall.png")
    page.reload()
    page.wait_for_selector(".vtable tr.vm", timeout=10000)
    check("resize: kept after a reload", heights()[0] == after[0], heights()[0])
    box = page.locator(".vtable tr.vm").nth(0).bounding_box()
    page.mouse.dblclick(box["x"] + 300, box["y"] + box["height"] - 2)
    page.wait_for_timeout(300)
    check("resize: double-click on the edge goes back", heights()[0] == before[0], heights()[0])
    check("resize: and opened nothing", page.evaluate("location.hash") == "#/vms")

    # Columns: the OS as Platform / Arch / Version; a heading sorts; its edge resizes.
    heads = lambda: page.evaluate("[...document.querySelectorAll('.vtable thead th')].map(t => t.querySelector('.vsort').firstChild.textContent)")
    check("columns: Owner, Platform, Arch, Version after Name, no OS", heads()[:5] == ["Name", "Owner", "Platform", "Arch", "Version"] and "OS" not in heads(), heads())
    os_cells = page.evaluate("""() => Object.fromEntries([...document.querySelectorAll('.vtable tr.vm')].map(r =>
        [r.querySelector('.vname').textContent, [...r.cells].slice(2, 5).map(c => c.innerText.trim())]))""")
    check("columns: Windows Server 2025 is Windows / x86_64 / Server 2025", os_cells.get("w2025-x64-bob") == ["Windows", "x86_64", "Server 2025"], os_cells)
    check("columns: Debian 12 is Linux / x86_64 / Debian 12", os_cells.get("deb12-x64-alice") == ["Linux", "x86_64", "Debian 12"])
    check("columns: a UTM VM that only says Windows has no version", os_cells.get("hlk-win11-arm64") == ["Windows", "arm64", ""], os_cells.get("hlk-win11-arm64"))
    # Owner: the owner label (a session's four hex digits left out), the owner a UTM VM's name
    # ends with, or the account that created it, from the audit log (the fake gcloud).
    owner_cells = """() => Object.fromEntries([...document.querySelectorAll('.vtable tr.vm')].map(r =>
        [r.querySelector('.vname').textContent, [r.cells[1].innerText.trim(), r.cells[1].querySelector('[title]')?.title || '']]))"""
    try:
        page.wait_for_function(f"({owner_cells})()['u24-arm-spot'][0] === 'carol'", timeout=10000)
    except PlaywrightTimeout:
        pass  # the checks below say what was there
    owners = page.evaluate(owner_cells)
    check("owner: from the label, without the session's hex", owners.get("deb12-x64-alice") == ["alice", "alice-1f2e: its owner label"], owners.get("deb12-x64-alice"))
    check("owner: a label without a session", owners.get("w2025-x64-bob", [""])[0] == "bob", owners.get("w2025-x64-bob"))
    check("owner: no label, so who created it, from the audit log", owners.get("u24-arm-spot") == ["carol", "carol@example.com: created it, says the audit log"], owners.get("u24-arm-spot"))
    check("owner: a UTM VM's, from its name", owners.get("mac26-arm64-rc1-dave-0a1b") == ["dave", "dave-0a1b: from its name"], owners.get("mac26-arm64-rc1-dave-0a1b"))
    check("owner: none for a UTM VM whose name does not say", owners.get("hlk-win11-arm64") == ["", ""], owners.get("hlk-win11-arm64"))
    searches = lambda: Path(GCLOUD_LOG).read_text().split() if os.path.exists(GCLOUD_LOG) else []
    before = searches()
    page.wait_for_timeout(4500)  # two more polls
    check("owner: the audit log is asked only for the GCE VM without a label, and not again on each poll",
          set(before) == {"103"} and searches() == before, f"{before} -> {searches()}")
    gce = lambda: page.evaluate("""() => { const out = []; for (const r of document.querySelectorAll('.vtable tbody tr')) {
        if (r.classList.contains('vgroup') && out.length) break; if (r.classList.contains('vm')) out.push(r.querySelector('.vname').textContent); } return out; }""")
    vmtop_order = gce()
    check("sort: vmtop's order to begin with (by name)", len(vmtop_order) == 3, vmtop_order)
    name_th = page.locator(".vtable thead th").nth(0)
    name_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: Name, A to Z", gce() == sorted(vmtop_order) and name_th.get_attribute("aria-sort") == "ascending", gce())
    check("sort: the heading shows it", "▲" in name_th.inner_text())
    name_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: Name again, Z to A", gce() == sorted(vmtop_order, reverse=True) and name_th.get_attribute("aria-sort") == "descending", gce())
    name_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: a third time, vmtop's order", gce() == vmtop_order and name_th.get_attribute("aria-sort") is None, gce())
    owner_th = page.locator(".vtable thead th", has_text="Owner")
    owner_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: Owner, A to Z", gce() == ["deb12-x64-alice", "w2025-x64-bob", "u24-arm-spot"], gce())
    owner_th.locator(".vsort").click()
    owner_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: Owner, then vmtop's order", gce() == vmtop_order, gce())
    up_th = page.locator(".vtable thead th", has_text="Up")
    up_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: a number column starts biggest first", gce() == ["deb12-x64-alice", "w2025-x64-bob", "u24-arm-spot"] and up_th.get_attribute("aria-sort") == "descending", gce())
    up_th.locator(".vsort").click()
    page.wait_for_timeout(200)
    check("sort: then smallest first", gce() == ["u24-arm-spot", "w2025-x64-bob", "deb12-x64-alice"], gce())
    check("sort: opened nothing", page.evaluate("location.hash") == "#/vms" and page.locator(".vmore").count() == 0)
    page.reload()
    page.wait_for_selector(".vtable tr.vm", timeout=10000)
    check("sort: kept after a reload", gce() == ["u24-arm-spot", "w2025-x64-bob", "deb12-x64-alice"], gce())
    width = lambda i: round(page.locator(".vtable thead th").nth(i).bounding_box()["width"])
    sorted_by = lambda: page.evaluate("document.querySelector('.vtable th[aria-sort]')?.innerText")
    w0, s0 = width(4), sorted_by()
    grip = page.locator(".vtable thead th").nth(4).locator(".vgrip").bounding_box()
    gx, gy = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
    page.mouse.move(gx, gy)
    page.mouse.down()
    page.mouse.move(gx + 40, gy, steps=4)
    page.mouse.move(gx + 80, gy, steps=4)
    page.mouse.up()
    page.wait_for_timeout(300)
    check("columns: dragging Version's edge widens it", abs(width(4) - (w0 + 80)) <= 3, f"{w0} -> {width(4)}")
    check("columns: the drag neither sorted nor opened anything", sorted_by() == s0 and page.evaluate("location.hash") == "#/vms")
    grip = page.locator(".vtable thead th").nth(4).locator(".vgrip").bounding_box()
    gx = grip["x"] + grip["width"] / 2
    page.mouse.move(gx, gy)
    page.mouse.down()
    page.mouse.move(gx - (w0 + 80 - 30), gy, steps=6)
    page.mouse.up()
    page.wait_for_timeout(300)
    clipped = page.evaluate("""() => [...document.querySelectorAll('.vtable tr.vm')].map(r => r.cells[4].querySelector('.vclip'))
        .some(c => c && c.scrollWidth > c.clientWidth)""")
    check("columns: narrower than its text, it cuts the text short", width(4) < 60 and clipped, width(4))
    page.screenshot(path=f"{OUT}/desk-columns.png")
    narrow = width(4)
    page.reload()
    page.wait_for_selector(".vtable tr.vm", timeout=10000)
    check("columns: the width is kept after a reload", abs(width(4) - narrow) <= 1, f"{narrow} -> {width(4)}")
    grip = page.locator(".vtable thead th").nth(4).locator(".vgrip").bounding_box()
    page.mouse.dblclick(grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2)
    page.wait_for_timeout(300)
    check("columns: double-click on the edge fits it again", abs(width(4) - w0) <= 3 and page.locator(".vtable .vclip").count() == 0, f"{w0} vs {width(4)}")
    check("columns: and sorted nothing", sorted_by() == s0)
    up_th.locator(".vsort").click()  # back to vmtop's order for what follows
    page.wait_for_timeout(200)
    check("sort: back to vmtop's order", gce() == vmtop_order, gce())

    # Polling goes on while shown, at ~5 s.
    n0 = len(polls)
    page.wait_for_timeout(6000)
    check("keeps asking while shown", len(polls) > n0, len(polls) - n0)
    # Off screen: the inbox.
    page.evaluate("location.hash = '#/inbox'")
    page.wait_for_timeout(1500)
    n1 = len(polls)
    page.wait_for_timeout(6500)
    check("stops asking once not shown", len(polls) == n1, len(polls) - n1)
    # g v
    page.keyboard.press("g")
    page.keyboard.press("v")
    page.wait_for_timeout(300)
    check("g v opens the VMs", page.evaluate("location.hash") == "#/vms")
    page.keyboard.press("?")
    page.wait_for_timeout(300)
    check("help lists g v", "g v" in page.inner_text("#dlg"))
    page.keyboard.press("Escape")
    # A side panel next to the table only when asked for.
    page.wait_for_selector(".vtable tr.vm", timeout=8000)
    check("g v: no side panel", side_hidden(page))
    page.keyboard.press("Alt+Shift+KeyF")
    page.wait_for_timeout(300)
    check("Alt+Shift+F brings the Explorer next to the table", not side_hidden(page) and page.evaluate("location.hash") == "#/vms"
          and "explorer" in page.inner_text("#side .sidehead").lower(),
          (side_hidden(page), page.evaluate("location.hash"), page.inner_text("#side .sidehead")))
    page.click('#activity [data-side="vms"]')
    page.wait_for_timeout(300)
    check("the VMs button takes it away", side_hidden(page) and page.evaluate("location.hash") == "#/vms")
    page.keyboard.press("Alt+Shift+KeyF")
    page.wait_for_timeout(300)
    check("Alt+Shift+F shows it", not side_hidden(page))
    page.keyboard.press("Alt+Shift+KeyF")
    page.wait_for_timeout(300)
    check("and hides it", side_hidden(page))
    page.evaluate("location.hash = '#/project/none'")
    page.wait_for_timeout(400)
    check("another page has the side panel as before", not side_hidden(page))
    page.evaluate("location.hash = '#/vms'")
    page.wait_for_timeout(400)
    check("back on the VMs, it steps aside again", side_hidden(page))
    # The Explorer's button leaves the VMs for the page that was open before them.
    ex = page.locator('#activity [data-side="explorer"]')
    ex.click()
    page.wait_for_timeout(400)
    check("the Explorer's button goes back to the page before, with the Explorer", page.evaluate("location.hash") == "#/project/none"
          and not side_hidden(page) and "explorer" in page.inner_text("#side .sidehead").lower() and ex.get_attribute("aria-pressed") == "true",
          (page.evaluate("location.hash"), side_hidden(page), ex.get_attribute("aria-pressed")))
    page.evaluate("location.hash = '#/vms'")
    page.wait_for_timeout(400)
    # A side panel kept from before as the old VMs one gets the Explorer.
    set_prefs(side="vms")
    page.evaluate("location.hash = '#/project/none'")
    page.reload()
    page.wait_for_selector("#side .sidehead", timeout=8000)
    check("an old VMs side panel is the Explorer now", "explorer" in page.inner_text("#side .sidehead").lower(), page.inner_text("#side .sidehead"))
    # Sessions by state is no side view any more: kept from before, it is the Explorer, and
    # #/sessions goes to the Explorer, where every session is.
    set_prefs(side="states")
    page.evaluate("location.hash = '#/project/none'")
    page.reload()
    page.wait_for_selector("#side .sidehead", timeout=8000)
    check("a kept Sessions by state side panel is the Explorer now", "explorer" in page.inner_text("#side .sidehead").lower(), page.inner_text("#side .sidehead"))
    # The Inbox is no side view either: a page with its list beside the item, and not the home.
    check("no Inbox button in the activity bar", page.locator('#activity [data-side="inbox"]').count() == 0)
    set_prefs(side="inbox")
    page.evaluate("location.hash = '#/project/none'")
    page.reload()
    page.wait_for_selector("#side .sidehead", timeout=8000)
    check("a kept Inbox side panel is the Explorer now", "explorer" in page.inner_text("#side .sidehead").lower(), page.inner_text("#side .sidehead"))
    page.evaluate("location.hash = '#/inbox'")
    page.wait_for_selector("#view .inbox .list", timeout=5000)
    check("#/inbox: its list in the main area, beside the item, with the Explorer in the side panel",
          page.locator("#view .inbox .list").is_visible() and page.locator("#view .inbox .detail").is_visible()
          and "explorer" in page.inner_text("#side .sidehead").lower())
    page.screenshot(path=f"{OUT}/desk-inbox-page.png")
    page.goto(U + "/")
    page.wait_for_timeout(800)
    check("a computer's home is the projects", page.evaluate("location.hash") == "#/projects", page.evaluate("location.hash"))
    page.locator("a.brand").click()
    page.wait_for_timeout(500)
    check("and so is the mute name in the top bar", page.evaluate("location.hash") == "#/projects", page.evaluate("location.hash"))
    page.evaluate("location.hash = '#/sessions'")
    page.wait_for_timeout(400)
    check("#/sessions goes to the Explorer on a wide screen", page.evaluate("location.hash") == "#/projects"
          and "explorer" in page.inner_text("#side .sidehead").lower(), page.evaluate("location.hash"))
    page.keyboard.press("?")
    page.wait_for_timeout(300)
    kbds = page.locator("#dlg kbd").all_inner_texts()
    check("help: no g s or Alt+Shift+S on a wide screen", "g i / g p / g f" in kbds and "Alt ⇧ I / P" in kbds
          and not any(k.endswith("g s") or k.endswith("/ S") for k in kbds), kbds)
    page.keyboard.press("Escape")
    # The broken plugin's note
    page.click("#bell")
    page.wait_for_timeout(300)
    check("bell says the broken plugin is not loaded", "Plugin broken is not loaded" in page.inner_text("#notes"))
    check("no page errors", not errors, errors)
    ctx.close()

    # ---- phone
    ctx = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))
    page.goto(U + "/#/inbox")
    page.wait_for_selector('#nav [data-nav="vms"]', state="visible", timeout=5000)
    check("phone: VMs in the bottom bar", page.locator('#nav [data-nav="vms"]').is_visible())
    page.goto(U + "/")
    page.wait_for_timeout(800)
    check("phone: the home is still the Inbox", page.evaluate("location.hash") in ("", "#/", "#") and page.locator(".inbox .list").is_visible()
          and "on" in (page.locator('#nav [data-nav="inbox"]').get_attribute("class") or ""), page.evaluate("location.hash"))
    tabs = page.locator("#nav a").evaluate_all("els => els.map(a => a.dataset.nav)")
    check("phone: no Sessions tab (Inbox, Projects, then the plugins')", tabs[:2] == ["inbox", "projects"] and "sessions" not in tabs, tabs)
    page.evaluate("location.hash = '#/sessions'")
    page.wait_for_timeout(500)
    check("phone: #/sessions goes to the projects", page.evaluate("location.hash") == "#/projects"
          and page.locator(".tree-page .tree").is_visible(), page.evaluate("location.hash"))
    page.goto(U + "/#/inbox")
    page.wait_for_selector('#nav [data-nav="vms"]', state="visible", timeout=5000)
    page.screenshot(path=f"{OUT}/phone-inbox.png")
    page.tap('#nav [data-nav="vms"]')
    page.wait_for_selector(".vcard", timeout=10000)
    check("phone: 5 cards", page.locator(".vcard").count() == 5)
    cards = page.evaluate("Object.fromEntries([...document.querySelectorAll('.vcard')].map(c => [c.querySelector('.r1 b').textContent, c.querySelector('.r2').innerText]))")
    check("phone: a card says whose it is", " · carol" in cards.get("u24-arm-spot", "") and " · dave" in cards.get("mac26-arm64-rc1-dave-0a1b", ""), cards)
    check("phone: no table", page.locator(".vtable").count() == 0)
    page.screenshot(path=f"{OUT}/phone-cards.png", full_page=True)
    page.locator(".vsum").nth(1).tap()
    page.wait_for_selector(".vcard .vdetail", timeout=3000)
    page.screenshot(path=f"{OUT}/phone-detail.png", full_page=True)
    check("phone: card opens its detail", page.locator(".vcard.sel .vdetail").count() == 1)

    # Opening a VM keeps the scroll (it used to jump to the top of the page), and the VM tapped
    # stays in view, a VM closing above it included.
    def on_screen(sel):
        r = page.locator(sel).bounding_box()
        return r is not None and r["y"] >= 0 and r["y"] + r["height"] <= 844
    page.tap(".vcard.sel .vsum")  # close the open one
    page.wait_for_timeout(300)
    page.evaluate("document.querySelector('.page.vms').scrollTo(0, 1e6)")
    page.wait_for_timeout(200)
    top = page.evaluate("document.querySelector('.page.vms').scrollTop")
    last = page.locator(".vcard .vsum").last
    last.tap()
    page.wait_for_timeout(500)
    check("phone: opening a VM keeps the scroll", page.evaluate("document.querySelector('.page.vms').scrollTop") > 0 and top > 0,
          f"{top} -> {page.evaluate('document.querySelector(\".page.vms\").scrollTop')}")
    check("phone: the VM opened is on screen", on_screen(".vcard.sel .vsum"))
    page.screenshot(path=f"{OUT}/phone-open-last.png")
    # Another VM further down while the first, above it, closes.
    page.locator(".vcard .vsum").first.tap()  # scrolls up to it, opens it
    page.wait_for_timeout(500)
    check("phone: a VM higher up comes into view", on_screen(".vcard.sel .vsum"))
    page.evaluate("document.querySelector('.page.vms').scrollTo(0, 1e6)")
    page.wait_for_timeout(200)
    page.locator(".vcard .vsum").nth(2).tap()
    page.wait_for_timeout(500)
    check("phone: one opened below a closing one stays on screen", on_screen(".vcard.sel .vsum"),
          page.locator(".vcard.sel .vsum").bounding_box())
    page.tap(".vcard.sel .vsum")
    page.wait_for_timeout(400)
    check("phone: closing it keeps the scroll", page.evaluate("document.querySelector('.page.vms').scrollTop") > 0)
    check("phone: no page errors", not errors, errors)
    ctx.close()
    br.close()

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
