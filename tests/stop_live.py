"""Stop with a real Claude Code (Haiku), at a phone's width: at once after the prompt, which Claude puts
back in its box and mute takes out; and in the middle of a command, with a message queued.

    python3 tests/stop_live.py

Costs a few Haiku calls. Your own settings' hooks are left out (--setting-sources project,local).
"""
import sys
import threading
import time

from common import ROOT, call, new_session, screen, sess

PROMPT = ("Write a 300 word story about a lighthouse, straight away, and make the keeper somebody who has never once "
          "seen the sea before taking the job there.\nSecond line: keep it cheerful.\nThird line: no ghosts.")
failed = []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


def until(fn, timeout):
    end = time.time() + timeout
    while time.time() < end:
        if fn():
            return True
        time.sleep(0.05)
    return False


def claude(name, then):
    sid = new_session(name, cwd=str(ROOT), command='stty cols 47 rows 36; command claude --model haiku --setting-sources project,local '
                      '--permission-mode default --allowedTools "Bash(sleep:*)" --settings "$MUTE_HOOKS"')
    try:
        check(f"{name}: Claude is up", until(lambda: sess(sid)["hooks"], 25), screen(sid)[-300:])
        time.sleep(1.5)
        then(sid)
    except Exception as e:  # noqa: BLE001 - a thread's
        check(f"{name}: ran to its end", False, repr(e))
    finally:
        call("DELETE", f"/api/sessions/{sid}")


def early(sid):
    call("POST", f"/api/sessions/{sid}/send", {"text": PROMPT})
    until(lambda: sess(sid)["state"] == "working", 10)
    r = call("POST", f"/api/sessions/{sid}/stop")
    check("stopped before it said anything", r.get("stopped") is True, r)
    check("the prompt comes back whole", r.get("prompt") == PROMPT, r)
    check("Claude's box is empty", "lighthouse" not in screen(sid).rpartition("❯")[2], screen(sid)[-500:])
    call("POST", f"/api/sessions/{sid}/send", {"text": "Reply with just the word PINEAPPLE."})
    check("the next message goes alone", until(lambda: sess(sid)["last_prompt"] == "Reply with just the word PINEAPPLE.", 10), sess(sid)["last_prompt"])
    check("…and is answered", until(lambda: "PINEAPPLE" in sess(sid)["last_message"], 40), sess(sid)["last_message"])


def tool(sid):
    call("POST", f"/api/sessions/{sid}/send", {"text": "Run this exact bash command in the foreground, nothing else: sleep 45"})
    check("a command running", until(lambda: sess(sid)["activity"] not in ("", "Thinking"), 25), sess(sid)["activity"])
    time.sleep(1)
    r = call("POST", f"/api/sessions/{sid}/send", {"text": "Reply with just the word MANGO."})
    check("a message queued", r.get("queued") is True, r)
    r = call("POST", f"/api/sessions/{sid}/stop")
    check("stopped in the middle of it, nothing to give back", r.get("ok") is True and r.get("prompt") == "", r)
    check("the queued message is sent and answered", until(lambda: "MANGO" in sess(sid)["last_message"], 40), (sess(sid)["last_prompt"], sess(sid)["last_message"]))


threads = [threading.Thread(target=claude, args=x) for x in (("stop-early", early), ("stop-tool", tool))]
for t in threads:
    t.start()
for t in threads:
    t.join()
print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
