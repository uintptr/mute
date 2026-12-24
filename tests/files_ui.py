"""A screenshot pasted or dropped on a terminal: its path is typed there. On the line that tells an
agent what to do next (a phone's bar too), it is attached, can be removed, and goes with the message.
Pasted text still pastes. Messages queued for a busy agent show, and can be taken back. On the
throwaway mute (tests/test-server, port 7710). Chromium by default, or the browser named second.

    uv run --no-project --with playwright==1.63.0 python -I tests/files_ui.py /tmp/shots [firefox]
"""
import base64
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ui import BASE, BROWSER, OUT, PHONE, WIDE, check, finish, hook, launch, project, screen, sess, session, watch  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
# What a paste or a drop of a file looks like to the page.
EVENT = """([sel, kind, name, text]) => {
  const dt = new DataTransfer();
  if (name) dt.items.add(new File([new Uint8Array([137, 80, 78, 71])], name, { type: 'image/png' }));
  if (text) dt.setData('text/plain', text);
  const el = document.querySelector(sel), at = { bubbles: true, cancelable: true };
  if (kind === 'paste') {
    const e = new ClipboardEvent('paste', { ...at, clipboardData: dt });
    if (!e.clipboardData?.types.length) Object.defineProperty(e, 'clipboardData', { value: dt });
    el.dispatchEvent(e);
  } else {
    el.dispatchEvent(new DragEvent('dragover', { ...at, dataTransfer: dt }));
    window.marked = !!document.querySelector('.fileover');
    el.dispatchEvent(new DragEvent('drop', { ...at, dataTransfer: dt }));
  }
}"""


def until(page, fn, tries=40):
    for _ in range(tries):
        if fn():
            return True
        page.wait_for_timeout(150)
    return False


pid = project("Files UI")
sh, ag = session("files shell", project=pid), session("files agent", project=pid, command="cat")
hook(ag, "SessionStart", source="startup")
try:
    with sync_playwright() as pw:
        b = launch(pw)
        ctx = b.new_context(viewport=WIDE)
        pg = watch(ctx.new_page())
        pg.goto(f"{BASE}/#/project/{pid}/{sh}")
        pg.locator(".tslot .xterm-helper-textarea").wait_for(state="attached"); pg.wait_for_timeout(700)
        area = ".tslot .xterm-helper-textarea"
        pg.evaluate(EVENT, [area, "paste", "Screenshot 1.png", ""])
        check("pasted on a terminal: its path is typed", until(pg, lambda: "Screenshot-1.png" in screen(sh)), screen(sh)[-200:])
        pg.evaluate(EVENT, [".tslot .xterm-screen", "drop", "dropped.png", ""])
        check("dropped on one: the same", until(pg, lambda: "dropped.png" in screen(sh)) and pg.evaluate("marked"))
        check("…the mark is gone", pg.locator(".fileover").count() == 0)
        pg.evaluate(EVENT, [area, "paste", "cells.png", "a-few-cells"])
        check("text with its picture pastes as text", until(pg, lambda: "a-few-cells" in screen(sh)) and "cells.png" not in screen(sh))
        pg.evaluate(EVENT, ["#status", "drop", "elsewhere.png", ""]); pg.wait_for_timeout(400)
        check("dropped elsewhere: nothing", "elsewhere" not in screen(sh) and pg.url.endswith(sh))

        if BROWSER == "chromium":  # the real keys, with a real picture in the clipboard
            ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
            pg.goto(f"{BASE}/#/project/{pid}/{ag}"); pg.wait_for_timeout(1200)
            pg.evaluate("async b64 => { const b = await (await fetch('data:image/png;base64,' + b64)).blob(); await navigator.clipboard.write([new ClipboardItem({ 'image/png': b })]); }",
                        base64.b64encode(PNG).decode())
            pg.click(".tslot .xterm-screen"); pg.keyboard.press("Control+v")
            check("Ctrl+V in an agent pastes this browser's screenshot", until(pg, lambda: "image.png" in screen(ag)), screen(ag)[-200:])
            pg.evaluate("() => navigator.clipboard.writeText('plain-words')"); pg.keyboard.press("Control+v")
            check("…and text as before", until(pg, lambda: "plain-words" in screen(ag)), screen(ag)[-200:])

        # A phone: attach, remove, send with the message.
        ph = watch(b.new_context(viewport=PHONE, has_touch=True).new_page())
        ph.goto(f"{BASE}/#/t/{ag}")
        ph.locator(".tellbar input[type=file]").wait_for(state="attached"); ph.wait_for_timeout(600)
        ph.set_input_files(".tellbar input[type=file]", [{"name": "IMG_0042.jpeg", "mimeType": "image/jpeg", "buffer": PNG}, {"name": "second.png", "mimeType": "image/png", "buffer": PNG}])
        ph.locator(".tellbar .attached .chip").nth(1).wait_for()
        ph.screenshot(path=f"{OUT}/files-phone-{BROWSER}.png")
        check("phone: two attached, the bar within the screen", ph.evaluate("() => document.documentElement.scrollWidth <= innerWidth"))
        ph.locator(".tellbar .attached button").nth(1).click()
        check("…one removed", ph.locator(".tellbar .attached .chip").all_inner_texts()[0].startswith("IMG_0042") and ph.locator(".tellbar .attached .chip").count() == 1)
        ph.fill(".tellbar [name=text]", "what-is-this"); ph.locator(".tellbar > button.btn", has_text="Send").click()
        check("…sent with the message", until(ph, lambda: "what-is-this" in screen(ag) and "IMG_0042.jpeg" in screen(ag).split("what-is-this")[-1]), screen(ag)[-300:])
        check("…and gone from the bar", until(ph, lambda: ph.locator(".tellbar .attached").count() == 0))

        # Queued messages.
        hook(ag, "UserPromptSubmit", prompt="go")
        ph.wait_for_timeout(400)
        for text in ("then run the tests", "and <i>push</i>"):
            ph.fill(".tellbar [name=text]", text); ph.locator(".tellbar > button.btn", has_text="Send").click(); ph.wait_for_timeout(300)
        rows = ph.locator(".qbar .qrow .qt")
        check("queued messages show under the terminal", until(ph, lambda: rows.all_inner_texts() == ["then run the tests", "and <i>push</i>"]), rows.all_inner_texts())
        ph.screenshot(path=f"{OUT}/files-queued-{BROWSER}.png")
        pg.goto(f"{BASE}/#/project/{pid}")
        check("…and in the project's strip", until(pg, lambda: pg.locator(".watch .qrow").count() == 2))
        pg.goto(f"{BASE}/#/project/{pid}/{ag}"); pg.wait_for_timeout(500)
        check("…once, with its terminal open", pg.locator("#view .qrow").count() == 2)
        pg.locator(".qrow", has_text="tests").locator("button").click()
        check("one is taken back", until(pg, lambda: sess(ag)["queued"] == ["and <i>push</i>"]) and until(pg, lambda: pg.locator(".qrow").count() == 1), sess(ag)["queued"])
        b.close()
finally:
    finish()
