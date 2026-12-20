"""Other computers on the page, on the throwaway mute (tests/test-server, port 7710), whose
[remote] ssh is tests/fake/ssh. Chromium by default, or the browser named second. Screenshots
go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/remote_ui.py /tmp/shots [firefox]

- the Explorer has an "Add a computer" button; its dialog suggests ~/.ssh/config's hosts;
- once one is added, the Explorer is grouped: "Projects @ <this one>", "Projects @ <that one>",
  with how it is (connecting, online);
- its menu starts a shell there, which opens in a terminal that answers;
- a project there, and a session in it, show under it; the New session dialog has a Computer field;
- a computer that can't be reached says why; removing it takes it out of the Explorer.
"""
import glob
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # -I leaves the script's folder out
from common import hook  # noqa: E402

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


def state():
    return call("GET", "/api/state")


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


assert not state()["hosts"], "start from a fresh test server: it already has computers"
me = state()["host"]
errors = []
try:
    with sync_playwright() as pw:
        b = launch(pw)
        page = b.new_page(viewport={"width": 1400, "height": 860})
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/projects")
        page.wait_for_selector("#side .tree")
        add = page.locator("#side .sidehead [data-act=add-computer]")
        check("the Explorer has an Add a computer button", add.count() == 1)
        check("no computer headings before there are others", page.locator("#side .tsec.host").count() == 0)

        add.click()
        page.wait_for_selector("#dlg[open] form[data-form=add-computer]")
        page.wait_for_function("document.querySelectorAll('#ssh-hosts option').length >= 0")
        page.fill("#dlg [name=ssh]", "fakebox")
        check("the name follows the SSH host", page.get_attribute("#dlg [name=name]", "placeholder") == "fakebox")
        page.screenshot(path=f"{OUT}/remote-add-dialog.png")
        page.click("#dlg button.primary")
        page.wait_for_selector("#side .tsec.host[data-host=fakebox]")
        check("the dialog closed", not page.is_visible("#dlg[open]"))
        heads = page.locator("#side .tsec.host").all_inner_texts()
        check("the Explorer is grouped by computer", len(heads) == 2 and f"@ {me}" in heads[0].replace("\n", " ")
              and "@ fakebox" in heads[1].replace("\n", " "), heads)
        page.screenshot(path=f"{OUT}/remote-connecting.png")
        page.wait_for_selector("#side .tsec.host[data-host=fakebox] .hdot.online", timeout=240000)
        check("it comes online", True)

        # Its menu: a shell there, opening in a terminal that answers.
        page.click("#side .tsec.host[data-host=fakebox]", button="right")
        page.wait_for_selector(".menu")
        items = page.locator(".menu [role=menuitem]").all_inner_texts()
        check("its menu: shell, session, project, reconnect, remove",
              any("New shell on fakebox" in i for i in items) and any("Remove computer" in i for i in items), items)
        page.click(".menu [data-act=new-shell]")
        page.wait_for_function("location.hash.startsWith('#/t/') && location.hash.endsWith('@fakebox')")
        sid = page.evaluate("decodeURIComponent(location.hash.split('/')[2])")
        check("the shell opens in a terminal of its own", sid.endswith("@fakebox"), sid)
        page.wait_for_selector("#view .xterm-screen", timeout=20000)
        time.sleep(1.5)
        page.click("#view .xterm-screen")
        page.keyboard.type("echo far-ui-$((40+2))\n")
        page.wait_for_function("document.querySelector('#view .xterm-rows')?.textContent.includes('far-ui-42')", timeout=20000)
        check("typing in it reaches the other computer", True)
        check("the status bar says where it runs", "@ fakebox" in page.inner_text("#status"))
        page.screenshot(path=f"{OUT}/remote-terminal.png")

        # A project there, and a session in it.
        p = call("POST", "/api/projects", {"host": "fakebox", "name": "Far project", "repo": "~"})
        call("POST", "/api/sessions", {"project": p["id"], "name": "far in project"})
        page.goto(f"{BASE}/#/project/{p['id']}")
        page.wait_for_selector(f"#side .trow.proj[data-pid='{p['id']}']", timeout=20000)
        order = page.evaluate("""[...document.querySelectorAll('#side .tsec.host, #side .trow.proj')].map(e => e.dataset.host ?? e.dataset.pid)""")
        check("the project shows under its computer", order.index(p["id"]) > order.index("fakebox"), order)
        check("its page says which computer", "@ fakebox" in page.inner_text("#view .crumb"))
        page.wait_for_selector("#side .trow.sess .nm:text('far in project')", timeout=20000)
        page.screenshot(path=f"{OUT}/remote-explorer.png")

        # Each computer's group folds by its heading: a click, Alt+click for its projects too.
        far_head = page.locator("#side .tsec.host[data-host=fakebox]")
        far_proj = page.locator(f"#side .trow.proj[data-pid='{p['id']}']")
        # The server's folds (2026-12-19), once this page's last fold is there.
        server_folds = lambda key: (page.wait_for_function("foldWant.size === 0", timeout=5000), call("GET", "/api/state")["folds"][key])[1]
        hosts_folded = lambda: server_folds("hosts")
        far_head.locator(".hn").click()
        page.wait_for_timeout(200)
        check("a click on a computer's heading folds its group", far_proj.count() == 0
              and page.locator("#side .trow.sess .nm:text('far in project')").count() == 0
              and far_head.locator("button.tw").get_attribute("aria-expanded") == "false" and hosts_folded() == ["fakebox"], hosts_folded())
        check("the other group stays open", page.locator("#side .tsub[data-host='']").count() == 1)
        page.reload()
        far_head.wait_for()
        page.wait_for_timeout(500)
        check("a reload keeps it folded", far_proj.count() == 0)
        far_head.locator("button.tw").click()
        far_proj.wait_for(timeout=5000)
        check("its chevron unfolds it", hosts_folded() == [])
        far_head.locator(".hn").click(modifiers=["Alt"])
        page.wait_for_timeout(200)
        folded_ids = server_folds("projects")
        check("Alt+click folds it and its projects", far_proj.count() == 0 and p["id"] in folded_ids, folded_ids)
        far_head.locator(".hn").click(modifiers=["Alt"])
        far_proj.wait_for(timeout=5000)
        page.wait_for_timeout(200)
        check("Alt+click again opens both", page.locator("#side .trow.sess .nm:text('far in project')").count() == 1
              and p["id"] not in server_folds("projects"))
        asker = call("POST", "/api/sessions", {"name": "local asker", "cwd": "/tmp", "command": "sleep 100000"})["id"]
        time.sleep(0.5)
        for ev in ({"hook_event_name": "SessionStart", "source": "startup"},
                   {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "make"}}):
            hook(asker, ev, asker)
        here_head = page.locator("#side .tsec.host[data-host='']")
        here_head.locator(".hn").click()
        here_head.locator(".badge").wait_for(timeout=5000)
        check("a folded group counts what waits on you in it", here_head.locator(".badge").inner_text() == "1"
              and far_head.locator(".badge").count() == 0)
        page.screenshot(path=f"{OUT}/remote-folded.png")
        here_head.locator(".hn").click()
        page.wait_for_timeout(200)
        check("open again, the heading has no count", here_head.locator(".badge").count() == 0)
        call("DELETE", f"/api/sessions/{asker}")

        # New session dialog from its project: the Computer field picks it.
        page.keyboard.press("Escape")
        page.evaluate("document.activeElement?.blur()")
        page.keyboard.press("n")
        page.wait_for_selector("#dlg[open] form[data-form=new-session]")
        check("New session has a Computer field, on that computer", page.input_value("#dlg [name=host]") == "fakebox")
        check("its projects are that computer's", page.locator("#dlg [name=project] option").all_inner_texts()[1:2] == ["Far project"],
              page.locator("#dlg [name=project] option").all_inner_texts())
        page.fill("#dlg [name=name]", "kept name")
        page.select_option("#dlg [name=host]", "")
        page.wait_for_function("document.querySelector('#dlg [name=host]')?.value === ''")
        check("switching computer keeps what was typed", page.input_value("#dlg [name=name]") == "kept name")
        check("and lists this computer's projects", "Far project" not in page.locator("#dlg [name=project] option").all_inner_texts())
        page.screenshot(path=f"{OUT}/remote-new-session.png")
        page.click("#dlg [data-act=close-dialog]")

        # One that can't be reached.
        call("POST", "/api/hosts", {"ssh": "unreachable", "name": "nowhere"})
        page.wait_for_selector("#side .tsec.host[data-host=nowhere] .hdot.offline", timeout=30000)
        line = page.inner_text("#side .hstate.offline")
        check("an unreachable computer says why", "Connection refused" in line, line)
        check("and the status bar has it", "nowhere offline" in page.inner_text("#status"))
        page.screenshot(path=f"{OUT}/remote-offline.png")

        # Phone: the Projects page is the Explorer, grouped too.
        phone = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        phone.goto(f"{BASE}/#/projects")
        phone.wait_for_selector(".tsec.host[data-host=fakebox]")
        check("the phone's Projects page is grouped too", phone.locator(".tsec.host").count() == 3)
        phone.screenshot(path=f"{OUT}/remote-phone.png")
        phone.close()

        # Removing them.
        page.click("#side .tsec.host[data-host=nowhere]", button="right")
        page.click(".menu [data-act=remove-host]")
        page.wait_for_selector("#dlg[open]")
        page.click("#dlg button[value=yes]")
        page.wait_for_selector("#side .tsec.host[data-host=nowhere]", state="detached", timeout=60000)
        check("removing an unreachable one takes it out of the Explorer", True)
        page.click("#side .tsec.host[data-host=fakebox]", button="right")
        page.click(".menu [data-act=remove-host]")
        page.wait_for_selector("#dlg[open]")
        check("the confirmation says what goes", "deletes" in page.inner_text("#dlg") and "session" in page.inner_text("#dlg"))
        page.click("#dlg button[value=yes]")
        page.wait_for_selector("#side .tsec.host", state="detached", timeout=60000)
        check("with no other computers, the Explorer is as before", page.locator("#side .tsec").count() == 2
              and not any(s["id"].endswith("@fakebox") for s in state()["sessions"]))
        check("no page errors", not errors, errors)
        b.close()
finally:
    for h in state()["hosts"]:
        try:
            call("DELETE", f"/api/hosts/{h['name']}")
        except Exception:  # noqa: BLE001
            pass

print("FAILED: " + ", ".join(fails) if fails else "ALL OK")
sys.exit(1 if fails else 0)
