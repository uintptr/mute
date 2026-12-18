"""New worktree from the page, on the throwaway mute (tests/test-server, port 7710), on throwaway
repos in a temp folder (a bare "origin" with master and feature-x, and a clone): the project
page's button and menu item, the dialog's branches and what it says each will give, creating one,
and deleting its project with the worktree. Chromium by default, or the browser named second.
Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/worktree_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import shutil
import subprocess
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


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


def git(folder, *args):
    return subprocess.run(["git", "-C", folder, "-c", "user.name=mute test", "-c", "user.email=test@example.invalid", *args],
                          check=True, capture_output=True, text=True).stdout.strip()


base = os.path.realpath(tempfile.mkdtemp(prefix="mute-wtui."))
origin, seed, main = (os.path.join(base, n) for n in ("origin.git", "seed", "repo"))
subprocess.run(["git", "init", "-q", "--bare", "-b", "master", origin], check=True)
subprocess.run(["git", "clone", "-q", origin, seed], check=True, capture_output=True)
git(seed, "symbolic-ref", "HEAD", "refs/heads/master")
for name, text in ((".gitignore", ".env\n"), (".worktreeinclude", ".env\n")):  # an .env each new worktree gets
    with open(os.path.join(seed, name), "w") as f:
        f.write(text)
git(seed, "add", ".")
git(seed, "commit", "-q", "-m", "start")
git(seed, "push", "-q", "origin", "master")
git(seed, "checkout", "-q", "-b", "feature-x")
git(seed, "commit", "-q", "--allow-empty", "-m", "feature")
git(seed, "push", "-q", "origin", "feature-x")
subprocess.run(["git", "clone", "-q", origin, main], check=True, capture_output=True)
with open(os.path.join(main, ".env"), "w") as f:
    f.write("KEY=1\n")
root = os.path.join(base, "repo-worktrees")
made = []

try:
    top = call("POST", "/api/projects", {"name": "WT UI repo", "repo": main})["id"]
    made.append(top)
    call("POST", f"/api/projects/{top}/refresh")
    plain = call("POST", "/api/projects", {"name": "WT UI plain", "repo": base})["id"]  # a folder that is no repo
    made.append(plain)
    call("POST", f"/api/projects/{plain}/refresh")

    with sync_playwright() as pw:
        br = launch(pw)
        page = br.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        page.goto(f"{BASE}/#/project/{top}")
        page.locator("#view .crumb .cfolder").wait_for()
        check("the main clone's project is no worktree", page.locator("#view .crumb .cwt").count() == 0)
        check("…and has the plain folder icon", page.locator("#view h1 .pico.wt").count() == 0
              and page.locator(f'#side .trow.proj[data-pid="{top}"] .pico.wt').count() == 0)
        page.goto(f"{BASE}/#/project/{plain}")
        page.locator("#view h1").wait_for()
        check("a project whose folder is no repo has no New worktree", page.locator('#view h1 [data-act="new-worktree"]').count() == 0)
        page.locator(f'#side .trow.proj[data-pid="{plain}"] a.tl').click(button="right")
        check("nor in its menu", page.locator('.menu [data-act="new-worktree"]').count() == 0)
        page.keyboard.press("Escape")

        page.goto(f"{BASE}/#/project/{top}")
        page.locator('#view h1 [data-act="new-worktree"]').click()
        hint = page.locator("#dlg [data-wt-hint]")
        page.wait_for_function("document.querySelector('#dlg [data-wt-hint]')?.textContent.includes('branches to pick from')", timeout=20000)
        options = page.evaluate("[...document.querySelectorAll('#wt-branches option')].map(o => o.value)")
        check("the dialog lists the repo's branches", set(options) == {"master", "feature-x"}, options)
        check("and says a new name makes a branch from origin's default", "origin/master" in hint.inner_text(), hint.inner_text())
        branch = page.locator("#dlg [name=branch]")
        branch.fill("master")
        check("a branch checked out elsewhere: said, in red", "Already checked out in" in hint.inner_text()
              and "bad" in (hint.get_attribute("class") or ""), hint.inner_text())
        branch.fill("feature-x")
        check("origin's branch: tracked, and where it goes", "origin’s feature-x, tracked" in hint.inner_text()
              and f"{root}/feature-x" in hint.inner_text(), hint.inner_text())
        branch.fill("fix/ui")
        check("a new one: from origin/master, in its folder", "A new branch from origin/master" in hint.inner_text()
              and f"{root}/fix-ui" in hint.inner_text(), hint.inner_text())
        check("the project's name follows the branch", page.locator("#dlg [name=name]").get_attribute("placeholder") == "fix/ui")
        check("…and what .worktreeinclude has it copy", "then copies .env from the main clone" in hint.inner_text(), hint.inner_text())
        page.screenshot(path=f"{OUT}/worktree-dialog-{BROWSER}.png")
        page.locator("#dlg button.primary").click()
        check("Create says it copies too", "copying" in page.locator("#dlg button.primary").inner_text(), page.locator("#dlg button.primary").inner_text())
        page.wait_for_function(f"location.hash.startsWith('#/project/') && location.hash !== '#/project/{top}'", timeout=30000)
        new = page.evaluate("location.hash").split("/")[2]
        made.insert(0, new)
        page.locator("#view .crumb .cfolder").wait_for()
        crumb = page.locator("#view .crumb")
        page.wait_for_function("document.querySelector('#view .crumb')?.textContent.includes('fix/ui')", timeout=10000)
        check("Create opens its project: its folder and branch", page.locator("#view .crumb .cfolder").inner_text() == f"{root}/fix-ui"
              and "fix/ui" in crumb.inner_text() and os.path.isdir(f"{root}/fix-ui"), crumb.inner_text())
        check("the folder's tooltip says whose worktree it is", f"a worktree of {main}" in page.locator("#view .crumb .cfolder").get_attribute("title"))
        check("the .env copied, and said", os.path.isfile(f"{root}/fix-ui/.env") and "Copied from the main clone: .env" in page.locator("#toast").inner_text(),
              page.locator("#toast").inner_text())
        wt = page.locator("#view .crumb .cwt")
        check("so does the breadcrumb, after the folder", wt.inner_text() == f"worktree of {main}"
              and crumb.inner_text().index("worktree of") > crumb.inner_text().index("fix-ui"), crumb.inner_text())
        check("its clone links to the clone's project", wt.locator("a").get_attribute("href") == f"#/project/{top}")
        check("in yellow", wt.evaluate("e => getComputedStyle(e).color") == "rgb(232, 208, 106)"
              == wt.locator("a").evaluate("e => getComputedStyle(e).color"), wt.evaluate("e => getComputedStyle(e).color"))
        check("it is inside the repo's project in the Explorer",
              page.evaluate(f"""(() => {{ const rows = [...document.querySelectorAll('#side .trow.proj')].map(r => r.dataset.pid);
                  return rows.indexOf('{new}') === rows.indexOf('{top}') + 1; }})()""")
              and call("GET", "/api/state") and next(p for p in call("GET", "/api/state")["projects"] if p["id"] == new)["parent"] == top)
        icon = f'#side .trow.proj[data-pid="{new}"] .pico'
        check("its folder icon has a branch in it, in the Explorer and the page's title",
              page.locator(f"{icon}.wt svg path.br").count() == 1 and page.locator("#view h1 .pico.wt").count() == 1)
        check("filled, the branch is cut out of the folder (the mask is in the page)",
              page.evaluate(f"""(() => {{ const i = document.querySelector('{icon}'); const fo = i.querySelector('path.fo');
                  return !i.classList.contains('closed') || (getComputedStyle(fo).mask || getComputedStyle(fo).maskImage || '').includes('mute-wt-cut')
                    && !!document.getElementById('mute-wt-cut'); }})()"""))
        check("its row's tooltip says whose worktree it is", f"a worktree of {main}" in (page.get_attribute(f'#side .trow.proj[data-pid="{new}"] a.tl', "title") or ""))
        page.screenshot(path=f"{OUT}/worktree-project-{BROWSER}.png")

        # The menu offers it too, and the same branch is refused there in git's words.
        page.locator(f'#side .trow.proj[data-pid="{new}"] a.tl').click(button="right")
        check("its menu shows the worktree icon before New worktree…",
              page.locator('.menu [data-act="new-worktree"] .mico.worktree svg path.br').count() == 1)
        page.screenshot(path=f"{OUT}/worktree-menu-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 700, "height": 560})
        page.locator('.menu [data-act="new-worktree"]').click()
        page.wait_for_function("document.querySelector('#dlg [data-wt-hint]')?.textContent.includes('branches to pick from')", timeout=20000)
        check("from a worktree's menu: the same repo's dialog", page.locator("#dlg h2").inner_text() == f"New worktree of {main}")
        page.locator("#dlg [name=branch]").fill("fix/ui")
        check("its own branch: checked out in it", f"Already checked out in {root}/fix-ui" in hint.inner_text(), hint.inner_text())
        page.locator("#dlg button.primary").click()
        page.locator("#dlg [data-error]:not([hidden])").wait_for(timeout=20000)
        check("Create says why git refused, and the dialog stays", "already exists" in page.locator("#dlg [data-error]").inner_text()
              and page.locator("#dlg[open]").count() == 1, page.locator("#dlg [data-error]").inner_text())
        page.keyboard.press("Escape")

        # Deleting its project with the worktree.
        page.goto(f"{BASE}/#/project/{new}")
        page.locator('#view h1 [data-act="project-settings"]').click()
        page.locator('#dlg [data-act="delete-project"]').click()
        box = page.locator("#dlg [name=worktree]")
        box.wait_for()
        check("Delete offers to remove its worktree, checked", box.is_checked() and f"{root}/fix-ui" in page.locator("#dlg").inner_text())
        try:
            page.wait_for_function("document.querySelector('#dlg [data-size]')?.textContent.startsWith('Frees')", timeout=20000)
            freed = True
        except Exception:
            freed = False
        check("…and says the space it frees", freed, page.locator("#dlg").inner_text())
        page.screenshot(path=f"{OUT}/worktree-delete-{BROWSER}.png")
        page.locator('#dlg button[value="yes"]').click()
        page.wait_for_function("location.hash === '#/projects'", timeout=20000)
        check("the project and its folder are gone, the branch stays", not os.path.exists(f"{root}/fix-ui")
              and all(p["id"] != new for p in call("GET", "/api/state")["projects"]) and git(main, "branch", "--list", "fix/ui"))
        made.remove(new)

        # The repo's Worktrees card (asked for on 2026-12-17, disk space): one with a session and a
        # change in it, one whose folder was deleted by hand.
        hand, gone = os.path.join(root, "hand"), os.path.join(root, "gone")
        git(main, "worktree", "add", "-q", "-b", "hand", hand)
        git(main, "worktree", "add", "-q", "-b", "gone", gone)
        shutil.rmtree(gone)
        with open(os.path.join(hand, "notes.txt"), "w") as f:
            f.write("not committed\n")
        sid = call("POST", "/api/sessions", {"project": top, "name": "hand shell", "cwd": hand, "command": "sleep 100000"})["id"]
        call("POST", f"/api/projects/{top}/refresh")
        page.goto(f"{BASE}/#/project/{top}")
        card = page.locator(f'#view [data-key="wts-{top}"]')
        card.locator(".wtrow").nth(1).wait_for(timeout=20000)
        rows = card.locator(".wtrow")
        check("the repo's page lists its worktrees", rows.count() == 2 and "hand" in card.inner_text() and "folder gone" in card.inner_text(), card.inner_text())
        check("one without a project: no project, the session in it, Remove", "no project" in rows.nth(1).inner_text() + rows.nth(0).inner_text()
              and "1 session in it" in card.inner_text() and card.locator('[data-act="remove-worktree"]').count() == 1, card.inner_text())
        check("Prune for the folder gone", card.locator('[data-act="prune-worktrees"]').inner_text() == "Prune 1")
        card.locator('[data-act="measure-worktrees"]').click()
        page.wait_for_function(f"""!document.querySelector('[data-key="wts-{top}"]').textContent.includes('not measured')
            && !document.querySelector('[data-key="wts-{top}"]').textContent.includes('measuring')""", timeout=30000)
        check("Measure sizes gives its size and the total", "KB" in card.inner_text() or "MB" in card.inner_text(), card.inner_text())
        page.screenshot(path=f"{OUT}/worktree-card-{BROWSER}.png")
        card.locator('[data-act="remove-worktree"]').click()
        page.wait_for_selector("#dlg [name=discard]", timeout=20000)
        go_btn = page.locator('#dlg button[value="yes"]')
        text = page.locator("#dlg").inner_text()
        check("Remove says what it closes and the change it has", "Closes what runs in it: hand shell" in text and "1 uncommitted change" in text and "notes.txt" in text, text)
        check("…and won't go until Discard them is ticked", go_btn.is_disabled())
        page.screenshot(path=f"{OUT}/worktree-remove-{BROWSER}.png")
        page.locator("#dlg [name=discard]").check()
        check("…then it will", go_btn.is_enabled())
        go_btn.click()
        page.wait_for_function(f"!document.querySelector('[data-key=\"wts-{top}\"]')?.textContent.includes('hand')", timeout=30000)
        check("removed: its folder, the session in it", not os.path.exists(hand)
              and all(x["id"] != sid for x in call("GET", "/api/state")["sessions"]))
        card.locator('[data-act="prune-worktrees"]').click()
        page.wait_for_function(f"!document.querySelector('[data-key=\"wts-{top}\"]')", timeout=30000)
        check("Prune: none left, and the card goes", "gone" not in git(main, "worktree", "list"))

        # New session in a new worktree (asked for on 2026-12-17).
        page.goto(f"{BASE}/#/project/{plain}")
        page.locator('#view [data-act="new-session"]').first.click()
        page.wait_for_selector("#dlg [name=project]")
        check("New session: no worktree for a folder that is no repo", page.locator('#dlg [data-show="wt"]').is_hidden())
        page.select_option("#dlg [name=project]", top)
        check("…but for one that is", page.locator('#dlg [data-show="wt"]').is_visible())
        page.locator("#dlg [name=wt]").check()
        page.wait_for_function("document.querySelector('#dlg [data-wt-hint]')?.textContent.includes('branches to pick from')", timeout=20000)
        check("ticked: the branch, and the folder set aside", page.locator("#dlg [name=branch]").is_visible()
              and page.locator("#dlg [name=cwd]").is_disabled())
        page.locator('#dlg input[name=agent][value=""]').check()
        page.locator("#dlg [name=branch]").fill("master")
        check("a branch checked out elsewhere: said, in red", "Already checked out in" in page.locator("#dlg [data-wt-hint]").inner_text())
        page.screenshot(path=f"{OUT}/worktree-session-{BROWSER}.png")
        page.locator("#dlg button.primary").click()
        page.locator("#dlg [data-error]:not([hidden])").wait_for(timeout=20000)
        check("Start says why git refused, and the dialog stays", page.locator("#dlg[open]").count() == 1
              and page.locator("#dlg [data-error]").inner_text() != "", page.locator("#dlg [data-error]").inner_text())
        page.locator("#dlg [name=branch]").fill("fix/session")
        page.locator("#dlg button.primary").click()
        page.wait_for_function("!document.querySelector('#dlg[open]')", timeout=30000)
        st = call("GET", "/api/state")
        wp = next((x for x in st["projects"] if x["name"] == "fix/session"), None)
        ws = next((x for x in st["sessions"] if wp and x["project"] == wp["id"]), None)
        if wp:
            made.append(wp["id"])
        check("Start: the worktree, its sub-project, and the shell in it",
              wp and wp["parent"] == top and wp["repo"] == f"{root}/fix-session" and os.path.isdir(f"{root}/fix-session")
              and ws and ws["cwd"] == f"{root}/fix-session", (wp, ws))
        check("…with its .env copied, and said", os.path.isfile(f"{root}/fix-session/.env")
              and "Copied from the main clone: .env" in page.locator("#toast").inner_text(), page.locator("#toast").inner_text())
        if ws:
            call("DELETE", f"/api/sessions/{ws['id']}")
        check("no page errors", not errors, errors)

        # A phone: the dialog fits.
        ctx = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        ph = ctx.new_page()
        ph.goto(f"{BASE}/#/project/{top}")
        ph.locator('#view h1 [data-act="new-worktree"]').click()
        ph.wait_for_function("document.querySelector('#dlg [data-wt-hint]')?.textContent.includes('branches to pick from')", timeout=20000)
        ph.locator("#dlg [name=branch]").fill("feature-x")
        check("phone: the dialog fits the screen", ph.evaluate("document.querySelector('#dlg').getBoundingClientRect().right <= innerWidth"))
        ph.screenshot(path=f"{OUT}/worktree-phone-{BROWSER}.png")
        ctx.close()
        br.close()
finally:
    for p in made:
        try:
            call("DELETE", f"/api/projects/{p}")
        except urllib.error.HTTPError:
            pass
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
