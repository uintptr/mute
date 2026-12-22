"""The Inbox and a project's page show each kind of item that waits on you: a permission, a
question, a plan, a finished turn; on a wide screen and a phone, without a script error. A message
in your own words goes from the Inbox's form to the server. (On 2026-12-21 a second tellForm
replaced the Inbox's, and all of these came up blank.) On the throwaway mute (tests/test-server,
port 7710). Chromium by default, or the browser named second. Screenshots go to OUT.

    uv run --no-project --with playwright==1.63.0 python -I tests/inbox_ui.py /tmp/shots [firefox]
"""
import glob
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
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


def hook(sid, **ev):
    subprocess.run([str(ROOT / "bin/mute-hook")], check=True, timeout=5,
                   input=json.dumps({"session_id": sid, "transcript_path": "/nonexistent", "cwd": "/tmp", **ev}).encode(),
                   env={**os.environ, "MUTE_SESSION": sid, "MUTE_URL": BASE})


def launch(pw):
    if BROWSER == "firefox":
        return pw.firefox.launch()
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


ASKS = {
    "permission": ("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "make agentd"}}, "make agentd"),
    "question": ("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": {"questions": [
        {"question": "Which one first?", "header": "Pick", "multiSelect": False,
         "options": [{"label": "Left", "description": ""}, {"label": "Right", "description": ""}]}]}}, "Which one first?"),
    "plan": ("PermissionRequest", {"tool_name": "ExitPlanMode", "tool_input": {"plan": "1. Look\n2. Leap"}}, "Leap"),
    "finished": ("Stop", {"last_assistant_message": "All four pages are drafted."}, "All four pages"),
}
made, projects = {}, {}
try:
    for kind, (event, extra, _) in ASKS.items():
        projects[kind] = call("POST", "/api/projects", {"name": f"P {kind}"})["id"]
        sid = made[kind] = call("POST", "/api/sessions", {"name": f"s {kind}", "project": projects[kind], "cwd": "/tmp", "command": "sleep 1000"})["id"]
        hook(sid, hook_event_name="SessionStart", source="startup")
        hook(sid, hook_event_name="UserPromptSubmit", prompt="go")
        hook(sid, hook_event_name=event, **extra)
    with sync_playwright() as pw:
        b = launch(pw)
        for screen, size in (("wide", {"width": 1440, "height": 900}), ("phone", {"width": 390, "height": 844})):
            pg = b.new_context(viewport=size).new_page()
            errors = []
            pg.on("pageerror", lambda e: errors.append(str(e)))
            for kind, (_, _, text) in ASKS.items():
                for where, hash_ in (("Inbox", f"#/inbox/{made[kind]}"), ("project", f"#/project/{projects[kind]}")):
                    errors.clear()
                    pg.goto("about:blank")
                    pg.goto(f"{BASE}/{hash_}")
                    try:
                        pg.wait_for_function("t => document.querySelector('#view').innerText.includes(t)", arg=text, timeout=4000)
                        shown = True
                    except Exception:
                        shown = False
                    check(f"{screen}: a {kind} shows on its {where} page", shown and not errors, errors[:1] or pg.inner_text("#view")[:80])
                    pg.screenshot(path=f"{OUT}/inbox-{screen}-{kind}-{where.lower()}.png")
                if kind != "finished":
                    pg.goto(f"{BASE}/#/inbox/{made[kind]}")
                    form = pg.locator("#view form.tell")
                    check(f"{screen}: a {kind} takes your own words", form.count() == 1, form.count())
            # What the form sends reaches the server, which refuses it here: no dialog is on screen.
            pg.goto(f"{BASE}/#/inbox/{made['permission']}")
            pg.fill("#view form.tell input", "use make clean")
            with pg.expect_response(lambda r: "/answer" in r.url) as got:
                pg.press("#view form.tell input", "Enter")
            sent = json.loads(got.value.request.post_data)
            check(f"{screen}: Send posts the words", sent.get("text") == "use make clean", sent)
        b.close()
finally:
    for sid in made.values():
        call("DELETE", f"/api/sessions/{sid}")
    for pid in projects.values():
        call("DELETE", f"/api/projects/{pid}")
print(f"{len(fails)} failed: {fails}" if fails else "all good")
sys.exit(1 if fails else 0)
