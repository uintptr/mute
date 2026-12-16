"""Sessions brought back after the computer restarts, with a real Claude (Haiku, two short turns).

    python3 tests/restore_live.py

Runs its own throwaway mute on port 7715 (its own state and config in /tmp; never 1984), then:
- a shell in a project, a Claude told a code word, and a shell whose Claude went away;
- a shell closed from the page, and one left with `exit` well before: neither may come back;
- "the computer restarts": every session's dtach dies first, then mute gets SIGTERM a second
  later, as at a shutdown where the sessions go just before mute;
- mute starts again on the same state: the three come back under their ids, names and project;
  the shell in its folder, Claude resumed in its conversation (it still knows the code word),
  its cut-off turn shown as to review, and the third as a shell.
Your own settings' hooks are left out (--setting-sources project,local), as in claude_live.py.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT = 7715
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
from common import ROOT, call, hook, screen, sess, wait  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra and not ok else ""))


def listening():
    r = subprocess.run(["lsof", "-a", "-nP", "-tiTCP:%d" % PORT, "-sTCP:LISTEN"], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


def start():
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(state), "--config", str(cfg),
                             "--log", str(tmp / "mute.log"), "--claude-args", "--setting-sources project,local --permission-mode default --model haiku"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env={**os.environ, "MUTE_FAKE_PUSH_LOG": str(tmp / "pushed.log")})
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2)
            return proc
        except OSError:
            time.sleep(0.5)
    sys.exit("mute did not start; see " + str(tmp / "mute.log"))


def stop(proc):
    """SIGTERM to the server itself (the python listening on the port), as at a shutdown."""
    pids = listening()
    assert len(pids) == 1, pids
    os.kill(pids[0], signal.SIGTERM)
    proc.wait(timeout=30)
    for _ in range(40):
        if not listening():
            return
        time.sleep(0.25)


def saved():
    return json.loads((state / "sessions.json").read_text())


def type_line(sid, text):
    r = call("POST", f"/api/sessions/{sid}/send", {"text": text})
    assert r.get("ok"), r


if listening():
    sys.exit(f"port {PORT} is in use")
tmp = Path(tempfile.mkdtemp(prefix="mute-rs.", dir="/tmp"))
state = tmp / "state"
shell_dir = tmp / "shell here"
shell_dir.mkdir()
cfg = tmp / "config.toml"
cfg.write_text(f'[projects]\ndefault_folder = "{tmp}"\n[ntfy]\nsubscribe = []\npush_after_minutes = 600\n'
               f'push_cmd = "{ROOT}/tests/fake/ntfy_send"\n')
# Inside the repo, which Claude already trusts (see resume_live.py).
(ROOT / "tests/tmp").mkdir(exist_ok=True)
claude_dir = os.path.realpath(tempfile.mkdtemp(prefix="restore-", dir=ROOT / "tests/tmp"))
proc = start()
made = []
try:
    pid = call("POST", "/api/projects", {"name": "Restore test", "repo": claude_dir})["id"]
    shell = call("POST", "/api/sessions", {"name": "plain shell", "project": pid, "cwd": str(shell_dir)})["id"]
    ghost = call("POST", "/api/sessions", {"name": "claude went away", "project": pid, "cwd": str(shell_dir)})["id"]
    closed = call("POST", "/api/sessions", {"name": "closed from the page", "cwd": str(shell_dir)})["id"]
    exited = call("POST", "/api/sessions", {"name": "left with exit", "cwd": str(shell_dir)})["id"]
    claude = call("POST", "/api/sessions", {"name": "the claude", "project": pid, "agent": "claude", "cwd": claude_dir,
                                             "prompt": "Remember the code word PELICAN for later. Reply with just: noted"})["id"]
    made = [shell, ghost, closed, exited, claude]
    wait(claude, lambda x: x["hooks"] and x["state"] == "done" and "noted" in x["last_message"].lower(), "Claude's first turn", 180)
    time.sleep(1.5)
    cid = saved()[claude].get("claude_id", "")
    check("Claude's conversation id is saved", bool(re.fullmatch(r"[0-9a-f-]{36}", cid)), cid)

    type_line(exited, "exit")
    call("DELETE", f"/api/sessions/{closed}")
    time.sleep(7)  # past the few seconds a session that ended on its own is kept
    check("a shell left with exit is forgotten after a few seconds", exited not in saved(), list(saved()))
    check("a shell closed from the page is forgotten", closed not in saved())

    # The last turn is cut off by the restart; the third shell's Claude reported, then left.
    hook(claude, {"hook_event_name": "UserPromptSubmit", "prompt": "a long job"}, claude_id=cid)
    hook(ghost, {"hook_event_name": "SessionStart", "source": "startup"}, claude_id="00000000-0000-4000-8000-000000000000")
    type_line(shell, "echo before-the-restart")
    time.sleep(1)

    # "The computer restarts": the sessions die, then mute a second later.
    subprocess.run(["pkill", "-TERM", "-f", f"dtach -n [^ ]*{tmp.name}/state/sessions/"])
    time.sleep(1)
    stop(proc)
    left = saved()
    check("sessions that died just before mute are still saved", all(s in left for s in (shell, ghost, claude)), list(left))
    check("the closed and exited ones are not", closed not in left and exited not in left, list(left))

    proc = start()
    for _ in range(60):
        if all(sess(s) for s in (shell, ghost, claude)):
            break
        time.sleep(0.5)
    a, g, c = sess(shell), sess(ghost), sess(claude)
    check("all three are back, under their ids", a and g and c)
    check("the closed and exited ones are not back", sess(closed) is None and sess(exited) is None)
    check("names and project kept", a and g and c and (a["name"], g["name"], c["name"]) == ("plain shell", "claude went away", "the claude")
          and a["project"] == g["project"] == c["project"] == pid)
    type_line(shell, "pwd")
    time.sleep(1.5)
    check("the shell is in its folder", str(shell_dir) in screen(shell), screen(shell)[-300:])
    log = call("GET", f"/api/projects/{pid}/log")
    text = lambda sid: " | ".join(e["text"] for e in log if e.get("session") == sid)  # noqa: E731
    check("the shell's log says it was brought back", "Brought back after a restart, as a shell" in text(shell), text(shell))
    check("the third comes back as a shell, not Claude", "as a shell" in text(ghost) and "Claude resumed" not in text(ghost), text(ghost))
    check("Claude's log says it was resumed, its turn cut off", "Claude resumed in its conversation (its turn was cut off" in text(claude), text(claude))
    c = wait(claude, lambda x: x["hooks"] and x["agent"] == "claude", "Claude resumed, reporting through hooks", 90)
    check("its cut-off turn is to review", c["bucket"] == "done" and not c["seen"], (c["bucket"], c["seen"]))
    check("its last words are kept", "noted" in c["last_message"].lower(), c["last_message"])
    time.sleep(2)
    call("POST", f"/api/sessions/{claude}/send", {"text": "What was the code word? Reply with just the word."})
    c = wait(claude, lambda x: x["state"] == "done" and "pelican" in x["last_message"].lower(), "it remembers", 180)
    check("Claude still knows the code word", "pelican" in c["last_message"].lower(), c["last_message"])
    logged = (tmp / "mute.log").read_text()
    check("mute.log says what came back", logged.count("brought back after a restart") == 3, logged.count("brought back after a restart"))
finally:
    for s in made:
        if sess(s):
            call("DELETE", f"/api/sessions/{s}")
    try:
        stop(proc)
    except Exception as e:  # noqa: BLE001
        print("could not stop the test mute:", e)
    subprocess.run(["pkill", "-TERM", "-f", f"dtach -n [^ ]*{tmp.name}/state/sessions/"])
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.rmtree(claude_dir, ignore_errors=True)

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
