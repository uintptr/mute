"""A project page's breadcrumb, on the throwaway mute (tests/test-server, port 7710): the folder
first (two checkouts of one repo looked the same), then the GitHub repo and the branch, then the
other projects in the same folder or on the same pull request. Folders in the home folder show
without "~/", the home folder as ~, others in full; a Folder box keeps "~/". The PRs are canned: the fake gh
answers for the made-up repo mute-test/builds from <test dir>/gh-prs/<branch>.json (the newest
/tmp/mute-test.* unless PRS is given). Chromium by default, or the browser named second.
Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/crumb_ui.py /tmp/shots [firefox] [PRS]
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
PRS = sys.argv[3] if len(sys.argv) > 3 else max(glob.glob("/tmp/mute-test.*/gh-prs"), key=os.path.getmtime)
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


def repo(name, branch):
    """A folder on `branch` whose origin is the made-up repo."""
    folder = os.path.join(base, name)
    os.mkdir(folder)
    for args in (("init", "-q", "-b", branch),
                 ("-c", "user.name=mute test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", "start"),
                 ("remote", "add", "origin", "https://github.com/mute-test/builds.git")):
        subprocess.run(["git", "-C", folder, *args], check=True, capture_output=True)
    return folder


def pr(branch, number):
    with open(os.path.join(PRS, f"{branch}.json"), "w") as f:
        json.dump({"number": number, "title": f"Change {number}", "url": f"https://github.com/mute-test/builds/pull/{number}",
                   "state": "OPEN", "isDraft": False, "reviewDecision": "", "headRefName": branch, "mergedAt": None,
                   "statusCheckRollup": []}, f)


home = os.path.expanduser("~")
MUTE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # a folder in the home folder
base = os.path.realpath(tempfile.mkdtemp(prefix="mute-crumb."))
made = []
try:
    one, two, other = repo("checkout-one", "shared"), repo("checkout-two", "shared"), repo("elsewhere", "own")
    pr("shared", 91)
    pr("own", 92)
    short = lambda f: f  # outside the home folder: the full path
    pid = {}
    for name, body in (("Alpha", {"repo": one}), ("Bravo", {"repo": two}), ("Charlie", {"repo": one}), ("Delta", {"repo": other})):
        pid[name] = call("POST", "/api/projects", {"name": name, **body})["id"]
        made.append(pid[name])
    pid["Echo"] = call("POST", "/api/projects", {"name": "Echo", "parent": pid["Alpha"]})["id"]  # in Alpha's folder, not its own
    made.insert(0, pid["Echo"])
    for name, folder in (("Homely", MUTE), ("Home", home)):
        pid[name] = call("POST", "/api/projects", {"name": name, "repo": folder})["id"]
        made.append(pid[name])
    sid = call("POST", "/api/sessions", {"name": "home-shell", "cwd": MUTE})["id"]
    for name in ("Alpha", "Bravo", "Charlie", "Delta"):
        call("POST", f"/api/projects/{pid[name]}/refresh")

    with sync_playwright() as pw:
        br = launch(pw)
        page = br.new_page(viewport={"width": 1500, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def crumb(name, ready=" · "):
            page.goto(f"{BASE}/#/project/{pid[name]}")
            c = page.locator("#view .crumb")
            c.wait_for()
            page.wait_for_function(f"document.querySelector('#view .crumb')?.textContent.includes({json.dumps(ready)})", timeout=5000)
            return c

        c = crumb("Alpha")
        text = " ".join(c.inner_text().split())
        check("the folder comes first, then the repo and the branch",
              f"{short(one)} · mute-test/builds · shared" in text and c.locator(".cfolder").inner_text() == short(one), text)
        repo_link = c.locator("a.crepo")
        check("the repo links to GitHub, in a new tab", repo_link.get_attribute("href") == "https://github.com/mute-test/builds"
              and repo_link.get_attribute("target") == "_blank", repo_link.get_attribute("href"))
        also = {a.inner_text(): a.get_attribute("title") for a in c.locator(".calso a").all()}
        check("also: the project in the same folder and the one on the same PR",
              set(also) == {"Bravo", "Charlie"} and "same folder and same PR #91" in also["Charlie"]
              and also["Bravo"].startswith("Bravo: same PR #91, in ") and short(two) in also["Bravo"], also)
        check("not the sub-project that only works in its folder", "Echo" not in also)
        page.screenshot(path=f"{OUT}/crumb-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 1500, "height": 220})
        c.locator(".calso a", has_text="Bravo").click()
        page.wait_for_function(f"location.hash === '#/project/{pid['Bravo']}'", timeout=5000)
        check("its links go to those projects", True)

        c = crumb("Bravo")
        also = {a.inner_text(): a.get_attribute("title") for a in c.locator(".calso a").all()}
        check("from the other checkout: both, on the same PR only", set(also) == {"Alpha", "Charlie"}
              and all("same PR #91" in t and "same folder" not in t for t in also.values()), also)
        check("its own folder, not the other checkout's", c.locator(".cfolder").inner_text() == short(two))

        c = crumb("Delta")
        check("a project alone in its folder and PR: no also", c.locator(".calso").count() == 0
              and f"{short(other)} · mute-test/builds · own" in " ".join(c.inner_text().split()), c.inner_text())

        c = crumb("Echo")
        check("a sub-project in its parent's folder says whose, with no repo", "Alpha's" in c.inner_text()
              and c.locator("a.crepo").count() == 0 and c.locator(".calso").count() == 0, c.inner_text())

        rel = os.path.relpath(MUTE, home)
        c = crumb("Homely", rel)
        f = c.locator(".cfolder")
        check("a folder in the home folder shows without ~/", f.inner_text() == rel and "~" not in c.inner_text(), c.inner_text())
        check("its tooltip has the full path", MUTE in f.get_attribute("title"), f.get_attribute("title"))
        f.dblclick()
        check("its Folder box keeps ~/, which is what it saves", c.locator("input.rename").input_value() == f"~/{rel}",
              c.locator("input.rename").input_value())
        page.keyboard.press("Escape")
        c = crumb("Home", "~")
        check("the home folder itself is ~", c.locator(".cfolder").inner_text() == "~", c.locator(".cfolder").inner_text())

        page.goto(f"{BASE}/#/t/{sid}")
        bar = page.locator("#view .tview .thead span.muted.small")
        bar.wait_for()
        check("a terminal's bar shows its folder without ~/", bar.inner_text().endswith(f" · {rel}"), bar.inner_text())
        page.locator("#view .tview .xterm").wait_for()
        page.wait_for_timeout(500)
        page.keyboard.type("printf '\\033]0;%s\\007' \"~/${PWD#$HOME/}\"")
        page.keyboard.press("Enter")
        # The Explorer shows a session's name alone (asked for on 2026-12-17); the line is its tooltip.
        line = page.locator(f'#side .trow.sess[data-sid="{sid}"] a.tl')
        page.wait_for_function(f"document.querySelector('#side .trow.sess[data-sid=\"{sid}\"] a.tl')?.title.includes({json.dumps(f' · {rel} (')})", timeout=8000)
        check("the Explorer's tooltip: a title that is a folder (~/…) shows the same way", f" · {rel} (" in line.get_attribute("title"), line.get_attribute("title"))
        check("and its row shows the name alone", line.inner_text().strip() == line.locator(".nm").inner_text().strip(), line.inner_text())
        page.screenshot(path=f"{OUT}/home-paths-{BROWSER}.png", clip={"x": 0, "y": 0, "width": 1500, "height": 260})

        c = crumb("Alpha")
        c.locator(".cfolder").dblclick()
        box = c.locator("input.rename")
        check("a double-click on the folder still gives its box, with the folder in it", box.count() == 1 and box.input_value() == short(one))
        page.keyboard.press("Escape")
        page.wait_for_timeout(200)
        check("Escape leaves it as it was", c.locator("input.rename").count() == 0 and c.locator(".cfolder").inner_text() == short(one))
        check("no page errors", not errors, errors)

        ctx = br.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
        ph = ctx.new_page()
        ph.goto(f"{BASE}/#/project/{pid['Alpha']}")
        pc = ph.locator("#view .crumb")
        pc.wait_for()
        ph.wait_for_selector("#view .crumb .calso", timeout=5000)
        width = ph.evaluate("document.querySelector('#view .crumb').scrollWidth <= document.documentElement.clientWidth")
        check("phone: the breadcrumb wraps inside the screen", width)
        ph.screenshot(path=f"{OUT}/crumb-phone-{BROWSER}.png")
        ctx.close()
        br.close()
finally:
    if "sid" in globals():
        call("DELETE", f"/api/sessions/{sid}")
    for p in made:
        call("DELETE", f"/api/projects/{p}")
    for branch in ("shared", "own"):
        try:
            os.remove(os.path.join(PRS, f"{branch}.json"))
        except FileNotFoundError:
            pass
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
