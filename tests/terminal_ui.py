"""A terminal in its project's page keeps most of the height; its links open in a new tab; find goes
through its scrollback; Alt+Shift+J goes to the terminal of the next session that needs you; the top
bar names the jump list's key where the focus is; the jump list forgives a typo and runs commands. On
the throwaway mute (tests/test-server, port 7710). Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/terminal_ui.py /tmp/shots [firefox]
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui import BASE, BROWSER, OUT, WIDE, call, check, finish, hook, launch, project, session, watch  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

# The middle of `text` on the screen of the terminal shown, in the page's pixels.
AT = """text => { const t = terms.get(activeTerm).term, b = t.buffer.active;
  for (let y = 0; y < t.rows; y++) { const s = b.getLine(b.viewportY + y)?.translateToString() || '', i = s.indexOf(text);
    if (i >= 0 && !s.includes('printf')) { const r = document.querySelector('.tslot .xterm-screen').getBoundingClientRect();
      return [r.x + (i + text.length / 2) * r.width / t.cols, r.y + (y + .5) * r.height / t.rows]; } } }"""

p1, p2 = project("Release train"), project("Zebra crossing", github="mute-test/none")
sh = session("links shell", project=p1)
quiet, asks, done = (session(n, project=p, command="sleep 1000") for n, p in (("relay", p1), ("asks first", p2), ("done one", p2)))
for s in (quiet, asks, done):
    hook(s, "SessionStart", source="startup"); hook(s, "UserPromptSubmit", prompt="go")
hook(asks, "PermissionRequest", tool_name="Bash", tool_input={"command": "ls"})
hook(done, "Stop", last_assistant_message="Done.")
try:
    with sync_playwright() as pw:
        b = launch(pw)
        ctx = b.new_context(viewport=WIDE)
        ctx.route("https://example.org/**", lambda r: r.fulfill(body="ok"))
        pg = watch(ctx.new_page())
        pg.goto(f"{BASE}/#/project/{p1}/{sh}")
        pg.locator(".tslot .xterm-helper-textarea").wait_for(state="attached"); pg.wait_for_timeout(900)
        top = pg.evaluate("() => document.querySelector('.tcard').getBoundingClientRect().top - document.querySelector('#top').getBoundingClientRect().bottom")
        check("the project's head and strip take under 110 px (285 before)", top < 110, top)
        check("the head says the project, its folder's place and its stage", pg.locator(".phead.slim h1").inner_text() == "Release train"
              and pg.locator(".phead.slim .cfolder").count() == 1 and pg.locator(".pstage").inner_text().strip() == "Build")

        key = lambda: [k for k in ("k-page", "k-term") if pg.locator(f"#top .{k}").is_visible()]  # noqa: E731
        pg.click(".tslot .xterm-screen")
        check("the jump list's key, in a terminal", key() == ["k-term"], key())
        pg.keyboard.type("clear; for i in $(seq 200); do echo row $i; done; printf 'see https://example.org/pr/7 now\\n\\033]8;;https://example.org/osc\\033\\\\named\\033]8;;\\033\\\\ link\\n'\n")
        pg.wait_for_timeout(1200)
        for text, url in (("https://example.org/pr/7", "https://example.org/pr/7"), ("named", "https://example.org/osc")):
            x, y = pg.evaluate(AT, text)
            pg.mouse.move(x - 3, y); pg.mouse.move(x, y); pg.wait_for_timeout(250)
            with ctx.expect_page(timeout=4000) as opened:
                pg.mouse.click(x, y)
            check(f"a click on {text!r} opens it in a new tab", opened.value.url == url, opened.value.url)
            opened.value.close()
        x, y = pg.evaluate(AT, "https://example.org/pr/7")
        n = len(ctx.pages)
        pg.mouse.move(x - 60, y); pg.mouse.down(); pg.mouse.move(x, y, steps=5); pg.mouse.up(); pg.wait_for_timeout(400)
        check("selecting part of one doesn't", len(ctx.pages) == n)

        pg.click(".tslot .xterm-screen", position={"x": 400, "y": 20})
        pg.keyboard.press("Control+Shift+F")
        pg.keyboard.type("row 1")
        pg.wait_for_function("document.querySelector('.tfind span').textContent.includes(' of ')", timeout=4000)
        count = lambda: pg.locator(".tfind span").inner_text()  # noqa: E731
        check("find counts what it finds, from the bottom", count() == "111 of 111", count())
        pg.keyboard.press("Enter")
        check("Enter: the one before", count() == "110 of 111", count())
        pg.keyboard.press("Shift+Enter")
        check("Shift+Enter: the one after", count() == "111 of 111", count())
        pg.screenshot(path=f"{OUT}/terminal-find-{BROWSER}.png")
        pg.fill(".tfind input", "row 33"); pg.wait_for_timeout(300)
        pg.keyboard.press("Escape")
        check("Escape closes it and gives the terminal the focus back", not pg.locator(".tfind").is_visible() and pg.evaluate("!!document.activeElement.closest('.xterm')"))

        pg.keyboard.press("Alt+Shift+J"); pg.wait_for_timeout(500)
        check("Alt+Shift+J: the terminal of the one that needs you", pg.evaluate("location.hash") == f"#/project/{p2}/{asks}", pg.evaluate("location.hash"))
        pg.evaluate("document.activeElement.blur()")
        pg.keyboard.press("Alt+Shift+J"); pg.wait_for_timeout(500)
        check("…again, from anywhere: the finished one", pg.evaluate("location.hash") == f"#/project/{p2}/{done}", pg.evaluate("location.hash"))
        pg.goto(f"{BASE}/#/projects"); pg.wait_for_timeout(400)
        check("the jump list's key, elsewhere", key() == ["k-page"], key())

        def jump(text):
            pg.keyboard.press("Control+k"); pg.fill(".palette input", text)
            return pg.locator(".palette li a").all_inner_texts()

        pg.keyboard.press("Control+k")
        rows = pg.locator(".palette li a").all_inner_texts()
        check("the jump list starts with what needs you", rows[0].startswith("asks first"), rows[:3])
        pg.keyboard.press("Escape")
        check("a typo is forgiven", any(r.startswith("Release train") for r in jump("relaese")[:2]), jump("relaese")[:3])
        pg.screenshot(path=f"{OUT}/terminal-jump-{BROWSER}.png")
        pg.keyboard.press("Escape")
        check("nonsense finds nothing", jump("qqqq") == [], jump("qqqq"))
        pg.keyboard.press("Escape")
        rows = jump("new sub zebra")
        check("a command, by name and project", rows and rows[0].startswith("New sub-project in Zebra crossing"), rows[:3])
        pg.keyboard.press("Enter")
        pg.locator("dialog[open] h2", has_text="project").wait_for(timeout=3000)
        check("Enter runs it", pg.locator("dialog[open] .palette").count() == 0)
        pg.screenshot(path=f"{OUT}/terminal-command-{BROWSER}.png")
        pg.keyboard.press("Escape")
        rows = jump(">")
        check("> lists the commands", rows and rows[0].startswith("New shell") and not any("asks first" in r for r in rows), rows[:3])
        pg.keyboard.press("Escape")
        jump("links shell"); pg.keyboard.press("Enter"); pg.wait_for_timeout(500)
        check("Enter on a session goes there", pg.evaluate("location.hash") == f"#/project/{p1}/{sh}")
        pg.keyboard.press("Alt+Shift+K"); pg.fill(".palette input", "find in this"); pg.keyboard.press("Enter"); pg.wait_for_timeout(400)
        check("Find from the jump list: the box has the focus", pg.evaluate("!!document.activeElement.closest('.tfind')"))
        b.close()
finally:
    finish()
