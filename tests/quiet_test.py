"""Quiet hours: [ntfy] quiet_start and quiet_end keep notes from being pushed between them.

    python3 tests/quiet_test.py

Runs its own throwaway mute on port 7721 (its own state and config in /tmp; never 1984), with
the fake ntfy_send (tests/fake/ntfy_send writes to a log: nothing reaches ntfy). Times are this
computer's local time, chosen around the time the test runs:
- they are 17:00 to 08:00 unless set; one set alone keeps the other's default; both "" is none;
- a time that isn't one, or one bound "" without the other, stops mute with a message;
- in quiet hours, a note that comes due is held, not pushed;
- once they are over (mute restarted with hours that leave now out), it is pushed;
- the times are taken quoted ("22:00", "2200") or as TOML times (22:00:00).
The push loop runs every 20 s, so this takes a minute or two.
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PORT = 7721
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
from common import ROOT, call  # noqa: E402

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


def hhmm(minutes):
    minutes %= 24 * 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def write_config(quiet):
    cfg.write_text(f'[ntfy]\npush_after_minutes = 0.01\npush_cmd = "{ROOT}/tests/fake/ntfy_send"\n{quiet}\n')


def args():
    return [str(ROOT / "server.py"), "--port", str(PORT), "--state", str(state), "--config", str(cfg), "--log", str(LOG)]


def start(log="mute.log"):
    global LOG
    LOG = tmp / log
    proc = subprocess.Popen(args(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                            env={**os.environ, "MUTE_FAKE_PUSH_LOG": str(pushed)})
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


def refused(quiet):
    """mute with this [ntfy] quiet setting: what it says as it stops, or None if it started."""
    write_config(quiet)
    try:
        r = subprocess.run(args(), capture_output=True, text=True, timeout=90)
    except subprocess.TimeoutExpired:
        return None
    return r.stderr if r.returncode else None


def note(nid):
    return next((n for n in call("GET", "/api/state")["notes"] if n["id"] == nid), None)


def until(pred, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if got := pred():
            return got
        time.sleep(1)
    return None


if up():
    sys.exit(f"something already listens on {PORT}")
tmp = Path(tempfile.mkdtemp(prefix="mute-qt.", dir="/tmp"))
state, cfg, pushed = tmp / "state", tmp / "config.toml", tmp / "pushed.log"
LOG = tmp / "refused.log"


def told(quiet, log):
    """What mute's log says of quiet hours, started with this [ntfy] quiet setting."""
    write_config(quiet)
    stop(start(log))
    return [x.split("quiet hours: ", 1)[1] for x in (tmp / log).read_text().splitlines() if "quiet hours: " in x]

err = refused('quiet_start = "25:00"\nquiet_end = "07:00"')
check("a time that isn't one stops mute, and says which", bool(err) and 'quiet_start = \'25:00\'' in err, err)
err = refused('quiet_start = "22:00"\nquiet_end = ""')
check("one bound \"\" without the other stops it too", bool(err) and "go together" in err, err)
err = refused('quiet_start = 22\nquiet_end = 7')
check("and a number instead of a time", bool(err) and "expected a time" in err, err)

got = told("", "default.log")
check("unless set, quiet hours are 17:00 to 08:00", len(got) == 1 and "from 17:00 to 08:00" in got[0], got)
got = told('quiet_start = "2200"', "one.log")
check("one set alone (as 2200) keeps the other's default", len(got) == 1 and "from 22:00 to 08:00" in got[0], got)
got = told('quiet_start = ""\nquiet_end = ""', "none.log")
check('both "": no quiet hours', got == [], got)

lt = time.localtime()
m = lt.tm_hour * 60 + lt.tm_min
# From an hour ago round to two hours ago: every time but that hour is quiet, now included.
write_config(f'quiet_start = "{hhmm(m - 60)}"\nquiet_end = "{hhmm(m - 120)}"')
proc = start()
try:
    log = LOG.read_text()
    check("the log says when they are", f"no push to ntfy from {hhmm(m - 60)} to {hhmm(m - 120)}" in log,
          [x for x in log.splitlines() if "quiet" in x])
    nid = call("POST", "/api/notify", {"message": "quiet-test body", "title": "Quiet test"}).get("id")
    if not nid:
        nid = next(n["id"] for n in call("GET", "/api/state")["notes"] if n["title"] == "Quiet test")
    held = until(lambda: (note(nid) or {}).get("held"))
    check("in quiet hours, a note that comes due is held", bool(held), note(nid))
    check("and not pushed", not pushed.exists() or "quiet-test" not in pushed.read_text())
    check("the log says until when", f"quiet hours, pushed at {hhmm(m - 120)} if still unread" in LOG.read_text())
    stop(proc)

    # Quiet hours over: an hour from now to two hours from now, as TOML times.
    write_config(f"quiet_start = {hhmm(m + 60)}:00\nquiet_end = {hhmm(m + 120)}:00")
    proc = start()
    got = until(lambda: pushed.exists() and "quiet-test" in pushed.read_text() and pushed.read_text())
    check("once they are over, it is pushed", bool(got), got)
    check("once", bool(got) and got.count("quiet-test") == 1, got)
    check("the log says it was held", "pushed to ntfy after quiet hours" in LOG.read_text())
    nid2 = call("POST", "/api/notify", {"message": "loud-test body", "title": "Loud test"}).get("id")
    got = until(lambda: pushed.exists() and "loud-test" in pushed.read_text())
    check("outside them, a new note is pushed as before", bool(got))
    check("without saying it was held", "after quiet hours" not in next(
        (x for x in LOG.read_text().splitlines() if nid2 and f"note {nid2}: unread" in x), "after quiet hours"))
finally:
    stop(proc)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
