"""A sub-project without a folder of its own, on the page, on the throwaway mute (tests/test-server,
port 7710): what its breadcrumb, New shell and dialogs say, and where its shell starts. Then the
folders a Folder field offers as it is typed: keys, a click, the breadcrumb's box, a phone. Chromium
by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/folders_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import shutil
import sys
import tempfile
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


def state():
    return call("GET", "/api/state")


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


base = tempfile.mkdtemp(prefix="mute-fui.")
folder = os.path.join(base, "parent-folder")
os.mkdir(folder)
short = folder.replace(os.path.expanduser("~"), "~", 1)
top = call("POST", "/api/projects", {"name": "Topfolder", "repo": folder})["id"]
sub = call("POST", "/api/projects", {"name": "Subnofolder", "parent": top})["id"]
made_projects = [sub, top]
default = state().get("default_folder") or "~"

try:
    with sync_playwright() as pw:
        b = launch(pw)
        page = b.new_page(viewport={"width": 1500, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/project/{sub}")
        crumb = page.locator("#view .cfolder")
        crumb.wait_for()
        check("the breadcrumb shows the parent's folder, as the parent's",
              "inherited" in crumb.get_attribute("class") and short in crumb.inner_text() and "Topfolder's" in crumb.inner_text(), crumb.inner_text())
        tip = page.locator("#new-shell").get_attribute("title")
        check("+ New shell says it starts there, in the sub-project", f"in {short}, in Subnofolder" in tip, tip)
        check("the PR card says whose folder it works in", page.locator("#view .note", has_text="works in Topfolder's folder").count() == 1)
        page.screenshot(path=f"{OUT}/desk-subproject-folder.png")

        before = {s["id"] for s in state()["sessions"]}
        page.click("#new-shell")
        page.wait_for_timeout(800)
        new = [s for s in state()["sessions"] if s["id"] not in before]
        made_sessions = [s["id"] for s in new]
        check("+ New shell starts it in the sub-project, in the parent's folder",
              len(new) == 1 and new[0]["project"] == sub and new[0]["cwd"] == folder, [(s["project"], s["cwd"]) for s in new])

        # New sub-project of the parent: the folder is left to follow it
        page.goto(f"{BASE}/#/project/{top}")
        page.locator("#view [data-act=new-project]").first.click()
        page.wait_for_selector("#dlg [name=repo]")
        repo = page.locator("#dlg [name=repo]")
        check("New sub-project: the folder starts empty", repo.input_value() == "", repo.input_value())
        check("and Start Claude in the folder starts unchecked", not page.locator("#dlg [name=start]").is_checked())
        check("and its placeholder says it means the parent's", f"Topfolder's, {short}" in repo.get_attribute("placeholder"), repo.get_attribute("placeholder"))
        page.locator("#dlg [name=parent]").select_option("")
        check("made top-level, it is filled in with the default folder", repo.input_value() == default and "e.g." in repo.get_attribute("placeholder"),
              (repo.input_value(), default))
        page.locator("#dlg [name=parent]").select_option(top)
        check("inside again, it is empty again", repo.input_value() == "")
        repo.fill("/somewhere/typed")
        page.locator("#dlg [name=parent]").select_option("")
        check("a folder typed by hand stays put", repo.input_value() == "/somewhere/typed")
        page.keyboard.press("Escape")

        # Project settings of the sub-project
        page.goto(f"{BASE}/#/project/{sub}")
        page.locator("#view [data-act=project-settings]").first.click()
        page.wait_for_selector("#dlg [name=repo]")
        ph = page.locator("#dlg [name=repo]").get_attribute("placeholder")
        check("Project settings: an empty folder means the parent's", f"Topfolder's, {short}" in ph, ph)
        page.keyboard.press("Escape")

        # New session from the sub-project's page: the Folder is filled in with the parent's
        page.keyboard.press("n")
        page.wait_for_selector("#dlg [name=cwd]")
        check("New session: the Folder is the parent's", page.locator("#dlg [name=cwd]").input_value() == folder,
              page.locator("#dlg [name=cwd]").input_value())
        page.keyboard.press("Escape")

        # The Folder field offers the folders there as it is typed (fsug in app.js)
        for n in ("pick-one", "pick-two", "pick-two/inside"):
            os.makedirs(os.path.join(base, n))
        page.keyboard.press("n")
        cwd = page.locator("#dlg [name=cwd]")
        cwd.wait_for()
        cwd.fill("")
        cwd.press_sequentially(f"{base}/pi")
        items = page.locator("#dlg .fsug li")
        items.first.wait_for(timeout=5000)
        check("typing a folder lists those that start with it", items.all_text_contents() == [f"{base}/pick-one/", f"{base}/pick-two/"], items.all_text_contents())
        page.screenshot(path=f"{OUT}/desk-folder-suggest.png")
        page.keyboard.press("Tab")
        page.wait_for_timeout(400)
        check("Tab completes what they all start with", cwd.input_value() == f"{base}/pick-", cwd.input_value())
        check("and the field keeps the focus", page.evaluate("document.activeElement.name") == "cwd")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        page.wait_for_timeout(400)
        check("↓ ↓ Enter takes the second, with a / to go on", cwd.input_value() == f"{base}/pick-two/", cwd.input_value())
        check("that Enter started nothing", page.locator("#dlg[open]").count() == 1)
        items.first.wait_for(timeout=5000)
        check("then what is inside it is offered", items.all_text_contents() == [f"{base}/pick-two/inside/"], items.all_text_contents())
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        check("Escape closes the list and only the list", items.count() == 0 and page.locator("#dlg[open]").count() == 1)
        cwd.fill("")
        cwd.press_sequentially(f"{base}/pick-o")
        items.first.wait_for(timeout=5000)
        items.first.click()
        page.wait_for_timeout(400)
        check("a click takes one", cwd.input_value() == f"{base}/pick-one/", cwd.input_value())
        check("and the field keeps the focus", page.evaluate("document.activeElement.name") == "cwd")
        page.check('#dlg [name=agent][value=""]')
        cwd.focus()
        before = {s["id"] for s in state()["sessions"]}
        page.keyboard.press("Enter")
        page.wait_for_timeout(1000)
        new = [s for s in state()["sessions"] if s["id"] not in before]
        made_sessions += [s["id"] for s in new]
        check("Enter with nothing picked starts it there, without the /", len(new) == 1 and new[0]["cwd"] == f"{base}/pick-one",
              [s["cwd"] for s in new])
        page.goto(f"{BASE}/#/project/{sub}")
        crumb.wait_for()

        # Giving it its own folder: the breadcrumb shows that one
        call("PATCH", f"/api/projects/{sub}", {"repo": base})
        page.wait_for_timeout(600)
        check("with a folder of its own, the breadcrumb is that one", "inherited" not in crumb.get_attribute("class")
              and base.replace(os.path.expanduser("~"), "~", 1) in crumb.inner_text(), crumb.inner_text())

        # The breadcrumb's folder box offers them too, from the page's body
        crumb.dblclick()
        box = page.locator("#view input.rename")
        box.wait_for()
        box.fill("")
        box.press_sequentially(f"{base}/pick-t")
        li = page.locator("body > .fsug li")
        li.first.wait_for(timeout=5000)
        check("the breadcrumb's folder box lists them too", li.all_text_contents() == [f"{base}/pick-two/"], li.all_text_contents())
        page.screenshot(path=f"{OUT}/desk-folder-suggest-crumb.png")
        page.keyboard.press("Tab")
        page.wait_for_timeout(400)
        check("Tab there takes the only one", box.input_value() == f"{base}/pick-two/", box.input_value())
        page.keyboard.press("Enter")
        page.wait_for_timeout(800)
        repo_now = next(p for p in state()["projects"] if p["id"] == sub)["repo"]
        check("Enter saves it, without the /", repo_now == f"{base}/pick-two", repo_now)
        check("and the list is gone", page.locator(".fsug").count() == 0)

        # On a phone
        phone = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True)
        phone.on("pageerror", lambda e: errors.append(str(e)))
        phone.goto(f"{BASE}/#/project/{sub}")
        phone.wait_for_selector("#view")
        phone.evaluate(f"newSessionDialog({{project: {json.dumps(sub)}}})")
        pcwd = phone.locator("#dlg [name=cwd]")
        pcwd.wait_for()
        pcwd.fill("")
        pcwd.press_sequentially(f"{base}/p")
        phone.locator("#dlg .fsug li").first.wait_for(timeout=5000)
        phone.screenshot(path=f"{OUT}/phone-folder-suggest.png")
        phone.locator("#dlg .fsug li", has_text="pick-one").tap()
        phone.wait_for_timeout(400)
        check("a tap takes one, on a phone", pcwd.input_value() == f"{base}/pick-one/", pcwd.input_value())
        phone.close()
        check("no page errors", not errors, errors[:3])
        b.close()
finally:
    for s in state()["sessions"]:
        if s["project"] in made_projects:
            call("DELETE", f"/api/sessions/{s['id']}")
    for pid in made_projects:
        try:
            call("DELETE", f"/api/projects/{pid}")
        except Exception:
            pass
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
