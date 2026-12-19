"""The README's screenshots and its animated GIF, taken on made-up projects.

    uv run --no-project --with playwright==1.63.0 --with pillow python -I tests/readme_shots.py [OUT]

It starts a mute of its own on port 7718, never the real one or the test server, with a made-up
home folder in a fresh /tmp/mute-readme.XXXXXX: git repos there (`~/ledger`, a worktree of it,
`~/ledger-docs`, `~/ledger-ios`), a neutral shell prompt, and a `gh` that answers only for the
made-up repos `acme/ledger` and `acme/ledger-docs` (canned pull requests and runs; nothing
reaches GitHub). No ntfy (pushes go to `true`), no plugins, no other computers. Nothing of the real home folder shows.

The agents are `demo-agent`, written into that home folder: it prints a made-up Claude
conversation, reports through mute's real hooks (`bin/mute-hook`), and waits for the answer
typed in when "Allow" is pressed on the page. The GIF is that: a permission answered from the
Inbox, the agent carrying on in its project's page, and finishing.

Writes OUT/*.png and OUT/demo.gif (OUT is docs/ by default). Closes its sessions and stops its
mute at the end; the temporary folder is left for a look and deleted on the next run.
"""
import glob
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "docs"
PORT = 7718
U = f"http://127.0.0.1:{PORT}"
OUT.mkdir(parents=True, exist_ok=True)
for old in glob.glob("/tmp/mute-readme.*"):
    shutil.rmtree(old, ignore_errors=True)
TMP = Path(tempfile.mkdtemp(prefix="mute-readme."))
HOME = TMP / "home"
BIN = HOME / ".local/bin"
GH = TMP / "gh"
SCENE_DIR = HOME / ".demo"  # what each demo-agent prints, and its transcript
NOW = time.time()

# --- the made-up computer ----------------------------------------------------------------

FAKE_GH = f'''#!/usr/bin/env python3
"""gh for the README's made-up repos: canned pull requests and runs, and nothing else."""
import os, sys
args = sys.argv[1:]
repo = args[args.index("-R") + 1] if "-R" in args else ""
def canned(kind, branch):
    path = os.path.join({str(GH)!r}, kind, repo.replace("/", "_") + "_" + branch + ".json")
    return open(path).read() if os.path.isfile(path) else None
if args[:2] == ["pr", "view"]:
    out = canned("prs", args[2])
    sys.exit(print(out) or 0 if out else print(f'no pull requests found for branch "{{args[2]}}"', file=sys.stderr) or 1)
if args[:2] == ["run", "list"]:
    print(canned("runs", args[args.index("--branch") + 1]) or "[]")
    sys.exit(0)
sys.exit(print("readme gh: nothing canned for " + " ".join(args), file=sys.stderr) or 1)
'''

# A made-up agent: it prints its scene, reports through mute's hooks as Claude would, and waits
# for a key when its scene asks something. What it said goes into its transcript, which mute
# reads for "what it said before asking".
DEMO_AGENT = r'''#!/usr/bin/env python3
import json, os, subprocess, sys, termios, time, tty
scene = json.load(open(os.path.expanduser(f"~/.demo/{sys.argv[1]}.json")))
def out(text):
    sys.stdout.write(text)
    sys.stdout.flush()
def hook(ev):
    ev = {"session_id": scene["cid"], "transcript_path": scene["transcript"], "cwd": os.getcwd(), **ev}
    subprocess.run([os.path.join(os.environ["MUTE_BIN"], "mute-hook")], input=json.dumps(ev).encode())
def said(text):
    with open(scene["transcript"], "a") as f:
        f.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": text}]}}) + "\n")
out("\x1b[H\x1b[2J\x1b[3J" + scene["screen"])
if scene.get("ask"):
    fd = sys.stdin.fileno()
    tty.setcbreak(fd)
    out(scene["ask"])
    while os.read(fd, 1) not in (b"1", b"2"):
        pass
    out("\x1b[%dF\x1b[J" % scene["ask"].count("\n"))
    for step in scene.get("after", []):
        time.sleep(step.get("wait", 0))
        out(step.get("text", ""))
        if step.get("said"):
            said(step["said"])
        if step.get("hook"):
            hook(step["hook"])
while True:
    time.sleep(3600)
'''

D, B, G, Y, C, R0 = "\x1b[2m", "\x1b[1m", "\x1b[32m", "\x1b[33m", "\x1b[36m", "\x1b[0m"


def tool(name, arg, result):
    return f"{G}●{R0} {B}{name}{R0}({arg})\n  {D}⎿  {result}{R0}\n\n"


def text(t):
    lines = t.split("\n")
    return "● " + "\n  ".join(lines) + "\n\n"


def prompt(t):
    return f"\x1b[48;5;236m > {t} \x1b[0m\n\n"


RULE = "─" * 78 + "\n"
WEBHOOKS_ASK = (RULE + f" {B}Bash command{R0}\n   pytest tests/webhooks -x\n   {D}Run the webhook tests{R0}\n\n"
                " Do you want to proceed?\n"
                f" {C}❯ 1. Yes{R0}\n   2. Yes, and don't ask again for pytest commands in ~/ledger\n"
                "   3. No, and tell Claude what to do differently (esc)\n")
BEFORE_ASKING = ("The retry queue is in place: a failed delivery is tried again after 1, 4 and 16 minutes, "
                 "then moved to `webhook_dead_letters`. I'd like to run the webhook tests before pushing; "
                 "they use the local Postgres and take about a minute.")

SCENES = {
    "webhooks": {
        "prompt": "Retry failed webhook deliveries with backoff, then open the PR",
        "screen": prompt("Retry failed webhook deliveries with backoff, then open the PR")
        + text("The delivery loop drops a webhook after the first failed POST. I'll queue\n"
               "failures with backoff (1, 4 and 16 minutes) and move them to a dead-letter\n"
               "table after the third try.")
        + tool("Update", "ledger/webhooks/deliver.py", "Updated with 41 additions and 6 removals")
        + tool("Write", "migrations/0042_webhook_dead_letters.sql", "Wrote 18 lines")
        + text("The retry queue is in place. I'd like to run the webhook tests before\n"
               "pushing; they use the local Postgres and take about a minute."),
        "said": BEFORE_ASKING,
        "ask": WEBHOOKS_ASK,
        "after": [
            {"wait": 0.3, "text": f"{G}●{R0} {B}Bash{R0}(pytest tests/webhooks -x)\n  {D}⎿  Running…{R0}\n",
             "hook": {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                      "tool_input": {"command": "pytest tests/webhooks -x", "description": "Run the webhook tests"}}},
            {"wait": 3.0, "text": f"\x1b[1F\x1b[J  {D}⎿  {R0}{G}23 passed{R0}{D} in 41.8s{R0}\n\n",
             "hook": {"hook_event_name": "PostToolUse", "tool_name": "Bash",
                      "tool_input": {"command": "pytest tests/webhooks -x"}, "tool_response": {"stdout": "23 passed"}}},
            {"wait": 1.0, "text": tool("Bash", "git push -u origin retry-webhooks", "branch 'retry-webhooks' set up to track 'origin/retry-webhooks'"),
             "hook": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "git push -u origin retry-webhooks"}}},
            {"wait": 1.5, "text": tool("Bash", "gh pr ready 482", "✓ Pull request acme/ledger#482 is marked as \"ready for review\""),
             "hook": {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "gh pr ready 482"}}},
            {"wait": 1.5, "text": text("All 23 webhook tests pass. Pushed, and #482 is ready for review."),
             "said": "All 23 webhook tests pass. Pushed, and #482 is ready for review.",
             "hook": {"hook_event_name": "Stop", "last_assistant_message":
                      "All 23 webhook tests pass. Pushed, and **#482** is ready for review.\n\n"
                      "- failed deliveries retry after 1, 4 and 16 minutes\n- then they go to `webhook_dead_letters`"}},
        ],
    },
    "rounding": {
        "prompt": "Invoice totals are off by a cent sometimes: fix the rounding",
        "screen": prompt("Invoice totals are off by a cent sometimes: fix the rounding")
        + tool("Grep", "\"round(\" in ledger/", "Found 9 matches in 4 files")
        + text("Line items are rounded one by one, half up, before they are summed. I'll\n"
               "sum exact Decimals and round the total once, half to even.")
        + tool("Update", "ledger/invoices/totals.py", "Updated with 12 additions and 19 removals")
        + tool("Bash", "pytest tests/invoices", "64 passed in 7.2s")
        + tool("Bash", "git push", "fix-rounding -> fix-rounding")
        + text("Pushed. CI is running on #479; I'll look again when it's done."),
    },
    "notes": {
        "prompt": "Draft the 3.1 release notes from the merged PRs",
        "screen": prompt("Draft the 3.1 release notes from the merged PRs")
        + tool("Bash", "gh pr list --state merged --search milestone:3.1", "27 pull requests")
        + tool("Write", "CHANGELOG.md", "Wrote 46 lines")
        + text("Drafted the 3.1 notes in CHANGELOG.md: 4 features, 11 fixes, and the\n"
               "webhook retries as the headline. Two PRs had no description; I left them\n"
               "out and listed them at the end for you to check."),
    },
    "docs": {
        "prompt": "Document webhook retries and the dead-letter table",
        "screen": prompt("Document webhook retries and the dead-letter table")
        + tool("Read", "docs/webhooks.md", "Read 96 lines")
        + tool("Update", "docs/webhooks.md", "Updated with 38 additions")
        + f"{Y}●{R0} {B}Update{R0}(docs/reference/tables.md)\n  {D}⎿  Updating…{R0}\n",
    },
    "triage": {
        "prompt": "Group this week's crash reports and tell me where to start",
        "screen": prompt("Group this week's crash reports and tell me where to start")
        + tool("Bash", "./scripts/crashes --since 7d --json", "214 reports")
        + text("214 reports fall into three groups. Which should I look at first?"),
        "said": "214 reports fall into three groups. The first two started with 3.0.4; "
                "the third is old but got worse when iOS 18.2 came out.",
    },
    "standup": {
        "prompt": "Summarize yesterday's merged PRs for standup",
        "screen": prompt("Summarize yesterday's merged PRs for standup")
        + text("Six PRs merged yesterday: webhook signing, two docs fixes, the\n"
               "export timeout, and two dependency bumps."),
    },
}


def run(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def git_repo(folder, branch, origin, files):
    folder.mkdir(parents=True)
    env = ["-c", "user.name=Sam Rivera", "-c", "user.email=sam@example.invalid"]
    run("git", "-C", folder, "init", "-q", "-b", "main")
    for msg, content in files:
        for name, body in content.items():
            (folder / name).parent.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(body)
        run("git", "-C", folder, "add", "-A")
        run("git", "-C", folder, *env, "commit", "-q", "-m", msg)
    if branch != "main":
        run("git", "-C", folder, "checkout", "-q", "-b", branch)
        run("git", "-C", folder, *env, "commit", "-q", "--allow-empty", "-m", f"Start {branch}")
    if origin:
        run("git", "-C", folder, "remote", "add", "origin", f"https://github.com/{origin}.git")
    return run("git", "-C", folder, "rev-parse", "HEAD")


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def canned_pr(repo, branch, number, title, checks, review="", draft=False):
    run_state = {"pass": ("COMPLETED", "SUCCESS"), "fail": ("COMPLETED", "FAILURE"), "pending": ("IN_PROGRESS", "")}
    pr = {"number": number, "title": title, "url": f"https://github.com/{repo}/pull/{number}", "state": "OPEN",
          "isDraft": draft, "reviewDecision": review, "headRefName": branch, "mergedAt": None,
          "statusCheckRollup": [{"__typename": "CheckRun", "name": n, "status": run_state[v][0],
                                 "conclusion": run_state[v][1], "workflowName": "ci",
                                 "detailsUrl": f"https://github.com/{repo}/actions/runs/{9000 + i}"}
                                for i, (n, v) in enumerate(checks)]}
    (GH / "prs" / f"{repo.replace('/', '_')}_{branch}.json").write_text(json.dumps(pr))


def canned_run(repo, branch, sha, **extra):
    r = {"databaseId": 8812, "number": 212, "attempt": 1, "workflowName": "e2e", "displayTitle": "e2e",
         "status": "completed", "conclusion": "success", "createdAt": iso(NOW - 3900), "startedAt": iso(NOW - 3900),
         "updatedAt": iso(NOW - 3900 + 14 * 60 + 8), "headSha": sha,
         "url": f"https://github.com/{repo}/actions/runs/8812", **extra}
    (GH / "runs" / f"{repo.replace('/', '_')}_{branch}.json").write_text(json.dumps([r]))


def make_world():
    BIN.mkdir(parents=True)
    (GH / "prs").mkdir(parents=True)
    (GH / "runs").mkdir(parents=True)
    SCENE_DIR.mkdir(parents=True)
    (TMP / "fakebin").mkdir()
    (TMP / "fakebin/gh").write_text(FAKE_GH)
    (BIN / "demo-agent").write_text(DEMO_AGENT)
    for f in (TMP / "fakebin/gh", BIN / "demo-agent"):
        f.chmod(0o755)
    (HOME / ".bash_profile").write_text(
        "PS1='\\[\\e[32m\\]sam@devbox\\[\\e[0m\\]:\\[\\e[34m\\]\\w\\[\\e[0m\\]\\$ '\nHISTFILE=/dev/null\n"
        'PATH="$HOME/.local/bin:$PATH"\n')  # Debian's /etc/profile resets PATH
    ledger_files = [("Initial commit", {"README.md": "# ledger\n", "ledger/__init__.py": "",
                                        "ledger/webhooks/deliver.py": "def deliver(hook):\n    ...\n"}),
                    ("Sign webhook payloads", {"ledger/webhooks/sign.py": "def sign(body):\n    ...\n"})]
    head = git_repo(HOME / "ledger", "retry-webhooks", "acme/ledger", ledger_files)
    wt = HOME / "ledger-worktrees/fix-rounding"
    wt.parent.mkdir()
    run("git", "-C", HOME / "ledger", "worktree", "add", "-q", "-b", "fix-rounding", wt, "main")
    git_repo(HOME / "ledger-docs", "webhook-retries", "acme/ledger-docs", [("Initial commit", {"docs/webhooks.md": "# Webhooks\n"})])
    git_repo(HOME / "ledger-ios", "main", "", [("Initial commit", {"README.md": "# ledger for iOS\n"})])
    canned_pr("acme/ledger", "retry-webhooks", 482, "Retry failed webhook deliveries with backoff",
              [("lint", "pass"), ("unit", "pass"), ("migrations", "pass"), ("integration", "pending"), ("e2e", "pending")], draft=True)
    canned_run("acme/ledger", "retry-webhooks", head)
    canned_pr("acme/ledger", "fix-rounding", 479, "Round invoice totals once, half to even",
              [("lint", "pass"), ("unit", "pass"), ("migrations", "pass"), ("integration", "pass"), ("e2e", "pending")])
    canned_pr("acme/ledger-docs", "webhook-retries", 85, "Webhook retries and dead letters", [("build", "pass"), ("links", "pass")],
              review="CHANGES_REQUESTED")
    # push_cmd `true`: the bell's "Push to my phone" switch shows on, and nothing is sent anywhere.
    (TMP / "config.toml").write_text(f'[projects]\ndefault_folder = "{HOME}"\n[ntfy]\npush_cmd = "true"\n')


# --- talking to it -------------------------------------------------------------------------

def call(method, path, body=None):
    req = urllib.request.Request(U + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        sys.exit(f"{method} {path}: {e.code} {e.read().decode()}")


def start_server():
    env = {**os.environ, "HOME": str(HOME), "PATH": f"{TMP / 'fakebin'}:{BIN}:{os.environ['PATH']}",
           # uv must not take the made-up home for its own
           "UV_CACHE_DIR": os.environ.get("UV_CACHE_DIR") or os.path.expanduser("~/.cache/uv"),
           "UV_PYTHON_INSTALL_DIR": os.environ.get("UV_PYTHON_INSTALL_DIR") or os.path.expanduser("~/.local/share/uv/python")}
    for k in ("MUTE_SESSION", "MUTE_URL", "MUTE_TOKEN", "MUTE_HOOKS", "CLAUDE_CONFIG_DIR"):
        env.pop(k, None)
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(TMP / "state"),
                             "--config", str(TMP / "config.toml"), "--log", str(TMP / "mute.log"), "--gh-poll", "5"],
                            env=env, stdout=open(TMP / "server.out", "w"), stderr=subprocess.STDOUT)
    for _ in range(120):
        try:
            urllib.request.urlopen(U + "/api/state", timeout=2)
            return proc
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    sys.exit(f"mute did not start; see {TMP / 'server.out'}")


CIDS, CWDS = {}, {}


def hook(sid, name, ev):
    ev = {"session_id": CIDS[name], "transcript_path": str(SCENE_DIR / f"{name}.jsonl"), "cwd": CWDS[name], **ev}
    subprocess.run([str(ROOT / "bin/mute-hook")], input=json.dumps(ev).encode(), check=True,
                   env={**os.environ, "MUTE_SESSION": sid, "MUTE_URL": U})
    time.sleep(0.05)


def session(name, project, cwd):
    """A session running demo-agent with its scene; its Claude has started and been asked."""
    scene = SCENES[name]
    CIDS[name], CWDS[name] = str(uuid.uuid4()), str(cwd)
    transcript = SCENE_DIR / f"{name}.jsonl"
    lines = [{"type": "user", "message": {"role": "user", "content": scene["prompt"]}}]
    if scene.get("said"):
        lines.append({"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": scene["said"]}]}})
    transcript.write_text("".join(json.dumps(x) + "\n" for x in lines))
    (SCENE_DIR / f"{name}.json").write_text(json.dumps({**scene, "cid": CIDS[name], "transcript": str(transcript)}))
    sid = call("POST", "/api/sessions", {"name": name, "project": project, "cwd": str(cwd),
                                         "command": f"demo-agent {name}"})["id"]
    time.sleep(0.3)
    hook(sid, name, {"hook_event_name": "SessionStart", "source": "startup"})
    hook(sid, name, {"hook_event_name": "UserPromptSubmit", "prompt": scene["prompt"]})
    return sid


def populate():
    p = {}
    p["ledger"] = call("POST", "/api/projects", {"name": "Ledger 3.1", "repo": str(HOME / "ledger")})["id"]
    p["rounding"] = call("POST", "/api/projects", {"name": "Rounding fix", "repo": str(HOME / "ledger-worktrees/fix-rounding"),
                                                   "parent": p["ledger"]})["id"]
    p["notes"] = call("POST", "/api/projects", {"name": "Release notes", "parent": p["ledger"], "color": "#AB47BC"})["id"]
    p["docs"] = call("POST", "/api/projects", {"name": "Docs site", "repo": str(HOME / "ledger-docs"), "color": "#26A69A"})["id"]
    p["crash"] = call("POST", "/api/projects", {"name": "Crash triage", "repo": str(HOME / "ledger-ios"), "color": "#EF5350"})["id"]
    s = {}
    s["webhooks"] = session("webhooks", p["ledger"], HOME / "ledger")
    s["rounding"] = session("rounding", p["rounding"], HOME / "ledger-worktrees/fix-rounding")
    s["notes"] = session("notes", p["notes"], HOME / "ledger")
    s["docs"] = session("docs", p["docs"], HOME / "ledger-docs")
    s["triage"] = session("triage", p["crash"], HOME / "ledger-ios")
    s["standup"] = session("standup", "", HOME)
    s["scratch"] = call("POST", "/api/sessions", {"name": "scratch", "cwd": str(HOME / "ledger"), "command": ""})["id"]
    time.sleep(1)

    hook(s["notes"], "notes", {"hook_event_name": "Stop", "last_assistant_message":
                               "Drafted the 3.1 notes in `CHANGELOG.md`: 4 features, 11 fixes, and the webhook retries "
                               "as the headline.\n\nTwo PRs had no description; I left them out and listed them at the end for you to check."})
    hook(s["standup"], "standup", {"hook_event_name": "Stop", "last_assistant_message": "Six PRs merged yesterday."})
    call("PATCH", f"/api/sessions/{s['standup']}", {"seen": True, "pin": {"bucket": "parked", "reason": ""}})
    call("PATCH", f"/api/sessions/{s['rounding']}", {"pin": {"bucket": "waiting", "reason": "CI on #479"}, "by": "agent"})
    hook(s["rounding"], "rounding", {"hook_event_name": "Stop", "last_assistant_message": "Pushed. CI is running on #479.",
                                     "session_crons": [{"id": "x"}]})
    hook(s["docs"], "docs", {"hook_event_name": "PreToolUse", "tool_name": "TodoWrite", "tool_input": {"todos": [
        {"content": "Read the webhook docs", "status": "completed", "activeForm": "Reading"},
        {"content": "Explain retries and backoff", "status": "completed", "activeForm": "Explaining"},
        {"content": "Document webhook_dead_letters", "status": "in_progress", "activeForm": "Documenting"},
        {"content": "Answer the review on #85", "status": "pending", "activeForm": "Answering"}]}})
    hook(s["docs"], "docs", {"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": str(HOME / "ledger-docs/docs/reference/tables.md")}})
    hook(s["triage"], "triage", {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [{
        "question": "Which group of crashes should I look at first?", "header": "Crashes", "multiSelect": False, "options": [
            {"label": "Sync on launch", "description": "96 reports since 3.0.4, all on a cold start; recommended, it loses the user's edits"},
            {"label": "Receipt scanner", "description": "71 reports, iPhone 12 and older, out of memory"},
            {"label": "Widget timeline", "description": "47 reports, old but up since iOS 18.2"}]}]}})
    hook(s["webhooks"], "webhooks", {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                     "tool_input": {"command": "pytest tests/webhooks -x", "description": "Run the webhook tests"}})
    hook(s["webhooks"], "webhooks", {"hook_event_name": "PermissionRequest", "tool_name": "Bash",
                                     "tool_input": {"command": "pytest tests/webhooks -x", "description": "Run the webhook tests"}})
    subprocess.run([str(ROOT / "bin/mute-notify"), "Preview of the webhook docs is up", "-t", "Docs site",
                    "-u", "https://example.org/preview"], check=True, stdout=subprocess.DEVNULL,
                   env={**os.environ, "MUTE_SESSION": s["docs"], "MUTE_URL": U})
    for pid in p.values():
        call("POST", f"/api/projects/{pid}/refresh")
    # The rounding fix's last check passes a moment later: one note in the bell, as GitHub changes.
    canned_pr("acme/ledger", "fix-rounding", 479, "Round invoice totals once, half to even",
              [("lint", "pass"), ("unit", "pass"), ("migrations", "pass"), ("integration", "pass"), ("e2e", "pass")],
              review="APPROVED")
    call("POST", f"/api/projects/{p['rounding']}/refresh")
    return p, s


# --- pictures ------------------------------------------------------------------------------

def chromium(pw):
    exe = sorted(glob.glob(os.path.expanduser("~/.cache/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-linux*/chrome-headless-shell"))
                 + glob.glob(os.path.expanduser("~/Library/Caches/ms-playwright/chromium_headless_shell-*/chrome-headless-shell-mac*/chrome-headless-shell")))
    return pw.chromium.launch(executable_path=exe[-1]) if exe else pw.chromium.launch()


CURSOR = """(([x, y]) => {
  let c = document.getElementById('readme-cursor');
  if (!c) {
    c = document.createElement('div'); c.id = 'readme-cursor';
    c.style.cssText = 'position:fixed;z-index:99999;pointer-events:none;width:22px;height:22px;transition:none';
    c.innerHTML = '<svg viewBox="0 0 22 22" width="22" height="22"><path d="M3 2 L3 18 L7.5 14 L10.5 20.5 L13 19.4 L10 13 L16 13 Z" fill="#fff" stroke="#000" stroke-width="1.3" stroke-linejoin="round"/></svg>';
    document.body.appendChild(c);
  }
  c.style.left = (x - 3) + 'px'; c.style.top = (y - 2) + 'px'; c.style.display = x < 0 ? 'none' : 'block';
})"""


class Gif:
    """Frames for the GIF: a screenshot, how long it stays, and the cursor where it is."""

    def __init__(self, page):
        self.page, self.frames = page, []

    def point(self, locator):
        box = locator.bounding_box()
        x, y = box["x"] + min(box["width"] / 2, 40), box["y"] + box["height"] / 2
        self.page.evaluate(CURSOR, [x, y])

    def hide(self):
        self.page.evaluate(CURSOR, [-100, -100])

    def frame(self, ms):
        self.frames.append((Image.open(io.BytesIO(self.page.screenshot())).convert("RGB"), ms))

    def save(self, path):
        imgs = [im.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE) for im, _ in self.frames]
        imgs[0].save(path, save_all=True, append_images=imgs[1:], duration=[ms for _, ms in self.frames], loop=0, optimize=True)


def wait_for(sid, pred, what, timeout=30):
    for _ in range(timeout * 4):
        s = next((x for x in call("GET", "/api/state")["sessions"] if x["id"] == sid), None)
        if s and pred(s):
            return s
        time.sleep(0.25)
    sys.exit(f"timed out waiting for {what}")


def shots(p, s):
    errors = []
    with sync_playwright() as pw:
        br = chromium(pw)
        ctx = br.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))

        def shoot(name, hash_, wait=1200, action=None, until=None):
            page.goto(f"{U}/{hash_}")
            page.wait_for_timeout(wait)
            if action:
                action()
                page.wait_for_timeout(500)
            clip = None
            if until:  # down to the bottom of that element: what is below shows the temporary paths
                box = page.locator(until).first.bounding_box()
                clip = {"x": 0, "y": 0, "width": page.viewport_size["width"], "height": box["y"] + box["height"] + 12}
            page.screenshot(path=str(OUT / f"{name}.png"), clip=clip)
            print("wrote", OUT / f"{name}.png")

        shoot("projects", "#/projects")
        shoot("session", f"#/project/{p['ledger']}/{s['webhooks']}", 2000)
        shoot("inbox", f"#/inbox/{s['triage']}")
        shoot("project", f"#/project/{p['rounding']}", 1500, until="#view .card:has(.cardhead b:text-is('Sessions'))")
        shoot("bell", "#/projects", 1200, lambda: page.click("#bell"))
        ctx.close()

        ctx = br.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"phone pageerror: {e}"))
        shoot("phone-inbox", "#/inbox")
        shoot("phone-question", f"#/inbox/{s['triage']}")
        shoot("phone-projects", "#/projects")
        ctx.close()

        # The GIF: the permission asked by `webhooks` answered from the Inbox, then the agent
        # carrying on in its project's page, and finishing.
        ctx = br.new_context(viewport={"width": 1280, "height": 800}, device_scale_factor=1)
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(f"gif pageerror: {e}"))
        gif = Gif(page)
        page.goto(f"{U}/#/projects")
        page.wait_for_timeout(1500)
        gif.frame(2200)
        need = page.locator("#status").get_by_text("need you").first
        gif.point(need)
        gif.frame(900)
        need.click()
        page.wait_for_timeout(700)
        item = page.locator("#view").get_by_text("Run a command?").first
        gif.point(item)
        gif.frame(900)
        item.click()
        page.wait_for_timeout(700)
        gif.frame(2600)
        allow = page.locator("#view button[data-act=answer][data-action=allow]").first
        gif.point(allow)
        gif.frame(1000)
        allow.click()
        wait_for(s["webhooks"], lambda x: x["state"] == "working", "webhooks to be working")
        page.wait_for_timeout(600)
        gif.frame(1600)
        row = page.locator("#side .trow.sess", has_text="webhooks").first
        gif.point(row)
        gif.frame(900)
        row.click()
        page.wait_for_timeout(900)
        gif.hide()
        gif.frame(1400)
        wait_for(s["webhooks"], lambda x: "git push" in json.dumps(x) or x["state"] == "done", "the push", 20)
        page.wait_for_timeout(300)
        gif.frame(1300)
        wait_for(s["webhooks"], lambda x: x["state"] == "done", "webhooks to finish", 20)
        canned_pr("acme/ledger", "retry-webhooks", 482, "Retry failed webhook deliveries with backoff",
                  [("lint", "pass"), ("unit", "pass"), ("migrations", "pass"), ("integration", "pending"), ("e2e", "pending")])
        call("POST", f"/api/projects/{p['ledger']}/refresh")
        page.wait_for_timeout(900)
        gif.frame(3500)
        gif.save(OUT / "demo.gif")
        print("wrote", OUT / "demo.gif", f"({len(gif.frames)} frames)")
        br.close()
    return errors


def main():
    make_world()
    proc = start_server()
    print(f"mute on {U}, state in {TMP}")
    try:
        p, s = populate()
        time.sleep(2)
        errors = shots(p, s)
        print("\n".join(errors) or "no page errors")
    finally:
        for sess in call("GET", "/api/state")["sessions"]:
            call("DELETE", f"/api/sessions/{sess['id']}")
        proc.terminate()
        proc.wait(10)


if __name__ == "__main__":
    main()
