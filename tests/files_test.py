"""A file given to a session (POST /api/sessions/<id>/files?name=&type=1): kept in the state folder
for this user only, its path typed into the terminal without Enter, names made safe, two at once
kept apart, too big, empty or during a question refused. And a queued message taken back (PATCH
{unqueue}). On the throwaway mute (tests/test-server, port 7710).

    python3 tests/files_test.py
"""
import os
import stat
import sys
import time
import urllib.error
import urllib.request
import json
from pathlib import Path
from urllib.parse import quote

from common import U, call, hook, new_session, screen, sess

fails = []


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def give(sid, name, data, typed=False, origin=""):
    req = urllib.request.Request(f"{U}/api/sessions/{sid}/files?name={quote(name)}{'&type=1' if typed else ''}", method="POST", data=data,
                                 headers={"Content-Type": "application/octet-stream", **({"Origin": origin} if origin else {})})
    try:
        return json.load(urllib.request.urlopen(req, timeout=30))
    except urllib.error.HTTPError as e:
        return {"error": e.code, "text": e.read().decode()}
    except (urllib.error.URLError, ConnectionError) as e:  # refused before the whole body was read
        return {"error": 413, "text": str(e)}


sh, ag = new_session("files-shell"), new_session("files-agent", command="sleep 1000")
try:
    time.sleep(1)
    r = give(sh, "Capture d'écran; rm -rf ~.png", b"\x89PNG....", typed=True)
    path = Path(r["path"])
    check("kept, its name made safe", path.read_bytes() == b"\x89PNG...." and path.name.endswith("Capture-d-cran-rm--rf-.png"), r)
    check("…for this user only", stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700)
    time.sleep(0.6)
    flat = "".join(call("GET", f"/api/sessions/{sh}/screen")["lines"]).replace(" ", "")
    check("its path is typed in the terminal", str(path) in flat, flat[-300:])
    check("…and not entered", "denied" not in flat and "notfound" not in flat.replace(" ", ""), flat[-300:])
    a, b = give(sh, "x.png", b"1"), give(sh, "x.png", b"2")
    check("two of one name are kept apart", a["path"] != b["path"] and Path(a["path"]).read_bytes() == b"1")
    for name in ("../../etc/passwd", "/", "", ".."):
        p = Path(give(sh, name, b"z")["path"])
        check(f"a name cannot leave the folder: {name!r}", p.parent == path.parent and p.exists(), p)
    check("empty: refused", give(sh, "e", b"")["error"] == 400)
    check("5 MB: taken", give(sh, "photo.jpg", os.urandom(5 << 20)).get("size") == 5 << 20)
    check("over 25 MB: refused", give(sh, "big", bytes((25 << 20) + 1))["error"] == 413)
    check("from another site: refused", give(sh, "x", b"1", origin="https://evil.example")["error"] == 403)
    check("no such session", give("0", "x", b"1")["error"] == 404)

    old = path.with_name("old.png"); old.write_bytes(b"o"); os.utime(old, (1, 1))
    give(sh, "y.png", b"1")
    check("those two weeks old go", not old.exists() and path.exists())

    hook(ag, {"hook_event_name": "UserPromptSubmit", "prompt": "go"})
    for text in ("first", "second"):
        call("POST", f"/api/sessions/{ag}/send", {"text": text})
    check("two messages queued", sess(ag)["queued"] == ["first", "second"], sess(ag)["queued"])
    call("PATCH", f"/api/sessions/{ag}", {"unqueue": "first"})
    check("one taken back, the other stays", sess(ag)["queued"] == ["second"], sess(ag)["queued"])
    check("…again: it is gone", call("PATCH", f"/api/sessions/{ag}", {"unqueue": "first"}).get("error") == 409)
    hook(ag, {"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "ls"}})
    check("a path is not typed into a permission", give(ag, "x.png", b"1", typed=True)["error"] == 409)
    check("…but can be attached to what comes after", "path" in give(ag, "x.png", b"1"))
finally:
    for sid in (sh, ag):
        call("DELETE", f"/api/sessions/{sid}")
print(f"{len(fails)} failed: {fails}" if fails else "ALL OK")
sys.exit(1 if fails else 0)
