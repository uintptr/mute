"""Helpers for the tests: they talk to the test server (tests/test-server, port 7710)."""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

U = os.environ.get("MUTE_TEST_URL", "http://127.0.0.1:7710")
ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"


def call(method, path, body=None, timeout=60):
    req = urllib.request.Request(U + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"} if body is not None else {})
    try:
        return json.load(urllib.request.urlopen(req, timeout=timeout))
    except urllib.error.HTTPError as e:
        return {"error": e.code, "text": e.read().decode()}


def sess(sid):
    return next((x for x in call("GET", "/api/state")["sessions"] if x["id"] == sid), None)


def screen(sid):
    return "\n".join(line for line in call("GET", f"/api/sessions/{sid}/screen")["lines"] if line.strip())


def new_session(name, cwd="/tmp", **extra):
    return call("POST", "/api/sessions", {"name": name, "cwd": cwd, **extra})["id"]


def hook(sid, ev, claude_id="abc", transcript="/nonexistent"):
    """Send a Claude Code hook event through the real bin/mute-hook, as a session would."""
    ev = {"session_id": claude_id, "transcript_path": transcript, "cwd": str(ROOT), **ev}
    r = subprocess.run([str(ROOT / "bin/mute-hook")], input=json.dumps(ev).encode(),
                       env={**os.environ, "MUTE_SESSION": sid, "MUTE_URL": U}, capture_output=True, timeout=5)
    assert r.returncode == 0 and r.stdout == b"", (r.returncode, r.stdout)  # hook output would reach Claude
    time.sleep(0.05)


def wait(sid, pred, label, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = sess(sid)
        if s and pred(s):
            print(f"[{time.time() - t0:5.1f}s] {label}: bucket={s['bucket']} state={s['state']} "
                  f"need={(s['need'] or {}).get('kind')} activity={s['activity']!r}")
            return s
        time.sleep(0.5)
    s = sess(sid)
    print(f"TIMEOUT waiting for {label}; last: bucket={s and s['bucket']} state={s and s['state']}")
    print(screen(sid))
    sys.exit(1)
