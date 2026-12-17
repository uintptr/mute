"""mute with `[claude] hooks = false`: Claude gets none of mute's hooks, yet a restart still
resumes it in its conversation.

    python3 tests/nohooks_test.py

Runs its own throwaway mute on port 7717 (its own state and config in /tmp; never 1984), with
CLAUDE_CONFIG_DIR (mute's) in that folder and a fake `claude` (tests/fake/sessionfile/claude) that
only writes its sessions/<pid>.json there, as Claude does, and waits. Nothing touches your ~/.claude.
- a shell gets no `claude` function and no MUTE_HOOKS;
- a `claude` mute types (here, resuming) goes without --settings;
- the fake Claude in the foreground: its conversation id is read from its file;
- "the computer restarts" (mute stops, then the session dies): it comes back with
  `claude --resume <id>` typed, still without --settings.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT = 7717
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
from common import ROOT, call, screen  # noqa: E402

CID = "11111111-2222-3333-4444-555555555555"
fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra and not ok else ""))


def up():
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2)
        return True
    except OSError:
        return False


def start():
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(state), "--config", str(cfg),
                             "--log", str(tmp / "mute.log")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env={**os.environ, "CLAUDE_CONFIG_DIR": str(claude_home),
                                 "PATH": f"{fake.parent}:{os.environ['PATH']}"})
    for _ in range(120):
        if up():
            return proc
        time.sleep(0.5)
    sys.exit("mute did not start; see " + str(tmp / "mute.log"))


def stop(proc):
    proc.terminate()  # uv, which passes it on to server.py
    proc.wait(timeout=30)
    for _ in range(40):
        if not up():
            return
        time.sleep(0.25)


def until(label, pred, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = pred()
        if got:
            return got
        time.sleep(0.5)
    check(label, False, "timed out")
    return None


def saved(sid):
    return json.loads((state / "sessions.json").read_text()).get(sid, {})


if up():
    sys.exit(f"something already listens on {PORT}")
tmp = Path(tempfile.mkdtemp(prefix="mute-nh.", dir="/tmp"))  # short: dtach sockets live in it
state, cfg, claude_home, work = tmp / "state", tmp / "config.toml", tmp / "claude", tmp / "work"
for d in (claude_home / "sessions", claude_home / "projects" / "-work", work):
    d.mkdir(parents=True)
cfg.write_text(f'[claude]\nhooks = false\n[ntfy]\npush_cmd = ""\n[projects]\ndefault_folder = "{work}"\n')
fake = ROOT / "tests" / "fake" / "sessionfile" / "claude"
# The conversation the restart will look for, started in `work`.
(claude_home / "projects" / "-work" / f"{CID}.jsonl").write_text(
    json.dumps({"type": "user", "cwd": str(work), "sessionId": CID, "message": {"role": "user", "content": "say hi"}}) + "\n"
    + json.dumps({"type": "last-prompt", "lastPrompt": "say hi", "sessionId": CID}) + "\n")
sids = []
proc = start()
try:
    shell = call("POST", "/api/sessions", {"name": "plain", "cwd": str(work)})["id"]
    sids.append(shell)
    time.sleep(1)
    call("POST", f"/api/sessions/{shell}/send", {"text": "declare -F claude || echo NO-FUNCTION; echo HOOKS=[$MUTE_HOOKS]"})
    got = until("the shell answers", lambda: "HOOKS=[]" in screen(shell) and screen(shell))
    check("a shell has no claude function", got and "NO-FUNCTION" in got, got)
    check("nor MUTE_HOOKS", got and "HOOKS=[]" in got, got)

    sid = call("POST", "/api/sessions", {"name": "fake claude", "cwd": str(work), "command": f"FAKE_CLAUDE_HOME={claude_home} FAKE_CLAUDE_ID={CID} {fake}"})["id"]
    sids.append(sid)
    meta = until("its conversation id is read from Claude's own file", lambda: saved(sid).get("claude_id") == CID and saved(sid))
    check("the scan sees Claude without hooks and reads its conversation id", bool(meta) and meta.get("fg_agent") == "claude"
          and not meta.get("hooks"), meta)

    call("PATCH", f"/api/sessions/{sid}", {"color": "#4ade80", "full": True})
    until("its colour and full screen are saved", lambda: saved(sid).get("color") == "#4ade80" and saved(sid).get("full") is True)

    # The computer restarts: mute stops first, then the session dies with it.
    stop(proc)
    pid = subprocess.run(["pgrep", "-f", f"dtach -n {state}/sessions/{sid}.sock"], capture_output=True, text=True).stdout.split()
    for p in pid:
        os.kill(int(p), 15)
    subprocess.run(["pkill", "-f", f"{fake}"], check=False)
    time.sleep(1)
    proc = start()
    line = until("Claude resumed after the restart", lambda: next((x for x in screen(sid).splitlines() if f"--resume {CID}" in x), None))
    check("after a restart it is resumed in its conversation", bool(line), screen(sid))
    check("still without mute's hooks", bool(line) and "--settings" not in line, line)
    back = next((x for x in call("GET", "/api/state")["sessions"] if x["id"] == sid), {})
    check("it comes back with its colour", back.get("color") == "#4ade80", back.get("color"))
    check("and in full screen", back.get("full") is True, back.get("full"))
    log = (tmp / "mute.log").read_text()
    check("the log says so", f"Claude resumed in conversation {CID}" in log,
          " | ".join(x for x in log.splitlines() if "brought back" in x or "bringing back" in x))
finally:
    for s in sids:
        try:
            call("DELETE", f"/api/sessions/{s}")
        except Exception:
            pass
    stop(proc)
    subprocess.run(["pkill", "-f", f"{fake}"], check=False)
    shutil.rmtree(tmp, ignore_errors=True)

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
