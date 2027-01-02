"""Drive a session through Claude Code hook events (via the real bin/mute-hook) and check
the state mute derives at each step. No Claude needed; runs against tests/test-server.

    python3 tests/hooks_test.py
"""
import json
import sys

from common import call, hook, new_session, sess

sid = new_session("hooks-test")


def check(label, **want):
    s = sess(sid)
    got = {k: (s[k] if k != "need" else (s["need"] or {}).get("kind")) for k in want}
    ok = got == want
    print(("ok  " if ok else "FAIL"), label, got if ok else f"got {got} want {want}")
    return ok


def patch(body):
    call("PATCH", f"/api/sessions/{sid}", body)


H = lambda ev: hook(sid, ev)  # noqa: E731
ok = True
H({"hook_event_name": "SessionStart", "source": "startup"})
ok &= check("start", state="idle", bucket="done", agent="claude")
H({"hook_event_name": "UserPromptSubmit", "prompt": "fix the bug"})
ok &= check("prompt", state="working", bucket="working", last_prompt="fix the bug")
H({"hook_event_name": "PreToolUse", "tool_name": "Edit", "tool_input": {"file_path": "/x/src/main.rs"}})
ok &= check("edit", activity="Editing main.rs", bucket="working")
H({"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm -rf build", "description": "Clean build"}})
H({"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "rm -rf build"}})
ok &= check("permission", state="needs", bucket="needs", need="permission")
H({"hook_event_name": "Notification", "notification_type": "permission_prompt", "message": "Claude needs your permission"})
ok &= check("notification keeps details", need="permission")
s = sess(sid); ok &= s["need"]["input"]["command"] == "rm -rf build"
H({"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {}, "tool_response": {}})
ok &= check("allowed -> working", state="working", need=None)
H({"hook_event_name": "PreToolUse", "tool_name": "AskUserQuestion", "tool_input": {"questions": [
    {"question": "Which bucket first?", "header": "Bucket", "options": [{"label": "kext panic"}, {"label": "updater"}], "multiSelect": False}]}})
ok &= check("question", state="needs", need="question", bucket="needs")
patch({"snooze": 10})
ok &= check("snoozed", bucket="snoozed")
patch({"snooze": 0})
H({"hook_event_name": "PostToolUse", "tool_name": "AskUserQuestion", "tool_input": {}, "tool_response": {"answers": {"Which bucket first?": "updater"}}})
ok &= check("answered", state="working")
patch({"pin": {"bucket": "waiting", "reason": "CI on #482"}, "by": "agent"})
ok &= check("declared waiting mid-turn", bucket="waiting", state="working")
H({"hook_event_name": "Stop", "last_assistant_message": "Pushed the fix.\nCI is running.", "session_crons": [], "background_tasks": []})
ok &= check("stop keeps waiting", bucket="waiting", state="done", seen=False, last_message="Pushed the fix.\nCI is running.")
H({"hook_event_name": "UserPromptSubmit", "prompt": "CI passed, carry on"})
ok &= check("new prompt clears the pin", bucket="working", pin=None)
H({"hook_event_name": "Stop", "last_assistant_message": "Waiting for the build", "session_crons": [{"id": 1}], "background_tasks": []})
ok &= check("scheduled wakeup -> waiting", bucket="waiting", state="done")
H({"hook_event_name": "Stop", "last_assistant_message": "Woke up, built", "session_crons": [], "background_tasks": []})
ok &= check("a turn ending without it clears that", bucket="done", pin=None)
H({"hook_event_name": "Stop", "last_assistant_message": "Dev server started", "session_crons": [], "background_tasks": [{"id": "b1"}]})
ok &= check("background tasks don't make it waiting", bucket="done", state="done", pin=None)

# Claude's jobs that repeat (2027-01-02): nothing it waits for, and their own turns aren't to review.
long = "Look at the site. " * 80
JOBS = [{"id": "j1", "schedule": "13,43 * * * *", "recurring": True, "prompt": "Check the site"},
        {"id": "j2", "schedule": "15 * * * *", "recurring": True, "prompt": f"{long[:1000]}… [+{len(long) - 1000} chars]"}]
ONCE = {"id": "o1", "schedule": "0 9 3 1 *", "recurring": False, "prompt": "Is the build done?"}


def turn(said, prompt, jobs=JOBS):
    H({"hook_event_name": "UserPromptSubmit", "prompt": prompt})
    H({"hook_event_name": "Stop", "last_assistant_message": said, "session_crons": jobs, "background_tasks": []})


turn("Scheduled", "check the site every half hour")
ok &= check("a repeating job doesn't make it waiting; the turn that made it is to review", bucket="done", pin=None, seen=False)
turn("The site is up", "Check the site")
ok &= check("a run of it leaves that turn to review", bucket="done", seen=False, last_message="The site is up")
patch({"seen": True})
turn("The site is up", "Check the site")
ok &= check("…and once seen, its runs are not to review", bucket="done", seen=True, pin=None)
turn("Looked", long)
ok &= check("nor a run whose prompt the hook cuts", bucket="done", seen=True)
turn("Going well", "how is it going?")
ok &= check("an answer to you is", bucket="done", seen=False)
H({"hook_event_name": "UserPromptSubmit", "prompt": "Check the site"})
patch({"seen": True})
H({"hook_event_name": "Stop", "last_assistant_message": "Up", "session_crons": JOBS, "background_tasks": []})
ok &= check("seen while a run was on: stays seen", seen=True)
H({"hook_event_name": "UserPromptSubmit", "prompt": "Check the site"})
H({"hook_event_name": "StopFailure", "error": "overloaded"})
ok &= check("a run that fails needs you", bucket="needs", need="error")
turn("Building", "build it", [*JOBS, ONCE])
ok &= check("a one-off wakeup beside them: waiting", bucket="waiting", seen=False)
turn("Built", "Is the build done?")
ok &= check("…over once it came, and that turn is to review", bucket="done", pin=None, seen=False)
patch({"pin": {"bucket": "waiting", "reason": "CI"}, "by": "agent"})
H({"hook_event_name": "Stop", "last_assistant_message": "Pushed", "session_crons": JOBS, "background_tasks": []})
ok &= check("what the agent declared stays", bucket="waiting")
H({"hook_event_name": "UserPromptSubmit", "prompt": "go"})
H({"hook_event_name": "Interrupt", "source": "user", "reason": "stop", "via": "terminal"})
ok &= check("interrupt", state="done", seen=True, bucket="done")
hook(sid, {"hook_event_name": "UserPromptSubmit", "prompt": "nested claude -p"}, claude_id="other")
ok &= check("nested claude ignored", state="done")
H({"hook_event_name": "StopFailure", "error": "rate_limit", "last_assistant_message": "API Error: Rate limit reached"})
ok &= check("api error", need="error", bucket="needs")
patch({"pin": {"bucket": "parked", "reason": ""}})
ok &= check("needs beats a manual park", bucket="needs")
H({"hook_event_name": "UserPromptSubmit", "prompt": "retry"})
H({"hook_event_name": "SessionEnd", "reason": "prompt_input_exit"})
ok &= check("session end -> plain shell", agent="", hooks=False, bucket="shell")

# A reply sent while the agent works is queued, then typed in when the turn ends.
H({"hook_event_name": "SessionStart", "source": "startup"})
H({"hook_event_name": "UserPromptSubmit", "prompt": "build it"})
r = call("POST", f"/api/sessions/{sid}/send", {"text": "echo QUEUED-$((40+2))"})
ok &= check("reply queued while working", state="working") and r.get("queued") is True
H({"hook_event_name": "Stop", "last_assistant_message": "Built it."})
import time; time.sleep(2.5)  # noqa: E702
typed = "QUEUED-42" in "\n".join(call("GET", f"/api/sessions/{sid}/screen")["lines"])
print(("ok  " if typed else "FAIL"), "queued reply typed after Stop")
ok &= typed

call("DELETE", f"/api/sessions/{sid}")
print("ALL OK" if ok else "SOME FAILED")
sys.exit(0 if ok else 1)
