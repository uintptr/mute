"""Stop (POST /api/sessions/<id>/stop, asked for on 2026-12-23: a phone has no Esc): it interrupts the
turn; the prompt Claude puts back in its box is taken out and returned, so the next message goes alone;
a message queued for the turn's end is sent, alone too; refused when nothing is running. On tests/fake/box.py,
an agent with Claude's box. No Claude needed.

    python3 tests/stop_test.py        # the throwaway mute (tests/test-server, port 7710)
"""
import os
import sys
import tempfile
import time

from common import TESTS, call, new_session, screen, sess

PROMPT = "Write a story.\nMake it about a lighthouse keeper who has never once seen the sea.\nKeep it cheerful.\n\nNo ghosts."
failed, made = [], []
with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
    f.write(PROMPT)


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


def until(fn, timeout=8.0):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.1)
    return False


def agent(name):
    sid = new_session(name, command=f"python3 -I {TESTS}/fake/box.py {f.name}")
    made.append(sid)
    check(f"{name}: at work", until(lambda: sess(sid)["state"] == "working" and "a status line" in screen(sid)), sess(sid)["state"])
    return sid


def sent(sid):
    return [line for line in screen(sid).splitlines() if line.startswith("SENT:")]


try:
    a, b, c = agent("stop-plain"), agent("stop-queued"), agent("stop-esc")
    r = call("POST", f"/api/sessions/{a}/stop")
    check("Stop ends the turn", r.get("ok") and r.get("stopped") and sess(a)["state"] == "done", r)
    check("…and gives the whole prompt back, line breaks too", r.get("prompt") == PROMPT, r)
    check("…taken out of the agent's box", "Write a story" not in screen(a), screen(a))
    call("POST", f"/api/sessions/{a}/send", {"text": "Do this instead"})
    check("…so the next message goes alone", until(lambda: sent(a) == ["SENT:Do this instead"]), sent(a))
    r = call("POST", f"/api/sessions/{a}/stop")
    check("nothing running: refused", r.get("error") == 409, r)

    r = call("POST", f"/api/sessions/{b}/send", {"text": "After that, the garden"})
    check("a message sent meanwhile is queued", r.get("queued") is True, r)
    call("POST", f"/api/sessions/{b}/stop")
    check("Stop sends it, alone", until(lambda: sent(b) == ["SENT:After that, the garden"]), screen(b))
    check("…once", not sess(b)["queued"])

    call("POST", f"/api/sessions/{c}/send", {"text": "Queued before Esc"})
    call("POST", f"/api/sessions/{c}/answer", {"action": "deny"})  # refused: it asks nothing
    from common import hook
    hook(c, {"hook_event_name": "Interrupt", "source": "user", "reason": "stop", "via": "terminal"}, claude_id="box")
    check("interrupted in its terminal, what was queued is sent too", until(lambda: sent(c) == ["SENT:Queued before Esc"]), screen(c))
    sh = new_session("stop-shell")
    made.append(sh)
    check("a shell: refused", call("POST", f"/api/sessions/{sh}/stop").get("error") == 409)
finally:
    for sid in made:
        call("DELETE", f"/api/sessions/{sid}")
    os.unlink(f.name)

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
