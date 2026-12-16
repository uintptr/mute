"""A branch's latest build started by hand, in the project's strip, on the throwaway mute
(tests/test-server, port 7710). The runs are canned: tests/fake/bin/gh answers for the made-up
repo mute-test/builds from <test dir>/gh-runs/<branch>.json (the newest /tmp/mute-test.* unless
RUNS is given). Passed, failed (with its log and an older commit), running, cancelled, none, and
main; desktop and phone. Chromium by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/builds_ui.py /tmp/shots [firefox] [RUNS]
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:7710"
OUT = sys.argv[1]
BROWSER = sys.argv[2] if len(sys.argv) > 2 else "chromium"
RUNS = sys.argv[3] if len(sys.argv) > 3 else max(glob.glob("/tmp/mute-test.*/gh-runs"), key=os.path.getmtime)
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
    return subprocess.run(["git", "-C", folder, *args], check=True, capture_output=True, text=True).stdout.strip()


def repo(name, branch):
    """A folder on `branch` whose origin is the made-up repo; its HEAD."""
    folder = os.path.join(base, name)
    os.mkdir(folder)
    git(folder, "init", "-q", "-b", branch)
    git(folder, "-c", "user.name=mute test", "-c", "user.email=test@example.invalid", "commit", "-q", "--allow-empty", "-m", "start")
    git(folder, "remote", "add", "origin", "https://github.com/mute-test/builds.git")
    return folder, git(folder, "rev-parse", "HEAD")


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def runs(branch, **run):
    """The branch's newest hand-started run, as `gh run list --json` gives it."""
    full = {"databaseId": 49807086661, "number": 3472, "attempt": 1, "workflowName": "build_sensor",
            "displayTitle": "build_sensor", "status": "completed", "conclusion": "success",
            "createdAt": iso(t0 - 3600), "startedAt": iso(t0 - 3600), "updatedAt": iso(t0 - 3600 + 1917),
            "headSha": "", "url": "https://github.com/mute-test/builds/actions/runs/49807086661", **run}
    with open(os.path.join(RUNS, f"{branch}.json"), "w") as f:
        json.dump([full], f)


t0 = time.time()
base = tempfile.mkdtemp(prefix="mute-builds.")
made = []
try:
    folders = {}
    for name, branch in (("pass", "build-pass"), ("fail", "build-fail"), ("running", "build-running"),
                         ("cancel", "build-cancel"), ("none", "build-none"), ("main", "main")):
        folders[name] = repo(name, branch)
    runs("build-pass", headSha=folders["pass"][1])
    runs("build-fail", number=3468, attempt=2, conclusion="failure", headSha="0123456789abcdef0123456789abcdef01234567",
         databaseId=49687705126, url="https://github.com/mute-test/builds/actions/runs/49687705126")
    runs("build-running", status="in_progress", conclusion="", startedAt=iso(t0 - 300), updatedAt=iso(t0 - 10),
         headSha=folders["running"][1])
    runs("build-cancel", conclusion="cancelled", headSha=folders["cancel"][1])
    runs("main", headSha=folders["main"][1])  # main is never asked about, as for the PR
    pid = {}
    for name, (folder, _) in folders.items():
        pid[name] = call("POST", "/api/projects", {"name": f"Build {name}", "repo": folder})["id"]
        made.append(pid[name])
    view = {name: call("POST", f"/api/projects/{p}/refresh") for name, p in pid.items()}

    b = view["pass"].get("build") or {}
    check("a passed build: its workflow, number, verdict and link",
          (b.get("workflow"), b.get("number"), b.get("verdict"), b.get("url")) ==
          ("build_sensor", 3472, "pass", "https://github.com/mute-test/builds/actions/runs/49807086661"), b)
    check("a passed build: built from the folder's HEAD", b.get("sha") == folders["pass"][1] and b.get("old") is False, b)
    check("a passed build: its start and end as epoch seconds",
          abs(b.get("started", 0) - (t0 - 3600)) < 2 and abs(b.get("updated", 0) - b.get("started", 0) - 1917) < 2, b)
    b = view["fail"].get("build") or {}
    check("a failed build: verdict fail, attempt 2, from another commit",
          (b.get("verdict"), b.get("conclusion"), b.get("attempt"), b.get("old")) == ("fail", "failure", 2, True), b)
    b = view["running"].get("build") or {}
    check("a running build is pending", (b.get("verdict"), b.get("status")) == ("pending", "in_progress"), b)
    b = view["cancel"].get("build") or {}
    check("a cancelled build is neither passed nor failed", b.get("verdict") == "cancelled", b)
    check("a branch never built by hand has none", view["none"].get("build") is None, view["none"].get("build"))
    check("main is not asked about", view["main"].get("build") is None, view["main"].get("build"))
    check("no PR on the made-up repo is no error", all(not v.get("gh_error") for v in view.values()),
          [v.get("gh_error") for v in view.values()])

    # A build is only shown: no note in the bell, no line in the project's log.
    runs("build-fail", number=3469, conclusion="success", headSha="0123456789abcdef0123456789abcdef01234567")
    after = call("POST", f"/api/projects/{pid['fail']}/refresh").get("build") or {}
    check("the next run replaces it", (after.get("number"), after.get("verdict")) == (3469, "pass"), after)
    notes = [n for n in call("GET", "/api/state")["notes"] if "build_sensor" in json.dumps(n)]
    log = [e for e in call("GET", f"/api/projects/{pid['fail']}/log") if "build" in e.get("text", "").lower()]
    check("no note and no log line about builds", not notes and not log, (notes, log))
    runs("build-fail", number=3468, attempt=2, conclusion="failure", headSha="0123456789abcdef0123456789abcdef01234567",
         databaseId=49687705126, url="https://github.com/mute-test/builds/actions/runs/49687705126")
    call("POST", f"/api/projects/{pid['fail']}/refresh")

    with sync_playwright() as pw:
        br = launch(pw)
        page = br.new_page(viewport={"width": 1500, "height": 950})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        def row(name):
            page.goto(f"{BASE}/#/project/{pid[name]}")
            page.locator("#view .card.watch").wait_for()
            page.wait_for_timeout(300)
            r = page.locator("#view .card.watch .wbuild")
            return r, " ".join(" ".join(r.all_text_contents()).split()) if r.count() else ""

        r, text = row("pass")
        check("passed: Latest build, the run, Passed, its end and length",
              all(x in text for x in ("Latest build", "build_sensor #3472", "Passed", "finished", "took 31m",
                                      folders["pass"][1][:7])), text)
        check("passed: no warning about the commit, no Log", r.locator(".c-wait").count() == 0 and "Log" not in text, text)
        check("passed: the run's link opens GitHub",
              r.locator("a.wpr").get_attribute("href") == "https://github.com/mute-test/builds/actions/runs/49807086661")
        check("passed: shown under the note that there is no PR",
              page.locator("#view .card.watch .wrow > .note", has_text="No pull request found for branch build-pass").count() == 1)
        page.locator("#view .card.watch").screenshot(path=f"{OUT}/build-pass.png")

        r, text = row("fail")
        check("failed: Failed, attempt 2, and the folder's other commit",
              all(x in text for x in ("build_sensor #3468 (attempt 2)", "Failed", "0123456 · the folder is at " + folders["fail"][1][:7])), text)
        check("failed: the commit warning is coloured", r.locator(".c-wait").count() == 1)
        page.screenshot(path=f"{OUT}/desk-build-fail.png")
        page.locator("#view .card.watch").screenshot(path=f"{OUT}/build-fail.png")
        r.locator("button", has_text="Log").click()
        pre = page.locator("dialog pre")
        pre.wait_for()
        page.wait_for_function("() => !document.querySelector('dialog pre').textContent.startsWith('Loading')")
        check("failed: Log shows the failed steps", "the fake build failed" in pre.inner_text(), pre.inner_text())
        page.keyboard.press("Escape")

        r, text = row("running")
        check("running: Running, when it started, for how long", all(x in text for x in ("Running", "started", "5m so far")), text)
        page.locator("#view .card.watch").screenshot(path=f"{OUT}/build-running.png")
        r, text = row("cancel")
        check("cancelled: Cancelled", "Cancelled" in text and "Failed" not in text, text)
        r, _ = row("none")
        check("none: no build row", r.count() == 0)
        r, _ = row("main")
        check("main: no build row", r.count() == 0)

        phone = br.new_page(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True)
        phone.on("pageerror", lambda e: errors.append(str(e)))
        phone.goto(f"{BASE}/#/project/{pid['fail']}")
        phone.locator("#view .card.watch .wbuild").wait_for()
        phone.wait_for_timeout(300)
        wide = phone.evaluate("() => document.documentElement.scrollWidth")
        check("phone: the row wraps inside the screen", wide <= 390, wide)
        phone.screenshot(path=f"{OUT}/phone-build-fail.png")
        check("no page errors", not errors, errors)
        br.close()
finally:
    for p in made:
        try:
            call("DELETE", f"/api/projects/{p}")
        except Exception as e:  # noqa: BLE001
            print("could not delete project", p, e)
    for f in glob.glob(os.path.join(RUNS, "*.json")):
        os.remove(f)
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not fails else f"{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
