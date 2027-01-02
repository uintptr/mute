"""What a session runs, shown before its name on the throwaway mute (tests/test-server, port 7710):
>_ (a terminal) for a shell, a sparkle for an agent, in its state's colour, in the Explorer, a project page's
Sessions card, the terminal's bar, the jump list and on a phone; and before New shell and New
session (and the folder before New sub-project, New project) in a project's menu and this computer's. A shell where Claude starts
(SessionStart) shows the sparkle, and the terminal again once Claude ends (SessionEnd).
Chromium by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/kinds_ui.py /tmp/shots [firefox]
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


def kind(page, sel):
    """The symbol in sel: ['shell', 'prompt', …], ['agent', 'sparkle', …], or None when it isn't there."""
    return page.evaluate("""sel => {
      const k = document.querySelector(sel + ' .kico');
      if (!k) return null;
      return [k.classList.contains('agent') ? 'agent' : k.classList.contains('shell') ? 'shell' : '?',
              k.querySelector('svg rect') ? 'prompt' : k.querySelector('svg path') ? 'sparkle' : k.textContent, [...k.classList].join(' '), getComputedStyle(k).color];
    }""", sel)


def wait_sel(page, sel, gone=False, timeout=6000):
    try:
        page.wait_for_selector(sel, state="detached" if gone else "attached", timeout=timeout)
        return True
    except Exception:
        return False


def wait_kind(page, sel, want, timeout=6000):
    try:
        page.wait_for_function("""([sel, want]) => document.querySelector(sel + ' .kico.' + want)""", arg=[sel, want], timeout=timeout)
        return True
    except Exception:
        return False


pid = call("POST", "/api/projects", {"name": "Kinds"})["id"]
sh = call("POST", "/api/sessions", {"project": pid, "name": "k-shell", "cwd": "/tmp"})["id"]
ag = call("POST", "/api/sessions", {"project": pid, "name": "k-claude", "cwd": "/tmp"})["id"]
extra, made = [], []  # sessions and sub-projects made later, closed at the end
call("POST", f"/api/hook/{ag}", {"hook_event_name": "SessionStart", "source": "startup"})
# Something in the foreground, as Claude would be: the shell there for 6 s means Claude is gone.
call("POST", f"/api/sessions/{ag}/send", {"text": "sleep 600"})
state ={s["id"]: s for s in call("GET", "/api/state")["sessions"]}
check("the API: a shell has no agent, a Claude's is claude", state[sh]["agent"] == "" and state[ag]["agent"] == "claude",
      (state[sh]["agent"], state[ag]["agent"]))

try:
    with sync_playwright() as pw:
        browser = launch(pw)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/project/{pid}")
        page.wait_for_selector(f'.trow.sess[data-sid="{ag}"]')

        tree_sh, tree_ag = f'#side .trow.sess[data-sid="{sh}"]', f'#side .trow.sess[data-sid="{ag}"]'
        k = kind(page, tree_sh)
        check("Explorer: a shell shows the terminal", k and k[:2] == ["shell", "prompt"], k)
        k = kind(page, tree_ag)
        check("Explorer: a Claude shows the sparkle", k and k[:2] == ["agent", "sparkle"], k)
        check("Explorer: the sparkle has its state's colour (done)", k and "done" in k[2].split(), k)
        check("Explorer: no dot left on session rows", page.locator("#side .trow.sess .dot").count() == 0)
        ks, ka = kind(page, tree_sh), kind(page, tree_ag)
        check("a shell's terminal and a finished Claude's sparkle differ in colour", ks and ka and ks[3] != ka[3], (ks, ka))

        card_sh, card_ag = f'#view .srow[data-sid="{sh}"]', f'#view .srow[data-sid="{ag}"]'
        k = kind(page, card_sh)
        check("Sessions card: a shell shows the terminal", k and k[:2] == ["shell", "prompt"], k)
        k = kind(page, card_ag)
        check("Sessions card: a Claude shows the sparkle", k and k[:2] == ["agent", "sparkle"], k)
        page.screenshot(path=f"{OUT}/kinds-project.png")

        # A finished turn not seen yet: a dot on the session's own icon, not on its project's
        # folder (asked for on 2026-12-18), unless the project is folded.
        proj_row = f'#side .trow.proj[data-pid="{pid}"]'
        check("seen: no dot on the session", page.locator(f"{tree_ag} .kico .sdot").count() == 0)
        call("POST", f"/api/hook/{ag}", {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
        call("POST", f"/api/hook/{ag}", {"hook_event_name": "Stop", "last_assistant_message": "Done.", "session_crons": [], "background_tasks": []})
        check("a finished turn not seen: a dot on the session's icon in the Explorer", wait_sel(page, f"{tree_ag} .kico .sdot"))
        check("…and on the Sessions card", page.locator(f"{card_ag} .kico .sdot").count() == 1)
        check("…not on the shell", page.locator(f"{tree_sh} .kico .sdot").count() == 0)
        check("…and none on its project's folder", page.locator(f"{proj_row} .pico .sdot").count() == 0)
        check("the project still says it waits on you", call("GET", "/api/state") and next(p for p in call("GET", "/api/state")["projects"] if p["id"] == pid)["holder"] == "you")
        page.screenshot(path=f"{OUT}/kinds-unseen.png", clip={"x": 0, "y": 0, "width": 700, "height": 420})
        page.locator(f"{proj_row} .tw").click()
        check("folded: the folder shows it, its sessions being hidden", wait_sel(page, f"{proj_row} .pico .sdot"))
        page.locator(f"{proj_row} .tw").click()
        page.wait_for_selector(tree_ag)
        check("unfolded: not on the folder again", page.locator(f"{proj_row} .pico .sdot").count() == 0)
        call("PATCH", f"/api/sessions/{ag}", {"seen": True})
        check("Mark seen: the dot goes", wait_sel(page, f"{tree_ag} .kico .sdot", gone=True))

        # Opened or clicked, as an email is read (asked for on 2026-12-18): a click on the session,
        # in its open terminal, or Open terminal from the Inbox ends it; the page loading on it and
        # a click in the Inbox's list don't.
        def finish():
            call("POST", f"/api/hook/{ag}", {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
            call("POST", f"/api/hook/{ag}", {"hook_event_name": "Stop", "last_assistant_message": "Done.", "session_crons": [], "background_tasks": []})
            return wait_sel(page, f"{tree_ag} .kico .sdot")

        def seen_there():
            return next(s for s in call("GET", "/api/state")["sessions"] if s["id"] == ag)["seen"]

        def wait_seen():
            for _ in range(50):
                if seen_there():
                    return True
                page.wait_for_timeout(100)
            return False

        check("finished again: the dot", finish())
        page.locator(f"{tree_ag} a.tl").click()
        check("a click on the session in the Explorer: the dot goes", wait_sel(page, f"{tree_ag} .kico .sdot", gone=True))
        check("…and the server has it seen", wait_seen())
        page.wait_for_selector("#view .tpane .xterm")
        check("finished with its terminal open: the dot", finish())
        check("…on the terminal's bar too", wait_sel(page, "#view .thead .kico .sdot"))
        page.reload()
        page.wait_for_selector("#view .tpane .xterm")
        page.wait_for_timeout(1500)
        check("the page loading on it: still not seen", not seen_there() and page.locator("#view .thead .kico .sdot").count() == 1)
        page.locator("#view .tpane .xterm-screen").click()
        check("a click in the terminal: the dot goes", wait_sel(page, f"{tree_ag} .kico .sdot", gone=True))
        check("…and the server has it seen", wait_seen())
        check("finished again, its terminal open: the dot", finish())
        page.locator(f"{tree_ag} a.tl").click()  # the page already shows it: no hash change
        check("a click on the session already open: the dot goes", wait_sel(page, f"{tree_ag} .kico .sdot", gone=True) and wait_seen())
        check("finished again: the dot", finish())
        page.goto(f"{BASE}/#/inbox")
        page.locator(f'a.item[href="#/inbox/{ag}"]').click()
        page.wait_for_selector(f'.detail a[href="#/t/{ag}"]')
        page.wait_for_timeout(1500)
        check("a click in the Inbox's list: still to review", not seen_there() and page.locator(f'a.item[href="#/inbox/{ag}"]').count() == 1)
        page.locator(f'.detail a[href="#/t/{ag}"]').click()
        check("Open terminal from the Inbox: seen", wait_seen() and wait_sel(page, "#view .thead .kico .sdot", gone=True))
        page.goto(f"{BASE}/#/project/{pid}")
        page.wait_for_selector(card_sh)

        # Folded, a folder stands for everything inside it, at any depth (asked for on
        # 2026-12-18): Kinds › Mid › Leaf, the unseen turn in Leaf, a working one in Mid.
        mid = call("POST", "/api/projects", {"name": "Kinds mid", "parent": pid})["id"]
        leaf = call("POST", "/api/projects", {"name": "Kinds leaf", "parent": mid})["id"]
        made.extend([leaf, mid])
        deep = call("POST", "/api/sessions", {"project": leaf, "name": "k-deep", "cwd": "/tmp"})["id"]
        busy = call("POST", "/api/sessions", {"project": mid, "name": "k-busy", "cwd": "/tmp"})["id"]
        extra.extend([deep, busy])
        for x in (deep, busy):
            call("POST", f"/api/hook/{x}", {"hook_event_name": "SessionStart", "source": "startup"})
            call("POST", f"/api/sessions/{x}/send", {"text": "sleep 600"})
        call("POST", f"/api/hook/{deep}", {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
        call("POST", f"/api/hook/{deep}", {"hook_event_name": "Stop", "last_assistant_message": "Done.", "session_crons": [], "background_tasks": []})
        row = {k: f'#side .trow.proj[data-pid="{v}"]' for k, v in (("top", pid), ("mid", mid), ("leaf", leaf))}

        def dots():
            return {k: page.evaluate("""sel => { const d = document.querySelector(sel + ' .pico .sdot');
                      return !document.querySelector(sel) ? 'hidden' : d ? (d.classList.contains('needs') ? 'amber' : d.classList.contains('work') ? 'blue' : 'other') : '' }""", sel)
                    for k, sel in row.items()}

        def wait_dots(want):
            for _ in range(60):
                got = dots()
                if got == want:
                    return True, got
                page.wait_for_timeout(100)
            return False, got

        def fold(k):
            page.locator(f"{row[k]} .tw").click()

        check("nested, all open: the dot on the session in Leaf", wait_sel(page, f'#side .trow.sess[data-sid="{deep}"] .kico .sdot'))
        ok, got = wait_dots({"top": "", "mid": "", "leaf": ""})
        check("…and on no folder", ok, got)
        fold("leaf")
        ok, got = wait_dots({"top": "", "mid": "", "leaf": "amber"})
        check("Leaf folded: its folder shows the unseen turn", ok, got)
        fold("top")
        ok, got = wait_dots({"top": "amber", "mid": "hidden", "leaf": "hidden"})
        check("Kinds folded: the dot two levels down reaches it", ok, got)
        page.screenshot(path=f"{OUT}/kinds-folded.png", clip={"x": 0, "y": 0, "width": 700, "height": 420})
        fold("top")
        ok, got = wait_dots({"top": "", "mid": "", "leaf": "amber"})
        check("Kinds unfolded: back on Leaf, still folded", ok, got)
        fold("mid")
        ok, got = wait_dots({"top": "", "mid": "amber", "leaf": "hidden"})
        check("Mid folded: amber", ok, got)
        call("POST", f"/api/hook/{busy}", {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
        ok, got = wait_dots({"top": "", "mid": "amber", "leaf": "hidden"})
        check("…still amber with a session in it working", ok, got)
        call("PATCH", f"/api/sessions/{deep}", {"seen": True})
        ok, got = wait_dots({"top": "", "mid": "blue", "leaf": "hidden"})
        check("the turn seen: Mid shows the one working", ok, got)
        fold("top")
        ok, got = wait_dots({"top": "blue", "mid": "hidden", "leaf": "hidden"})
        check("…and so does Kinds, folded", ok, got)
        call("POST", f"/api/hook/{busy}", {"hook_event_name": "Stop", "last_assistant_message": "Done.", "session_crons": [], "background_tasks": []})
        ok, got = wait_dots({"top": "amber", "mid": "hidden", "leaf": "hidden"})
        check("its turn over, unseen: Kinds amber", ok, got)
        call("PATCH", f"/api/sessions/{busy}", {"seen": True})
        ok, got = wait_dots({"top": "", "mid": "hidden", "leaf": "hidden"})
        check("all seen: no dot", ok, got)
        # A job that repeats (2027-01-02: it kept the dot on for days) is nothing it waits for.
        job = {"id": "j", "schedule": "13,43 * * * *", "recurring": True, "prompt": "Check the site"}

        def turn(prompt, jobs):
            call("POST", f"/api/hook/{busy}", {"hook_event_name": "UserPromptSubmit", "prompt": prompt})
            call("POST", f"/api/hook/{busy}", {"hook_event_name": "Stop", "last_assistant_message": "Up.", "session_crons": jobs, "background_tasks": []})

        turn("wait for the build", [job, {**job, "id": "o", "recurring": False, "prompt": "Built?"}])
        ok, got = wait_dots({"top": "other", "mid": "hidden", "leaf": "hidden"})
        check("a one-off wakeup: Kinds shows it waits", ok, got)
        turn("Built?", [job])
        ok, got = wait_dots({"top": "amber", "mid": "hidden", "leaf": "hidden"})
        check("…it came: a turn to review", ok, got)
        call("PATCH", f"/api/sessions/{busy}", {"seen": True})
        ok, got = wait_dots({"top": "", "mid": "hidden", "leaf": "hidden"})
        check("…seen: no dot, with a job that repeats", ok, got)
        turn("Check the site", [job])
        page.wait_for_timeout(700)
        ok, got = wait_dots({"top": "", "mid": "hidden", "leaf": "hidden"})
        check("…nor after a run of it", ok, got)
        for k in ("top", "mid", "leaf"):  # unfolded again, as the rest of the test expects
            if page.locator(f'{row[k]} .tw[aria-expanded="false"]').count():
                fold(k)
                page.wait_for_selector(f'{row[k]} .tw[aria-expanded="true"]')

        # Claude starts in the shell, then ends: the symbol follows.
        call("POST", f"/api/hook/{sh}", {"hook_event_name": "SessionStart", "source": "startup"})
        check("Claude started in the shell: the Explorer shows the sparkle", wait_kind(page, tree_sh, "agent"))
        check("…and so does the Sessions card", wait_kind(page, card_sh, "agent"))
        call("POST", f"/api/hook/{sh}", {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
        check("working: the sparkle takes the working colour", wait_kind(page, tree_sh, "work"))
        call("POST", f"/api/hook/{sh}", {"hook_event_name": "SessionEnd", "reason": "prompt_input_exit"})
        check("Claude ended: back to the terminal", wait_kind(page, tree_sh, "shell"))
        check("…on the Sessions card too", wait_kind(page, card_sh, "shell"))

        # The terminal's bar.
        page.goto(f"{BASE}/#/project/{pid}/{ag}")
        page.wait_for_selector("#view .thead")
        k = kind(page, "#view .thead")
        check("terminal bar: a Claude's sparkle before its name", k and k[:2] == ["agent", "sparkle"], k)
        check("terminal bar: the symbol comes right before the name",
              page.evaluate("() => document.querySelector('#view .thead .kico')?.nextElementSibling?.tagName") == "B")
        page.goto(f"{BASE}/#/project/{pid}/{sh}")
        check("terminal bar: a shell's terminal", wait_kind(page, "#view .thead", "shell"))
        page.screenshot(path=f"{OUT}/kinds-terminal.png")

        # New shell and New session in a project's menu, and in this computer's heading's.
        def menu_rows():
            page.wait_for_selector(".menu button[role=menuitem]")
            return page.evaluate("""() => [...document.querySelectorAll('.menu button[role=menuitem]')].map(b => {
              const r = document.createRange(), t = [...b.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
              if (t) r.selectNodeContents(t);
              return [t ? t.textContent.trim() : '', b.querySelector('.mico.shell svg rect') ? 'prompt' : b.querySelector('.mico.agent svg path') ? 'sparkle'
                        : b.querySelector('.mico.worktree svg path.br') ? 'worktree' : b.querySelector('.mico.folder svg path') ? 'folder' : '',
                      t ? Math.round(r.getBoundingClientRect().left) : -1];
            })""")
        page.locator(f'#side .trow.proj[data-pid="{pid}"]').click(button="right")
        rows = menu_rows()
        got = {r[0]: r for r in rows}
        check("project menu: the terminal before New shell here", got.get("New shell here", [0, ""])[1] == "prompt", rows)
        check("project menu: the sparkle before New session here…", got.get("New session here…", [0, ""])[1] == "sparkle", rows)
        check("project menu: the folder before New sub-project", got.get("New sub-project", [0, ""])[1] == "folder", rows)
        check("project menu: the other items have none", all(r[1] == "" for r in rows if not r[0].startswith("New ")), rows)
        check("project menu: every item's text lines up", len({r[2] for r in rows}) == 1, rows)
        page.screenshot(path=f"{OUT}/kinds-menu.png", clip={"x": 0, "y": 0, "width": 620, "height": 520})
        page.keyboard.press("Escape")
        if page.locator("#side .tsec.host").count():
            page.locator("#side .tsec.host").first.click(button="right")
        else:  # its heading shows only once there are other computers
            page.evaluate("() => hostMenu('', 300, 200)")
        rows = menu_rows()
        check("this computer's menu: the terminal, the sparkle and the folder too",
              [r[1] for r in rows if r[0].startswith(("New shell on", "New session on", "New project on"))] == ["prompt", "sparkle", "folder"], rows)
        page.keyboard.press("Escape")

        # The jump list.
        page.goto(f"{BASE}/#/project/{pid}")
        page.wait_for_selector(card_sh)
        page.keyboard.press("Control+k")
        page.wait_for_selector(".palette input")
        page.fill(".palette input", "k-")
        page.wait_for_function("() => document.querySelectorAll('.palette li a').length >= 2")
        rows = page.evaluate("""() => [...document.querySelectorAll('.palette li a')].map(a => [a.querySelector(':scope > span:not(.kico)').firstChild.textContent.trim(),
            a.querySelector('.kico.agent') ? 'agent' : a.querySelector('.kico.shell') ? 'shell' : 'none'])""")
        got = dict(rows)
        check("jump list: the terminal for the shell, the sparkle for the Claude", got.get("k-shell") == "shell" and got.get("k-claude") == "agent", rows)
        page.screenshot(path=f"{OUT}/kinds-jump.png")
        page.keyboard.press("Escape")
        check("no page errors", not errors, errors)
        page.close()

        phone = browser.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.goto(f"{BASE}/#/projects")
        phone.wait_for_selector(f'.trow.sess[data-sid="{ag}"]')
        k1, k2 = kind(phone, f'.trow.sess[data-sid="{sh}"]'), kind(phone, f'.trow.sess[data-sid="{ag}"]')
        check("phone: the terminal and the sparkle", k1 and k2 and k1[:2] == ["shell", "prompt"] and k2[:2] == ["agent", "sparkle"], (k1, k2))
        phone.screenshot(path=f"{OUT}/kinds-phone.png")
        browser.close()
finally:
    for s in (sh, ag, *extra):
        call("DELETE", f"/api/sessions/{s}")
    for x in (*made, pid):
        call("DELETE", f"/api/projects/{x}")

print("ALL OK" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
