"""The settings, behind the gear at the bottom of the activity bar (a phone's is in the top bar):

    tests/test-server &
    uv run --no-project --with playwright==1.63.0 python -I tests/settings_ui.py /tmp/shots [firefox]

- the gear is the bar's last button; it, a comma, Escape and a click elsewhere open and close it;
- text sizes: a terminal already open changes at once, and its program is told its new columns; a
  file keeps the line at its top; the side panel; typed, too large, and back to the default;
- kept by the server: a second browser follows at once, a reload has them; a phone has its own sizes;
- the font (one this computer has, one it doesn't, a name with quotes), the cursor, copy on select,
  long lines wrapped; the bell's push switch; Back to defaults leaves no key behind.
"""
import os
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui import BASE, BROWSER, OUT, PHONE, WIDE, call, check, finish, launch, project, screen, session, watch  # noqa: E402

KEYS = ["font", "cursor", "cursorBlink", "copySelect", "wrapCode", *(k + p for k in ("fontSize", "codeSize", "treeSize") for p in ("", ".phone"))]
prefs = lambda: {k: v for k, v in call("GET", "/api/state")["prefs"].items() if k in KEYS}  # noqa: E731
opt = lambda page, k: page.evaluate("k => terms.get(activeTerm).term.options[k]", k)  # noqa: E731
px = lambda page, sel: page.evaluate("s => parseFloat(getComputedStyle(document.querySelector(s)).fontSize)", sel)  # noqa: E731
is_open = lambda page: page.locator("#settings").is_visible()  # noqa: E731


def step(page, key, by, times=1):
    for _ in range(times):
        page.locator(f'#settings [data-act="size"][data-k="{key}"][data-by="{by}"]').click()
    page.wait_for_timeout(300)


try:
    call("PATCH", "/api/prefs", {**{k: None for k in KEYS}, "side": "explorer", "sideHidden": False})
    with tempfile.TemporaryDirectory(prefix="mute-settings.") as d, sync_playwright() as pw:
        Path(d, "long.py").write_text("".join(f"x{i} = {i}  # {'a long line ' * (30 if i % 10 == 0 else 1)}\n" for i in range(1, 401)))
        pid = project("Settings", repo=d)
        sid = session("sized", project=pid, cwd=d)
        br = launch(pw)
        ctx = br.new_context(viewport=WIDE)
        page = watch(ctx.new_page())
        page.goto(f"{BASE}/#/project/{pid}/{sid}")
        page.wait_for_selector(".xterm-rows")
        page.wait_for_timeout(800)

        # -- opening and closing
        gear = page.locator("#activity button").last
        box = gear.bounding_box()
        check("the gear is the last button, at the bottom left", gear.get_attribute("data-act") == "settings" and box["x"] < 10 and box["y"] > 800, box)
        check("closed to begin with", not is_open(page))
        gear.click()
        at = page.locator("#settings").bounding_box()
        check("a click opens it, beside the gear and inside the window", is_open(page) and at["x"] >= 48 and at["y"] > 40 and at["y"] + at["height"] <= 900 - 24, at)
        check("the gear says so", gear.get_attribute("aria-expanded") == "true")
        page.screenshot(path=f"{OUT}/settings-{BROWSER}.png")
        page.keyboard.press("Escape")
        check("Escape closes it, back in the terminal", not is_open(page) and page.evaluate("!!document.activeElement.closest('.xterm')"))
        gear.click()
        page.locator(".xterm-screen").click(position={"x": 700, "y": 300})
        check("a click elsewhere closes it", not is_open(page))
        gear.click()
        gear.click()
        check("so does the gear", not is_open(page))
        page.locator("#bell").click()
        gear.click()
        check("the bell's panel gives way to it", is_open(page) and not page.locator("#notes").is_visible())

        # -- a terminal's size
        cols = lambda: page.evaluate("terms.get(activeTerm).term.cols")  # noqa: E731
        before = cols()
        check("13 to begin with", opt(page, "fontSize") == 13 and page.locator('#settings input[data-k="fontSize"]').input_value() == "13")
        step(page, "fontSize", 1, 4)
        check("+ makes the open terminal's text larger, at once", opt(page, "fontSize") == 17 and cols() < before, (opt(page, "fontSize"), before, cols()))
        call("POST", f"/api/sessions/{sid}/send", {"text": "echo cols=$(tput cols)."})
        page.wait_for_timeout(900)
        check("its program knows its new width", f"cols={cols()}." in screen(sid), screen(sid)[-200:])
        check("the server has it, and only it", prefs() == {"fontSize": 17}, prefs())
        page.locator('#settings [data-act="size"][data-k="fontSize"][data-to]').click()
        page.wait_for_timeout(400)
        check("↺ puts it back, with no key left", opt(page, "fontSize") == 13 and cols() == before and prefs() == {}, prefs())
        field = page.locator('#settings input[data-k="fontSize"]')
        field.fill("15")
        field.press("Enter")
        page.wait_for_timeout(400)
        check("a size can be typed", opt(page, "fontSize") == 15 and prefs() == {"fontSize": 15}, prefs())
        field.fill("900")
        field.press("Enter")
        page.wait_for_timeout(400)
        check("too large is the largest", opt(page, "fontSize") == 40 and field.input_value() == "40", field.input_value())
        check("+ is off there", page.locator('#settings [data-k="fontSize"][data-by="1"]').is_disabled())
        field.fill("")
        field.press("Enter")
        page.wait_for_timeout(400)
        check("nothing typed is the default", opt(page, "fontSize") == 13 and field.input_value() == "13" and prefs() == {}, prefs())

        # -- the side panel, and another browser
        other = watch(br.new_context(viewport=WIDE).new_page())
        other.goto(f"{BASE}/#/project/{pid}/{sid}")
        other.wait_for_selector(".xterm-rows")
        row = page.locator("#side .trow").first.bounding_box()["height"]
        step(page, "treeSize", 1, 2)
        check("the side panel's text and rows grow", px(page, "#side .trow") == 16.5 and page.locator("#side .trow").first.bounding_box()["height"] > row)
        step(page, "fontSize", 1)
        other.wait_for_timeout(500)
        check("another browser follows at once, its open terminal too", px(other, "#side .trow") == 16.5 and opt(other, "fontSize") == 14, (px(other, "#side .trow"), opt(other, "fontSize")))
        other.reload()
        other.wait_for_selector(".xterm-rows")
        other.wait_for_timeout(500)
        check("and has them after a reload", px(other, "#side .trow") == 16.5 and opt(other, "fontSize") == 14)

        # -- the font, the cursor, copying
        pick = page.locator('#settings select[data-change="font"]')
        have = pick.locator("option").all_inner_texts()
        check("the fonts offered are this computer's", have[0] == "Default" and have[-1] == "Another…" and page.evaluate("!hasFont('No Such Font')"), have)
        if len(have) > 2:
            pick.select_option(have[1])
            page.wait_for_timeout(300)
            check("one picked is the terminal's, and the files'", opt(page, "fontFamily").startswith(f'"{have[1]}", ')
                  and page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--mono')").strip().startswith(f'"{have[1]}"'), opt(page, "fontFamily"))
            check("and picked in the list", pick.input_value() == have[1], pick.input_value())
        pick.select_option("+")
        name = page.locator('#settings input[data-change="font"]')
        name.wait_for()
        name.fill('No "Such" Font')
        name.press("Enter")
        page.wait_for_timeout(300)
        check("another can be named, its quotes dropped", opt(page, "fontFamily").startswith('"No Such Font", Menlo'), opt(page, "fontFamily"))
        check("it says when this computer doesn't have it", "not on this computer" in page.inner_text("#settings"))
        check("the terminal still has a monospace font", page.evaluate("terms.get(activeTerm).term.cols") > 60)
        page.locator('#settings [data-act="cursor"][data-to="bar"]').click()
        page.locator("#set-cursorBlink").click()
        page.wait_for_timeout(300)
        check("the cursor's shape and blinking", opt(page, "cursorStyle") == "bar" and opt(page, "cursorBlink") is False and prefs().get("cursorBlink") is False, prefs())
        page.locator("#set-copySelect").click()
        page.wait_for_timeout(300)
        copies = "() => { window.copied = []; const was = copyText; copyText = (t, x) => copied.push(x); }"
        page.evaluate(copies)
        page.keyboard.press("Escape")
        rows = page.locator(".xterm-screen").bounding_box()
        def drag():
            page.mouse.move(rows["x"] + 5, rows["y"] + 8)
            page.mouse.down()
            page.mouse.move(rows["x"] + 200, rows["y"] + 8, steps=4)
            page.mouse.up()
            page.wait_for_timeout(200)
        drag()
        check("selecting doesn't copy once that is off", page.evaluate("copied.length === 0 && terms.get(activeTerm).term.hasSelection()"), page.evaluate("copied"))
        call("PATCH", "/api/prefs", {"copySelect": None})
        page.wait_for_timeout(400)
        page.locator(".xterm-screen").click(position={"x": 500, "y": 400})
        drag()
        check("and does again once it is on", page.evaluate("copied.length") == 1, page.evaluate("copied"))

        # -- a file
        page.evaluate(f"location.hash = '#/file/{pid}/long.py'")
        page.wait_for_selector(".fbody .fl")
        page.wait_for_timeout(300)
        page.evaluate("() => { const b = document.querySelector('.fbody'); b.scrollTop = 0; b.scrollTop += b.querySelectorAll('.fl')[199].getBoundingClientRect().top - b.getBoundingClientRect().top; }")
        top = "() => { const b = document.querySelector('.fbody'), y = b.getBoundingClientRect().top; return [...b.querySelectorAll('.fl')].findIndex(l => l.getBoundingClientRect().bottom > y + 3) + 1; }"
        first = page.evaluate(top)
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press(",")
        check("a comma opens the settings outside a terminal", is_open(page))
        step(page, "codeSize", 1, 3)
        check("a file's text grows, the same line at its top", px(page, ".fls") == 15.5 and first == 200 and abs(page.evaluate(top) - first) <= 1, (px(page, ".fls"), first, page.evaluate(top)))
        wider = "() => { const b = document.querySelector('.fbody'); return b.scrollWidth > b.clientWidth + 1; }"
        check("long lines go past the edge", page.evaluate(wider))
        page.locator("#set-wrapCode").click()
        page.wait_for_timeout(400)
        check("Wrap long lines keeps them inside, the same line at the top", not page.evaluate(wider) and abs(page.evaluate(top) - first) <= 1, page.evaluate(top))
        page.screenshot(path=f"{OUT}/settings-file-{BROWSER}.png")

        # -- the push switch, the other parts
        push = page.locator('#settings [data-change="push"]')
        was = push.is_checked()
        push.click()
        page.wait_for_timeout(500)
        check("Push to my phone is the bell's switch", call("GET", "/api/state")["push"]["on"] is not was and page.locator("#bell").evaluate("b => b.classList.contains('off')") is was)
        push.click()
        page.wait_for_timeout(500)
        check("and back", call("GET", "/api/state")["push"]["on"] is was and push.is_checked() is was)
        page.locator('#settings [data-act="help"]').click()
        check("Keyboard shortcuts opens them instead", not is_open(page) and "Settings" in page.inner_text("#dlg"))
        page.keyboard.press("Escape")

        # -- a phone
        phone = watch(br.new_context(viewport=PHONE, has_touch=True).new_page())
        phone.goto(f"{BASE}/#/t/{sid}")
        phone.wait_for_selector(".xterm-rows")
        phone.wait_for_timeout(500)
        check("a phone keeps its own size", opt(phone, "fontSize") == 11, opt(phone, "fontSize"))
        phone.locator('#top [data-act="settings"]').click()
        at = phone.locator("#settings").bounding_box()
        check("its gear is in the top bar, and the pop-up fits", is_open(phone) and at["x"] >= 0 and at["x"] + at["width"] <= 390 and at["y"] + at["height"] <= 844 - 53, at)
        check("nothing in it is wider than it", phone.evaluate("() => { const e = document.querySelector('#settings'); return e.scrollWidth <= e.clientWidth; }"))
        check("fields of 16 px, which iOS doesn't zoom into", px(phone, '#settings input[type="number"]') == 16)
        step(phone, "fontSize", 1, 2)
        check("a phone's size is its own", opt(phone, "fontSize") == 13 and opt(other, "fontSize") == 14 and prefs().get("fontSize.phone") == 13 and prefs().get("fontSize") == 14, prefs())
        phone.screenshot(path=f"{OUT}/settings-phone-{BROWSER}.png")
        phone.locator('#settings [data-act="look-reset"]').click()
        phone.wait_for_timeout(500)
        check("Back to defaults there leaves the wide screens' sizes", "fontSize.phone" not in prefs() and prefs().get("fontSize") == 14, prefs())

        # -- all back
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press(",")
        page.locator('#settings [data-act="look-reset"]').click()
        page.wait_for_timeout(500)
        check("Back to defaults leaves no key behind", prefs() == {} and px(page, ".fls") == 12.5 and px(page, "#side .trow") == 14.5, prefs())
        check("and its button goes", page.locator('#settings [data-act="look-reset"]').count() == 0)
        page.keyboard.press("Escape")
        page.locator('#activity [data-act="toggle-side"]').click()
        page.wait_for_timeout(300)
        gear.click()
        check("with the side panel hidden, it opens the same", is_open(page) and page.locator("#settings").bounding_box()["x"] >= 48)
        page.keyboard.press("Escape")
        page.locator('#activity [data-act="toggle-side"]').click()
        page.wait_for_timeout(300)
finally:
    call("PATCH", "/api/prefs", {**{k: None for k in KEYS}, "side": None, "sideHidden": None})
    finish()
