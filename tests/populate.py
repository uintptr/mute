"""Fill the test server with made-up sessions and projects (for screenshots and poking
around). Prints the ids as JSON:  python3 tests/populate.py > /tmp/mute-ids.json

The sessions run `sleep`; their state comes from scripted hook events. The cli/cli
project follows a real public PR read-only, so it needs `gh` and the network.
"""
import json, os, subprocess, time
from common import ROOT, TESTS, U, call
from common import hook as send_hook
def hook(sid, ev, cid):
    send_hook(sid, ev, claude_id=cid, transcript=str(TESTS / "fake/transcript.jsonl"))
def session(name, project="", cmd="sleep 100000"):
    return call("POST", "/api/sessions", {"name": name, "project": project, "cwd": str(ROOT), "command": cmd})["id"]
rel = call("POST", "/api/projects", {"name": "Release 2.4", "goal": "Ship the 2.4 agent with policy enforcement verified on all platforms", "repo": str(ROOT)})["id"]
cli = call("POST", "/api/projects", {"name": "Search keyword quoting", "goal": "Follow an upstream PR end to end (public repo, read-only test)", "github": "cli/cli", "pr": 15349})["id"]
crash = call("POST", "/api/projects", {"name": "Crash triage", "goal": "Triage last night's crash reports and file the ones that are ours"})["id"]
# Sub-projects: Release 2.4 > Windows enforcement > ARM64, and Release 2.4 > Docs.
win = call("POST", "/api/projects", {"name": "Windows enforcement", "goal": "Policy enforcement verified on Windows 10 and 11", "parent": rel})["id"]
arm = call("POST", "/api/projects", {"name": "ARM64", "goal": "Same on Windows ARM64", "parent": win})["id"]
docs = call("POST", "/api/projects", {"name": "Docs", "goal": "Document the policy modes", "parent": rel})["id"]
a = session("release", rel); b = session("triage", crash); c = session("disk-stats", win); d = session("deps", cli)
e = session("docs", docs); f = session("thread reply"); g = session("scratch", cmd="")
time.sleep(0.5)
for sid in (a, b, c, d, e, f):
    hook(sid, {"hook_event_name": "SessionStart", "source": "startup"}, sid)
hook(e, {"hook_event_name": "UserPromptSubmit", "prompt": "Document the new policy modes for 2.4"}, e)
hook(e, {"hook_event_name": "Stop", "last_assistant_message": "Drafted all four pages of the policy-mode docs.\n\n- `docs/policy/modes.md` explains **enforcing** vs **audit**\n- added examples for each platform\n\nThe link check passes. Want me to open a PR?"}, e)
hook(f, {"hook_event_name": "UserPromptSubmit", "prompt": "Reply in the team thread"}, f)
hook(f, {"hook_event_name": "Stop", "last_assistant_message": "Sent the reply in the team thread."}, f)
call("PATCH", f"/api/sessions/{f}", {"seen": True, "pin": {"bucket": "parked", "reason": ""}})
hook(d, {"hook_event_name": "UserPromptSubmit", "prompt": "Bump the four outdated dependencies"}, d)
call("PATCH", f"/api/sessions/{d}", {"pin": {"bucket": "waiting", "reason": "CI on #15349"}, "by": "agent"})
hook(d, {"hook_event_name": "Stop", "last_assistant_message": "Pushed; waiting for CI.", "session_crons": [{"id": "x"}]}, d)
hook(c, {"hook_event_name": "UserPromptSubmit", "prompt": "Add per-VM disk I/O to the collector"}, c)
hook(c, {"hook_event_name": "PreToolUse", "tool_name": "TodoWrite", "tool_input": {"todos": [
    {"content": "Read the collector", "status": "completed", "activeForm": "Reading"},
    {"content": "Add disk I/O counters per VM", "status": "in_progress", "activeForm": "Adding"},
    {"content": "Show them in the table", "status": "pending", "activeForm": "Showing"}]}}, c)
hook(c, {"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": "/x/src/collector.rs"}}, c)
hook(b, {"hook_event_name": "UserPromptSubmit", "prompt": "Group last night's crashes and tell me which to file first"}, b)
hook(b, {"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [{"question": "Which crash bucket should I file first?", "header": "Bucket", "multiSelect": False, "options": [
    {"label": "Kernel extension panic", "description": "12 reports, all macOS 15; recommended, it takes the machine down"},
    {"label": "Updater crash", "description": "21 reports across platforms, recovers on its own"},
    {"label": "ARM64 only", "description": "8 reports on Linux ARM64, new since 2.3.2"}]}]}}, b)
hook(a, {"hook_event_name": "UserPromptSubmit", "prompt": "Re-run the enforcement check on the test hosts"}, a)
hook(a, {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm -rf build/out && make agentd", "description": "Clean build of agentd"}}, a)
hook(a, {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "rm -rf build/out && make agentd", "description": "Clean build of agentd"}}, a)
subprocess.run([str(ROOT / "bin/mute-notify"), "Docs build is green; preview is up", "-u", "https://example.org/preview"],
               env={**os.environ, "MUTE_SESSION": e, "MUTE_URL": U}, check=True, stdout=subprocess.DEVNULL)
print(json.dumps({"rel": rel, "cli": cli, "crash": crash, "win": win, "arm": arm, "docs": docs, "a": a, "b": b, "c": c, "d": d, "e": e, "f": f, "g": g}))
