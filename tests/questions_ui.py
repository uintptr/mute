"""Claude's several questions at once, answered from the bar under its terminal, with a real Claude
Code (Haiku) in a session of the throwaway mute (tests/test-server, port 7710). Chromium by
default, or the browser named second. Screenshots (the bar at each step, the Inbox's card and a
phone at the review) go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/questions_ui.py /tmp/shots [firefox]

Costs a few Haiku calls.
"""
import glob
import json
import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:7710"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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


def sess(sid):
    return next((s for s in call("GET", "/api/state")["sessions"] if s["id"] == sid), None)


def wait(pred, label, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = pred()
        if got:
            return got
        time.sleep(0.5)
    check(f"{label} (timed out after {timeout} s)", False)
    return None


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


prompt = ("Use the AskUserQuestion tool ONCE, with exactly three questions in that one call: "
          "1) header 'Colour', question 'Which colour do you prefer?', options Red and Blue; "
          "2) header 'Pet', question 'Cats or dogs?', options Cats and Dogs; "
          "3) header 'Fruit', question 'Which fruits do you like?', multiSelect true, options Apples, Pears and Plums. "
          "After I answer, reply with one short sentence repeating my answers, and do nothing else.")
cmd = ('command claude --model haiku --setting-sources project,local --permission-mode default '
       '--settings "$MUTE_HOOKS" ' + json.dumps(prompt))
sid = call("POST", "/api/sessions", {"name": f"questions-ui-{BROWSER}", "cwd": ROOT, "command": cmd})["id"]
try:
    wait(lambda: (s := sess(sid)) and s["bucket"] == "needs", "Claude asks", 180)
    with sync_playwright() as pw:
        b = launch(pw)
        page = b.new_page(viewport={"width": 1400, "height": 900})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}/#/t/{sid}")
        bar = page.locator("#view .abar")
        bar.wait_for()
        check("the bar shows the first question, as 1 of 3", "Which colour do you prefer?" in bar.inner_text()
              and "Question 1 of 3 · Colour" in bar.inner_text(), bar.inner_text())
        page.screenshot(path=f"{OUT}/questions-1-{BROWSER}.png")

        bar.locator("button", has_text="Blue").click()
        page.wait_for_function("document.querySelector('#view .abar')?.innerText.includes('Cats or dogs?')", timeout=15000)
        check("after Blue, the bar moves on to the second", "Question 2 of 3 · Pet" in bar.inner_text(), bar.inner_text())
        bar.locator("button", has_text="Cats").click()
        page.wait_for_function("document.querySelector('#view .abar')?.innerText.includes('Which fruits')", timeout=15000)
        boxes = bar.locator(".qpicks input[type=checkbox]")
        check("the multiple-choice one has a box per option, and Next", boxes.count() == 3 and bar.locator(".qpicks button", has_text="Next").count() == 1,
              boxes.count())
        bar.locator(".qpicks label", has_text="Apples").click()
        bar.locator(".qpicks label", has_text="Plums").click()
        page.wait_for_timeout(2500)  # a re-render or two in between keeps the ticks
        check("the ticks stay through re-renders", [boxes.nth(i).is_checked() for i in range(3)] == [True, False, True])
        page.screenshot(path=f"{OUT}/questions-3-{BROWSER}.png")
        bar.locator(".qpicks button", has_text="Next").click()
        page.wait_for_function("document.querySelector('#view .abar')?.innerText.includes('Send these answers?')", timeout=15000)
        check("then the review, with the answers", "Colour: Blue" in bar.inner_text() and "Fruit: Apples, Plums" in bar.inner_text(), bar.inner_text())
        page.screenshot(path=f"{OUT}/questions-review-{BROWSER}.png")

        inbox = b.new_page(viewport={"width": 1400, "height": 900})
        inbox.goto(f"{BASE}/#/inbox/{sid}")
        inbox.wait_for_selector("#view .qreview")
        check("the Inbox shows the review too, with Submit answers", inbox.locator("#view button", has_text="Submit answers").count() == 1)
        inbox.screenshot(path=f"{OUT}/questions-review-inbox-{BROWSER}.png")
        phone = b.new_page(viewport={"width": 390, "height": 844}, is_mobile=BROWSER != "firefox", has_touch=True)
        phone.goto(f"{BASE}/#/inbox/{sid}")
        phone.wait_for_selector("#view .qreview")
        phone.screenshot(path=f"{OUT}/questions-review-phone-{BROWSER}.png")
        inbox.close()
        phone.close()

        bar.locator("button", has_text="Submit answers").click()
        wait(lambda: (s := sess(sid)) and s["bucket"] != "needs", "answered", 60)
        log = [e.get("text") for e in call("GET", f"/api/sessions/{sid}/log")]
        check("Submit sends them: Claude's summary in the log", wait(lambda: "Answered: Blue; Cats; Apples, Plums" in
              [e.get("text") for e in call("GET", f"/api/sessions/{sid}/log")], "the summary", 15), log[-4:])
        page.wait_for_timeout(600)
        check("and the bar is gone", page.locator("#view .abar").count() == 0)
        check("no page errors", not errors, errors[:3])
        b.close()
finally:
    if sess(sid):
        call("DELETE", f"/api/sessions/{sid}")

print("ALL OK" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
