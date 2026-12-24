"""What a phone's page has for its small screen and its keyboard (asked for on 2026-12-23): Stop while an
agent works; the keys its keyboard lacks, under a terminal, typed without moving the focus; a message
box that grows, keeps its text and the keyboard through updates, and its draft on the server; no field
under 16 px (an iPhone zooms in); one + in the top bar. On tests/fake/box.py, an agent with Claude's box.
On the throwaway mute (tests/test-server, port 7710).

    uv run --no-project --with playwright==1.63.0 python -I tests/phone_ui.py /tmp/shots [firefox|webkit]
"""
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from playwright.sync_api import sync_playwright

from ui import BASE, BROWSER, OUT, PHONE, ROOT, WIDE, call, check, finish, hook, launch, made, project, screen, sess, session, watch

PROMPT = "Write a story about a lighthouse.\nNo ghosts."
LINE = ".tellbar textarea"
with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
    f.write(PROMPT)
BOX = f"python3 -I {ROOT}/tests/fake/box.py {f.name}"


def until(fn, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def drafts():
    return {k[6:]: v["text"] for k, v in call("GET", "/api/state")["prefs"].items() if k.startswith("draft.")}


def there(page, sel, gone=False):
    try:
        page.wait_for_selector(sel, state="hidden" if gone else "visible", timeout=6000)
        return True
    except Exception:  # noqa: BLE001 - said by the check
        return False


try:
    pid, other = project("Phone"), project("Phone other")
    a = session("p-agent", project=pid, command=BOX)
    k = session("p-keys", project=other, command=BOX + " keys")
    sh = session("p-shell", project=other)
    for s in (a, k):
        check("an agent at work", until(lambda: sess(s)["state"] == "working" and "astatusline" in screen(s), 10), sess(s)["state"])
    with sync_playwright() as pw:
        br = launch(pw)

        def phone():
            return watch(br.new_context(viewport=PHONE, has_touch=True, is_mobile=BROWSER != "firefox").new_page())

        pg = phone()
        height = lambda sel=LINE: pg.evaluate("s => document.querySelector(s).getBoundingClientRect().height", sel)  # noqa: E731

        # The message box: it stays the same one, with its text and the focus, as the agent goes on.
        pg.goto(f"{BASE}/#/project/{pid}")
        check("project page: Stop, while its agent works", there(pg, ".tdoing [data-act=stop]"))
        pg.click(LINE)
        pg.keyboard.type("half a thou")
        pg.evaluate("s => { window.line0 = document.querySelector(s); }", LINE)
        hook(a, "Stop", session_id="box", last_assistant_message="Done.", session_crons=[], background_tasks=[])
        check("…gone once its turn is over", there(pg, ".tdoing [data-act=stop]", gone=True))
        b = session("p-second", project=pid, command=BOX)
        until(lambda: sess(b)["state"] == "working")
        check("…a second agent brings the menu", there(pg, ".tellbar select"))
        pg.keyboard.type("ght")
        check("…the box, its text and the keyboard stay", pg.evaluate("s => line0 === document.querySelector(s) && document.activeElement === line0 && line0.value", LINE) == "half a thought",
              pg.evaluate("s => [line0 === document.querySelector(s), document.activeElement.tagName, document.querySelector(s).value]", LINE))

        one = height()
        pg.fill(LINE, "A message long enough to need a few lines on a phone, which is how instructions to an agent tend to be, more often than not.")
        few = height()
        pg.fill(LINE, "\n".join(f"line {i}" for i in range(30)))
        most = height()
        check("it grows with its text, up to a point", 40 <= one <= 46 and few >= 88 and few < most <= 160, (one, few, most))
        check("…the page still fits, the bar on the tabs", pg.evaluate("() => { const b = document.querySelector('.tellbar').getBoundingClientRect(), n = document.querySelector('#nav').getBoundingClientRect(); return Math.abs(b.bottom - n.top) <= 2 && document.documentElement.scrollWidth <= innerWidth; }"))
        pg.screenshot(path=f"{OUT}/phone-grown.png")
        call("PATCH", f"/api/sessions/{sh}", {"name": "p-shell-2"})
        pg.wait_for_timeout(500)
        check("…it stays tall through an update", height() == most, (most, height()))

        # The draft: kept by the server, back after leaving, in another browser, gone once sent.
        pg.select_option(".tellbar select", a)
        pg.fill(LINE, "")
        pg.click(LINE)
        pg.keyboard.type("Then the garden")
        pg.keyboard.press("Shift+Enter")
        pg.keyboard.type("and the shed")
        check("Shift+Enter starts a line, and sends nothing", pg.input_value(LINE) == "Then the garden\nand the shed", pg.input_value(LINE))
        pg.goto(f"{BASE}/#/inbox")
        there(pg, ".inbox")
        check("a draft is on the server", until(lambda: drafts().get(pid) == "Then the garden\nand the shed"), drafts())
        pg.goto(f"{BASE}/#/project/{pid}")
        there(pg, LINE)
        check("…back in the box, with its height", pg.input_value(LINE) == "Then the garden\nand the shed" and height() > one + 15, (pg.input_value(LINE), height()))
        far = phone()
        far.goto(f"{BASE}/#/project/{pid}")
        there(far, LINE)
        check("…in another browser too", far.input_value(LINE) == "Then the garden\nand the shed", far.input_value(LINE))
        far.close()
        pg.goto(f"{BASE}/#/project/{other}")
        there(pg, LINE)
        check("…not on another project's page", pg.input_value(LINE) == "")
        pg.goto(f"{BASE}/#/project/{pid}")
        there(pg, LINE)
        pg.select_option(".tellbar select", a)
        pg.press(LINE, "Enter")
        check("Enter sends it, both lines", until(lambda: "SENT:Thenthegarden|andtheshed" in screen(a)), screen(a)[-300:])
        check("…the box is empty and small again", until(lambda: pg.input_value(LINE) == "" and height() == one), (pg.input_value(LINE), height()))
        check("…the draft gone", until(lambda: pid not in drafts()), drafts())

        # Stop, on a turn that had said nothing: the message is back in the box.
        pg.select_option(".tellbar select", b)
        pg.wait_for_selector(".tdoing [data-act=stop]")
        gap = pg.evaluate("() => { const r = s => document.querySelector(s).getBoundingClientRect(), a = r('.tdoing [data-act=stop]'), b = r('.tellbar > button.btn'); return [b.left - a.right, a.height]; }")
        check("Stop is far from Send, and big enough", gap[0] > 100 and gap[1] >= 44, gap)
        pg.screenshot(path=f"{OUT}/phone-working.png")
        pg.locator(".tdoing [data-act=stop]").tap()
        check("Stop: its turn is over", until(lambda: sess(b)["state"] == "done"), sess(b)["state"])
        check("…the message back in the box, out of the agent's", until(lambda: pg.input_value(LINE) == PROMPT) and "lighthouse" not in screen(b), (pg.input_value(LINE), screen(b)))
        check("…and said so", "back below" in pg.inner_text("#toast"), pg.inner_text("#toast"))
        pg.screenshot(path=f"{OUT}/phone-stopped.png")
        pg.fill(LINE, "")

        # The keys under a terminal.
        pg.goto(f"{BASE}/#/t/{k}")
        check("a terminal: its keys, Stop first while the agent works", there(pg, ".tkeys button:first-child[data-act=stop]"))
        keys = pg.eval_on_selector_all(".tkeys button", "bs => bs.map(b => { const r = b.getBoundingClientRect(); return [b.textContent, Math.round(r.width), Math.round(r.height), r.right <= innerWidth]; })")
        check("…eight, each big enough, all on screen", len(keys) == 8 and all(w >= 34 and h >= 38 and on for _, w, h, on in keys), keys)
        pg.screenshot(path=f"{OUT}/phone-keys.png")
        pg.click(LINE)
        pg.locator(".tkeys [data-act=stop]").tap()
        check("…Stop stops", until(lambda: sess(k)["state"] == "done"), sess(k)["state"])
        check("…then it is Escape", there(pg, ".tkeys [data-k=esc]"))
        until(lambda: pg.input_value(LINE) == PROMPT)
        for name in ("tab", "left", "up", "down", "right", "ctrlc"):
            pg.locator(f".tkeys [data-k={name}]").tap()
            pg.wait_for_timeout(80)
        want = "".join(f"KEY:'{x}'" for x in ("\\t", "\\x1b[D", "\\x1b[A", "\\x1b[B", "\\x1b[C", "\\x03"))
        got = lambda: screen(k).partition("─")[0]  # noqa: E731
        check("each key types what it says", until(lambda: want in got()), got())
        check("…the focus, and the keyboard, stay on the box", pg.evaluate("s => document.activeElement === document.querySelector(s)", LINE), pg.evaluate("() => document.activeElement.outerHTML.slice(0, 80)"))
        pg.evaluate("s => new Promise(r => terms.get(s).term.write('\\x1b[?1h', r))", k)
        pg.locator(".tkeys [data-k=up]").tap()
        check("…an arrow as the program asked for it (application mode)", until(lambda: "KEY:'\\x1bOA'" in got()), got())
        pg.locator(".tkeys [data-k=enter]").tap()
        check("…Enter", until(lambda: "SENT:" in got()), got())
        pg.goto(f"{BASE}/#/t/{sh}")
        check("a shell's terminal has them too, Escape first", there(pg, ".tkeys button:first-child[data-k=esc]"))

        # The top bar's one +, and no field an iPhone would zoom into.
        top = pg.evaluate("() => [...document.querySelectorAll('#top > *')].filter(e => e.getBoundingClientRect().width).map(e => e.id || e.dataset.act || e.className)")
        check("the top bar: one +, no New shell or ?", "add-menu" in top and "split" not in top and "help" not in top, top)
        pg.locator("#top [data-act=add-menu]").tap()
        items = [" ".join(i.split()) for i in pg.locator(".menu [role=menuitem]").all_inner_texts()]
        check("…with New shell, New session and New project", [i.split(" ")[1] for i in items] == ["shell", "session…", "project…"], items)
        pg.screenshot(path=f"{OUT}/phone-add.png")
        SMALL = "() => [...document.querySelectorAll('input:not([type=checkbox], [type=radio], [type=file], [type=color]), textarea, select')].filter(e => parseFloat(getComputedStyle(e).fontSize) < 16).map(e => e.outerHTML.slice(0, 90))"
        check("no field under 16 px: a terminal", pg.evaluate(SMALL) == [], pg.evaluate(SMALL))
        for act, name in (("new-session", "New session"), ("new-project", "New project")):
            if act == "new-project":
                pg.locator("#top [data-act=add-menu]").tap()
            pg.locator(f".menu [data-act={act}]").tap()
            pg.wait_for_selector("#dlg[open]")
            check(f"…{name}", pg.evaluate(SMALL) == [], pg.evaluate(SMALL))
            check("…which fits", pg.evaluate("() => { const d = document.querySelector('#dlg'); return d.scrollWidth <= d.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth; }"))
            pg.screenshot(path=f"{OUT}/phone-{act}.png")
            pg.keyboard.press("Escape")
        hook(k, "UserPromptSubmit", prompt="go", session_id="box")
        hook(k, "PreToolUse", session_id="box", tool_name="AskUserQuestion", tool_input={"questions": [{"question": "Which one?", "header": "Pick", "multiSelect": False, "options": [{"label": "Left"}, {"label": "Right"}]}]})
        pg.goto(f"{BASE}/#/inbox/{k}")
        there(pg, ".detail form.tell input")
        check("…an answer in your own words", pg.evaluate(SMALL) == [], pg.evaluate(SMALL))
        pg.screenshot(path=f"{OUT}/phone-answer.png")
        pg.close()

        wide = watch(br.new_context(viewport=WIDE).new_page())
        wide.goto(f"{BASE}/#/project/{pid}/{a}")
        wide.wait_for_selector(".watch .tell1 input[name=text]")
        check("a wide screen: no keys, no Stop, New shell in the top bar", wide.locator(".tkeys, .tdoing").count() == 0 and wide.locator("#new-shell").is_visible() and not wide.locator("[data-act=add-menu]").is_visible())
        wide.fill(".watch .tell1 input[name=text]", "from the desk")
        check("…its line keeps a draft too", until(lambda: drafts().get(pid) == "from the desk"), drafts())
        wide.fill(".watch .tell1 input[name=text]", "")
        check("…forgotten once emptied", until(lambda: pid not in drafts()), drafts())
        br.close()
finally:
    os.unlink(f.name)
    call("PATCH", "/api/prefs", {f"draft.{i}": None for _, i in made})
    finish()
