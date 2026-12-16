"""Resume an earlier Claude conversation in a test-server session (POST /api/sessions with `resume`).

    python3 tests/resume_live.py

Makes one throwaway conversation with a single Haiku call (`claude -p`, in a folder under tests/tmp), then
checks that:
- it is listed by /api/claude/conversations, with the folder it started in and its prompt;
- resuming it starts Claude there, on the same conversation, reporting through mute's hooks;
- while it is open it is marked open in that session, and a second resume is refused;
- once the session is closed it is no longer marked open;
- bad and unknown ids are refused, and so is a conversation open in another terminal (when the
  machine has one, such as the Claude running this test).

Resuming itself costs nothing: no prompt is sent. Your own settings' hooks are left out
(--setting-sources project,local), as in claude_live.py.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from common import ROOT, call, sess, wait

fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name + (f"  ({extra})" if extra else ""))


def listed(cid):
    return next((c for c in call("GET", "/api/claude/conversations") if c["id"] == cid), None)


# Inside the repo, which Claude already trusts: a new folder elsewhere gets Claude's
# "do you trust this folder?" prompt, and no hooks until it is answered.
(ROOT / "tests/tmp").mkdir(exist_ok=True)
folder = os.path.realpath(tempfile.mkdtemp(prefix="resume-", dir=ROOT / "tests/tmp"))
env ={k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}  # not a Claude inside a Claude
r = subprocess.run(["claude", "-p", "Reply with just the word ready.", "--model", "haiku",
                    "--setting-sources", "project,local", "--output-format", "json"],
                   cwd=folder, env=env, capture_output=True, text=True, timeout=180)
cid = json.loads(r.stdout)["session_id"]
print("conversation", cid, "in", folder)

c = listed(cid)
check("listed", c is not None)
check("with the folder it started in", c and c["cwd"] == folder, c and c["cwd"])
check("with its prompt", c and "ready" in c["prompt"], c and c["prompt"])
check("not open", c and c["open"] == "", c and c["open"])

cmd = f'command claude --setting-sources project,local --settings "$MUTE_HOOKS" --resume {cid}'
s = call("POST", "/api/sessions", {"resume": cid, "command": cmd})
sid = s.get("id")
check("resumed", bool(sid), s)
check("in its folder", s.get("cwd") == folder, s.get("cwd"))
check("named after the conversation", s.get("name") == (c or {}).get("title") or s.get("name") == "", s.get("name"))
wait(sid, lambda x: x["hooks"], "hooks arrived", 60)
c = None
for _ in range(20):
    c = listed(cid)
    if c and c["open"]:
        break
    time.sleep(0.5)
check("marked open in that session", c and c["open"] == "mute" and c["open_sid"] == sid, c and (c["open"], c["open_sid"]))

again = call("POST", "/api/sessions", {"resume": cid})
check("a second resume is refused", again.get("error") == 409 and "already open in mute" in again.get("text", ""), again)

call("DELETE", f"/api/sessions/{sid}")
for _ in range(30):
    c = listed(cid)
    if c and not c["open"]:
        break
    time.sleep(0.5)
check("not open once the session is closed", c and c["open"] == "", c and c["open"])
check("the session is gone", sess(sid) is None)

bad = call("POST", "/api/sessions", {"resume": "not-an-id"})
check("a bad id is refused", bad.get("error") == 400, bad)
unknown = call("POST", "/api/sessions", {"resume": str(uuid.uuid4())})
check("an unknown id is refused", unknown.get("error") == 404, unknown)
elsewhere = next((x for x in call("GET", "/api/claude/conversations") if x["open"] == "elsewhere"), None)
if elsewhere:
    r2 = call("POST", "/api/sessions", {"resume": elsewhere["id"]})
    check("one open in another terminal is refused", r2.get("error") == 409 and "another terminal" in r2.get("text", ""), r2)
else:
    print("skip one open in another terminal: no Claude is running outside mute")

shutil.rmtree(folder, ignore_errors=True)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
