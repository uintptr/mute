"""Pushing to the phone turned off and on again (the bell's switch): PATCH /api/notifications {push}.

    python3 tests/push_test.py

Runs its own throwaway mute on port 7722 (its own state and config in /tmp; never 1984), with
the fake ntfy_send (tests/fake/ntfy_send writes to a log: nothing reaches ntfy) and no quiet hours:
- on unless turned off; anything but true or false is refused;
- off: a note that comes due is not pushed; the setting is in settings.json and outlives a restart;
- on again: a new note is pushed, the one that came while off never is;
- the config ruling pushes out (push_after_minutes = 0, a push_cmd not found) is what `why` says.
The push loop runs every 20 s, so this takes a minute or two.
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PORT = 7722
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
from common import ROOT, call  # noqa: E402

fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra != "" and not ok else ""))


def up():
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2)
        return True
    except OSError:
        return False


def write_config(push='push_after_minutes = 0.01\npush_cmd = "{fake}"'):
    cfg.write_text('[ntfy]\n' + push.format(fake=ROOT / "tests/fake/ntfy_send") + '\nquiet_start = ""\nquiet_end = ""\n')


def start():
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(state), "--config", str(cfg),
                             "--log", str(LOG)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True, env={**os.environ, "MUTE_FAKE_PUSH_LOG": str(pushed)})
    for _ in range(120):
        if up():
            return proc
        time.sleep(0.5)
    sys.exit("mute did not start; see " + str(LOG))


def stop(proc):
    proc.terminate()  # uv, which passes it on to server.py
    proc.wait(timeout=30)
    for _ in range(40):
        if not up():
            return
        time.sleep(0.25)


def push():
    return call("GET", "/api/state")["push"]


def refused(body):
    """The HTTP status PATCH /api/notifications gives `body`."""
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}/api/notifications", method="PATCH",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def sent():
    return pushed.read_text() if pushed.exists() else ""


def until(pred, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if got := pred():
            return got
        time.sleep(1)
    return None


if up():
    sys.exit(f"something already listens on {PORT}")
tmp = Path(tempfile.mkdtemp(prefix="mute-push.", dir="/tmp"))
state, cfg, pushed, LOG = tmp / "state", tmp / "config.toml", tmp / "pushed.log", tmp / "mute.log"

write_config()
proc = start()
try:
    p = push()
    check("pushing is on unless turned off", p == {"on": True, "why": "", "after": 0.01, "quiet": ""}, p)
    check("push must be true or false", refused({"push": "no"}) == 400 and push()["on"])
    r = call("PATCH", "/api/notifications", {"push": False})
    check("turned off, the reply says so", r.get("push", {}).get("on") is False, r)
    check("…and so does the state", push()["on"] is False, push())
    check("the log says who turned it off", "pushing to the phone turned off by" in LOG.read_text())
    settings = json.loads((state / "settings.json").read_text())
    check("settings.json keeps it", settings.get("push") is False, settings)

    call("POST", "/api/notify", {"message": "while-off body", "title": "While off"})
    time.sleep(45)  # two rounds of the push loop, the note due long before
    check("off: a note that comes due is not pushed", "while-off" not in sent(), sent())

    stop(proc)
    proc = start()
    check("still off after a restart", push()["on"] is False, push())
    check("the log says it is off", "pushing to the phone is off" in LOG.read_text())

    r = call("PATCH", "/api/notifications", {"push": True})
    check("turned on again", r.get("push", {}).get("on") is True and push()["on"] is True, r)
    settings = json.loads((state / "settings.json").read_text())
    check("settings.json says since when", "push" not in settings and settings.get("push_since", 0) > time.time() - 60, settings)
    check("the same again changes nothing", refused({"push": True}) == 200 and LOG.read_text().count("turned on by") == 1)
    call("POST", "/api/notify", {"message": "back-on body", "title": "Back on"})
    got = until(lambda: "back-on" in sent())
    check("on again: a new note is pushed", bool(got), sent())
    check("the one that came while off never is", "while-off" not in sent(), sent())
    stop(proc)

    write_config('push_after_minutes = 0\npush_cmd = "{fake}"')
    proc = start()
    check("push_after_minutes = 0: the switch says why", push()["why"] == "push_after_minutes = 0 in the config", push())
    stop(proc)
    write_config('push_after_minutes = 5\npush_cmd = "no-such-ntfy-send"')
    proc = start()
    check("a push_cmd not found: the switch says why", push()["why"] == "no-such-ntfy-send not found", push())
finally:
    stop(proc)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
