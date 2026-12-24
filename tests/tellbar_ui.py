"""On a phone, the line that tells an agent what to do next is a bar at the bottom (asked for on
2026-12-21: typing into Claude Code there was very hard): of a project's page and under an agent's
terminal, outside what scrolls, right above the tabs, in a 16 px field (iOS zooms into a smaller
one). Not under a shell's terminal, nor while the agent asks for a permission, nor in a project with
no agent (its note stays in the strip). What it sends reaches the session, once however many taps.
While the project's only agent asks something, Send is Answer (2026-12-23: Send only got a refusal),
snoozed or not. The paperclip isn't beside Send, where it took the taps and opened the photo picker. The session picked in
its menu stays picked through updates. On a wide screen the line stays in the project's strip.
On the throwaway mute (tests/test-server, port 7710). Chromium by default, or the browser named
second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/tellbar_ui.py /tmp/shots [firefox|webkit]
"""
import glob
import json
import os
import sys
import time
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
    if BROWSER == "webkit":  # an iPhone's engine; MUTE_WEBKIT names a wrapper where its libraries are missing
        return pw.webkit.launch(executable_path=os.environ.get("MUTE_WEBKIT") or None)
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def screen(sid):
    return "\n".join(call("GET", f"/api/sessions/{sid}/screen")["lines"])


def until(fn, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def wait_sel(page, sel, gone=False, timeout=6000):
    try:
        page.wait_for_selector(sel, state="detached" if gone else "attached", timeout=timeout)
        return True
    except Exception:
        return False


GEOM = """() => {
  const b = document.querySelector('#view > .tellbar'), n = document.querySelector('#nav');
  if (!b) return null;
  const r = b.getBoundingClientRect(), m = n.getBoundingClientRect(), i = b.querySelector('input[name=text]');
  return { bottom: r.bottom, left: r.left, width: r.width, nav: m.top, last: b === b.parentNode.lastElementChild,
           before: b.previousElementSibling?.className || '', font: getComputedStyle(i).fontSize,
           fits: b.scrollWidth <= b.clientWidth && document.documentElement.scrollWidth <= innerWidth };
}"""


def snug(g):
    return g and abs(g["bottom"] - g["nav"]) <= 2 and g["left"] == 0 and g["width"] >= 389


pid = call("POST", "/api/projects", {"name": "Tellbar"})["id"]
quiet = call("POST", "/api/projects", {"name": "Tellbar quiet"})["id"]
asker = call("POST", "/api/projects", {"name": "Tellbar asker"})["id"]
a1 = call("POST", "/api/sessions", {"project": pid, "name": "t-one", "cwd": "/tmp"})["id"]
a2 = call("POST", "/api/sessions", {"project": pid, "name": "t-two", "cwd": "/tmp"})["id"]
a3 = call("POST", "/api/sessions", {"project": asker, "name": "t-asks", "cwd": "/tmp", "command": "sleep 1000"})["id"]
sh = call("POST", "/api/sessions", {"project": pid, "name": "t-shell", "cwd": "/tmp"})["id"]
for a in (a1, a2):
    # cat in the foreground, as Claude would be (the shell alone for 6 s means Claude is gone),
    # and it shows what it is sent.
    call("POST", f"/api/sessions/{a}/send", {"text": "command cat"})  # cat may be an alias (bat)
    call("POST", f"/api/hook/{a}", {"hook_event_name": "SessionStart", "source": "startup"})
# What is sent while the shell is still starting cat can be lost: wait until cat runs.
until(lambda: all(s.get("fg") == "cat" for s in call("GET", "/api/state")["sessions"] if s["id"] in (a1, a2)), 15)
state = {s["id"]: s for s in call("GET", "/api/state")["sessions"]}
check("the API: two agents and a shell, cat running in each", state[a1]["agent"] == state[a2]["agent"] == "claude" and state[sh]["agent"] == "" and state[a1].get("fg") == state[a2].get("fg") == "cat",
      [(state[x]["agent"], state[x].get("fg")) for x in (a1, a2, sh)])

try:
    with sync_playwright() as pw:
        br = launch(pw)
        phone = br.new_page(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True)
        errors = []
        phone.on("pageerror", lambda e: errors.append(str(e)))

        # A project's page: the bar at the bottom, not in the strip.
        phone.goto(f"{BASE}/#/project/{pid}")
        check("phone, project page: the bar", wait_sel(phone, "#view > .tellbar"))
        g = phone.evaluate(GEOM)
        check("…the last thing in the view, after the page, which scrolls", g and g["last"] and "page" in g["before"].split(), g)
        check("…right above the tabs, the screen's width", snug(g), g)
        check("…its field 16 px", g and g["font"] == "16px", g)
        check("…it fits a phone", g and g["fits"], g)
        check("…and the strip has no line of its own", phone.locator(".watch [data-form=send]").count() == 0)
        phone.evaluate("() => { const p = document.querySelector('#view > .page'); p.scrollTop = p.scrollHeight; }")
        g2 = phone.evaluate(GEOM)
        check("…it stays put as the page scrolls", g2 and g and g2["bottom"] == g["bottom"], (g, g2))
        opts = phone.eval_on_selector_all(".tellbar select option", "os => os.map(o => o.value)")
        check("…a menu of the project's two agents, the shell not in it", sorted(opts) == sorted([a1, a2]), opts)
        phone.screenshot(path=f"{OUT}/tellbar-project.png")

        # The session picked stays picked through an update (it went back to the first one).
        phone.select_option(".tellbar select", a2)
        call("PATCH", f"/api/sessions/{sh}", {"name": "t-shell-2"})
        phone.wait_for_function("() => document.body.textContent.includes('t-shell-2')")
        picked = phone.evaluate("() => { const f = document.querySelector('.tellbar'); return [f.dataset.sid, f.querySelector('select').value]; }")
        check("…the session picked in its menu stays picked through an update", picked == [a2, a2], picked)
        phone.fill(".tellbar input[name=text]", "phone-to-two")
        phone.press(".tellbar input[name=text]", "Enter")
        check("…Enter sends it to that session", until(lambda: "phone-to-two" in screen(a2)),
              (screen(a2).strip()[-200:], [(s["state"], s["bucket"]) for s in call("GET", "/api/state")["sessions"] if s["id"] == a2],
               call("GET", f"/api/sessions/{a2}/log")[-3:], phone.evaluate("() => [...document.querySelectorAll('.toast')].map(t => t.textContent)")))
        check("…and not to the other", "phone-to-two" not in screen(a1))
        check("…the field is emptied", until(lambda: phone.input_value(".tellbar input[name=text]") == ""))

        # An agent's terminal: the bar under it.
        phone.goto(f"{BASE}/#/t/{a1}")
        check("phone, an agent's terminal: the bar", wait_sel(phone, ".tview > .tellbar"))
        g = phone.evaluate(GEOM.replace("#view > .tellbar", ".tview > .tellbar"))
        check("…under the terminal, right above the tabs", snug(g) and "tslot" in g["before"].split(), g)
        check("…its field 16 px", g and g["font"] == "16px", g)
        check("…no menu: it is for this session", phone.locator(".tellbar select").count() == 0)
        h = phone.evaluate("() => document.querySelector('.tview .tslot').getBoundingClientRect().height")
        check("…the terminal keeps most of the screen", h > 500, h)
        phone.fill(".tellbar input[name=text]", "hello-from-the-phone")
        phone.tap(".tellbar button")
        check("…Send types it into the session", until(lambda: "hello-from-the-phone" in screen(a1)), screen(a1)[-300:])
        check("…and its terminal shows it", until(lambda: "hello-from-the-phone" in phone.evaluate(
            "() => document.querySelector('.tview .xterm-rows')?.textContent || document.querySelector('.tview .xterm')?.textContent || ''")))
        check("…the field is emptied", until(lambda: phone.input_value(".tellbar input[name=text]") == ""))
        time.sleep(0.6)
        check("…the terminal doesn't take the focus from the bar",
              phone.evaluate("() => !document.activeElement?.closest('.xterm')"), phone.evaluate("() => document.activeElement?.outerHTML.slice(0, 80)"))
        phone.screenshot(path=f"{OUT}/tellbar-terminal.png")

        # Asking for a permission: its own bar answers, the line goes until it is answered.
        call("POST", f"/api/hook/{a1}", {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}})
        call("POST", f"/api/hook/{a1}", {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}})
        check("…a permission asked: the answer bar, not the line", wait_sel(phone, ".tview .abar") and wait_sel(phone, ".tellbar", gone=True))
        phone.screenshot(path=f"{OUT}/tellbar-permission.png")
        call("POST", f"/api/hook/{a1}", {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {}, "tool_response": {}})
        call("POST", f"/api/hook/{a1}", {"hook_event_name": "Stop", "last_assistant_message": "Done.", "session_crons": [], "background_tasks": []})
        check("…answered, the line is back", wait_sel(phone, ".tview > .tellbar") and wait_sel(phone, ".tview .abar", gone=True))

        # Send and the paperclip: at the two ends, big enough for a thumb. Two quick taps send once.
        phone.goto(f"{BASE}/#/project/{pid}")
        wait_sel(phone, "#view > .tellbar")
        phone.wait_for_timeout(300)
        gap = phone.evaluate("""() => { const r = s => document.querySelector('.tellbar ' + s).getBoundingClientRect();
            const c = r('.attach'), i = r('input[name=text]'), b = r('button.btn'); return { clip: c.right <= i.left, send: i.right < b.left, apart: b.left - c.right, w: b.width, h: b.height }; }""")
        check("the paperclip on the field's other side from Send", gap["clip"] and gap["send"] and gap["apart"] > 100, gap)
        check("…Send at least 44 px high, 60 wide", gap["h"] >= 44 and gap["w"] >= 60, gap)
        phone.evaluate("""s => { const f = document.querySelector('.tellbar'), sel = f.querySelector('select'); sel.value = s; sel.dispatchEvent(new Event('change', { bubbles: true })); }""", a2)
        phone.fill(".tellbar input[name=text]", "only-once")
        phone.evaluate("() => { const b = document.querySelector('.tellbar button.btn'); b.click(); b.click(); }")
        until(lambda: "only-once" in screen(a2))
        time.sleep(1)
        # cat shows a line twice: as it is typed, and its own copy.
        check("…two quick taps send it once", screen(a2).count("only-once") == 2, screen(a2)[-200:])

        # A project whose only agent asks a question: Answer, not a Send that is refused.
        call("POST", f"/api/hook/{a3}", {"hook_event_name": "SessionStart", "source": "startup"})
        phone.goto(f"{BASE}/#/project/{asker}")
        wait_sel(phone, "#view > .tellbar")
        phone.fill(".tellbar input[name=text]", "half a thought")
        call("POST", f"/api/hook/{a3}", {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [
            {"question": "Which inbox gets it?", "header": "Inbox", "multiSelect": False, "options": [{"label": "Mine"}, {"label": "Yours"}]}]}})
        check("phone, its only agent asks: Answer in Send's place", wait_sel(phone, ".tellbar [data-act=answer-now]") and phone.locator(".tellbar button:not([data-act])").count() == 0)
        check("…what was typed stays", phone.input_value(".tellbar input[name=text]") == "half a thought")
        phone.screenshot(path=f"{OUT}/tellbar-asks.png")
        phone.tap(".tellbar [data-act=answer-now]")
        check("…it goes to the question", wait_sel(phone, ".detail .options [data-act=answer]") and phone.evaluate("() => location.hash") == f"#/inbox/{a3}")
        phone.goto(f"{BASE}/#/project/{asker}")
        wait_sel(phone, "#view > .tellbar")
        phone.fill(".tellbar input[name=text]", "anyway")
        phone.press(".tellbar input[name=text]", "Enter")
        check("…Enter too, with no refusal shown", wait_sel(phone, ".detail .options [data-act=answer]") and not phone.locator("#toast.err").count())
        call("PATCH", f"/api/sessions/{a3}", {"snooze": 10})
        phone.goto(f"{BASE}/#/t/{a3}")
        check("…snoozed, its terminal offers Answer", wait_sel(phone, ".tview > .tellbar [data-act=answer-now]"))
        phone.tap(".tellbar [data-act=answer-now]")
        check("…which wakes it and goes to the question", wait_sel(phone, ".detail .options [data-act=answer]"))

        # A shell's terminal, and a project with no agent: no bar.
        phone.goto(f"{BASE}/#/t/{sh}")
        phone.wait_for_selector(f'.tview .tslot[data-sid="{sh}"]')
        time.sleep(0.4)
        check("phone, a shell's terminal: no bar", phone.locator(".tellbar").count() == 0)
        phone.goto(f"{BASE}/#/project/{quiet}")
        phone.wait_for_selector(".watch")
        check("phone, a project with no agent: no bar, the note in the strip",
              phone.locator(".tellbar").count() == 0 and "No agent" in phone.inner_text(".watch .tell1"))
        check("phone: no page errors", not errors, errors)
        phone.close()

        # A wide screen: the line in the strip, above the terminal; none under a full-screen one.
        wide = br.new_page(viewport={"width": 1440, "height": 900})
        wide.on("pageerror", lambda e: errors.append(str(e)))
        wide.goto(f"{BASE}/#/project/{pid}/{a1}")
        wide.wait_for_selector(f'.tcard .tslot[data-sid="{a1}"]')
        check("wide: the line in the strip", wide.locator(".watch form.tell1[data-form=send]").count() == 1)
        check("…no bar", wide.locator(".tellbar").count() == 0)
        check("…its field as before", wide.evaluate("() => getComputedStyle(document.querySelector('.watch .tell1 input')).fontSize") == "13.5px")
        wide.select_option(".watch .tell1 select", a2)
        call("PATCH", f"/api/sessions/{sh}", {"name": "t-shell-3"})
        wide.wait_for_function("() => document.body.textContent.includes('t-shell-3')")
        picked = wide.evaluate("() => { const f = document.querySelector('.watch .tell1'); return [f.dataset.sid, f.querySelector('select').value]; }")
        check("…the session picked stays picked through an update", picked == [a2, a2], picked)
        wide.goto(f"{BASE}/#/project/{asker}")
        check("wide, its only agent asks: Answer in the strip", wait_sel(wide, ".watch .tell1 [data-act=answer-now]"))
        wide.screenshot(path=f"{OUT}/tellbar-asks-wide.png")
        wide.click(".watch .tell1 [data-act=answer-now]")
        check("…it opens the terminal, with its answers", wait_sel(wide, ".tcard .abar [data-act=answer]"))
        wide.goto(f"{BASE}/#/t/{a1}")
        wide.wait_for_selector(f'.tview .tslot[data-sid="{a1}"]')
        time.sleep(0.4)
        check("wide, full screen: no bar", wide.locator(".tellbar").count() == 0)
        check("wide: no page errors", not errors, errors)
        br.close()
finally:
    for s in (a1, a2, a3, sh):
        call("DELETE", f"/api/sessions/{s}")
    for x in (pid, quiet, asker):
        call("DELETE", f"/api/projects/{x}")

print("ALL OK" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
