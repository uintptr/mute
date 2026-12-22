#!/usr/bin/env python3
"""Sessions started at the same moment each get an id of their own: ids are the time in milliseconds,
and two started within one used to take the same (the second failed: "dtach failed to start the session").

    tests/test-server &
    python3 tests/ids_test.py
"""
import json
import os
import sys
import threading
import urllib.error
import urllib.request

BASE = os.environ.get("MUTE_TEST_URL", "http://127.0.0.1:7710")
ROUNDS, AT_ONCE = 5, 8


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method, headers={"Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"null")


made, errors = [], []


def start(gate):
    gate.wait()
    try:
        made.append(call("POST", "/api/sessions", {"name": "same moment", "cwd": "/tmp"})["id"])
    except urllib.error.HTTPError as e:
        errors.append(f"{e.code} {e.read().decode()[:80]}")


try:
    for _ in range(ROUNDS):
        gate = threading.Barrier(AT_ONCE)
        threads = [threading.Thread(target=start, args=(gate,)) for _ in range(AT_ONCE)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    listed = {s["id"] for s in call("GET", "/api/state")["sessions"]}
finally:
    for sid in set(made):
        try:
            call("DELETE", f"/api/sessions/{sid}")
        except urllib.error.HTTPError:
            pass

total = ROUNDS * AT_ONCE
ok = not errors and len(set(made)) == total and set(made) <= listed
print(f"{'ok  ' if ok else 'FAIL'} {total} sessions started {AT_ONCE} at a time: {len(set(made))} ids, "
      f"{len(errors)} refused {sorted(set(errors))}")
sys.exit(0 if ok else 1)
