"""Notes leave the bell when what they are about is over. Against the test server:

    tests/test-server &
    python3 tests/notes_test.py

- a "waiting on you" note is marked read once the session no longer waits on you;
- a closed session's notes are marked read;
- a deleted project's own notes are marked read, its sessions' notes are not.
The test server's config posts "waiting on you" after 0.2 minutes; the loop runs every 20 s.
"""
import sys
import time

from common import call, hook, new_session

failed = []


def note(nid):
    return next((n for n in call("GET", "/api/state")["notes"] if n["id"] == nid), None)


def notes_of(sid, kind=""):
    return [n for n in call("GET", "/api/state")["notes"] if n.get("session") == sid and (not kind or n.get("kind") == kind)]


def check(label, ok):
    print(f"{'ok  ' if ok else 'FAIL'} {label}")
    if not ok:
        failed.append(label)


def wait_for(label, pred, timeout=70):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = pred()
        if r:
            return r
        time.sleep(1)
    check(f"{label} (timed out)", False)
    return None


# 1. A session that waits on you gets a "waiting on you" note; answering it clears the note.
sid = new_session("asker", command="sleep 100000")
time.sleep(0.5)
hook(sid, {"hook_event_name": "SessionStart", "source": "startup"}, sid)
hook(sid, {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "make"}}, sid)
hook(sid, {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "make"}}, sid)
waiting = wait_for("waiting note posted", lambda: notes_of(sid, "waiting"))
if waiting:
    check("waiting note starts unread", not waiting[0]["read"])
    hook(sid, {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "make"}}, sid)
    time.sleep(0.3)
    check("answered: waiting note marked read", note(waiting[0]["id"])["read"])

# 2. A note from the agent in a session is marked read when the session is closed.
n = call("POST", "/api/notify", {"message": "tests are green", "session": sid})
check("agent note starts unread", not note(n["id"])["read"])
call("DELETE", f"/api/sessions/{sid}")
time.sleep(0.5)
check("closed session: its note marked read", note(n["id"])["read"])

# 3. Deleting a project marks its own notes read, not those of its sessions (they keep running).
pid = call("POST", "/api/projects", {"name": "notes test"})["id"]
other = new_session("survivor", command="sleep 100000", project=pid)
time.sleep(0.3)
own = call("POST", "/api/notify", {"message": "CI passed", "project": pid})
kept = call("POST", "/api/notify", {"message": "still here", "session": other})
call("DELETE", f"/api/projects/{pid}")
time.sleep(0.3)
check("deleted project: its own note marked read", note(own["id"])["read"])
check("deleted project: its session's note left unread", not note(kept["id"])["read"])
call("DELETE", f"/api/sessions/{other}")

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
