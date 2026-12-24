"""Other computers, against the test server, whose [remote] ssh is tests/fake/ssh: "the other
computer" is this one, with its own home folder, so nothing needs a second machine.

    tests/test-server &
    uv run --no-project --with aiohttp python -I tests/remote_test.py

- a computer that can't be reached shows as offline, with ssh's reason;
- adding one copies mute there, starts it and connects; its sessions and projects come in
  with ids ending in @<name>;
- a session there: typed into, its screen read, its terminal through the controller, hooks
  (curl, and mute's own Python when curl is missing), mute-notify (into the bell here) and
  mute-state, renamed;
- projects there, a sub-project, a session in one; nothing moves between computers;
- its folder suggestions and Claude conversations, its project log;
- a worktree there: what changed in it, and its files (the tree, a file, its bytes, by name);
- reconnecting keeps its sessions; when that computer restarts (its sessions die, then its mute),
  they come back once it is reached again;
- removing it closes them and deletes its folder there.
"""
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from urllib.parse import urlencode

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import U, call  # noqa: E402

failed = []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra and not ok else ''}")
    if not ok:
        failed.append(label)


def state():
    return call("GET", "/api/state")


def host(name):
    return next((h for h in state()["hosts"] if h["name"] == name), None)


def wait_for(label, pred, timeout=60, every=0.5):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = pred()
        if got:
            return got
        time.sleep(every)
    check(f"{label} (timed out after {timeout} s)", False)
    return None


def far_sess(sid):
    return next((s for s in state()["sessions"] if s["id"] == sid), None)


def screen(sid):
    return "\n".join(call("GET", f"/api/sessions/{sid}/screen").get("lines") or [])


def typed(sid, text):
    r = call("POST", f"/api/sessions/{sid}/send", {"text": text})
    assert r.get("ok"), r


assert not state()["hosts"], "start from a fresh test server: it already has computers"

# -- a computer that can't be reached
h = call("POST", "/api/hosts", {"ssh": "unreachable", "name": "nowhere"})
check("adding a computer answers with it", h.get("name") == "nowhere", h)
h = wait_for("an unreachable computer goes offline", lambda: (x := host("nowhere")) and x["state"] == "offline" and x)
check("it says why", h and "Connection refused" in h["detail"], h and h["detail"])
check("a name that's taken is refused", call("POST", "/api/hosts", {"ssh": "x", "name": "nowhere"}).get("error") == 409)
check("an ssh option is refused as a host", call("POST", "/api/hosts", {"ssh": "-oProxyCommand=x"}).get("error") == 400)
r = call("DELETE", "/api/hosts/nowhere?forget=1")
check("forgetting it", r.get("name") == "nowhere" and not host("nowhere"), r)

# -- one that can
h = call("POST", "/api/hosts", {"ssh": "fakebox"})
check("named after its ssh host", h.get("name") == "fakebox", h)
t0 = time.time()
h = wait_for("it comes online", lambda: (x := host("fakebox")) and x["state"] == "online" and x, timeout=240)
if not h:
    print(host("fakebox"))
    sys.exit(1)
print(f"     online after {time.time() - t0:.1f} s: {h['system']}, home {h['home']}")
far_dir = os.path.join(h["home"], ".mute-far")
check("its folder is there, private", os.path.isdir(far_dir) and oct(os.stat(far_dir).st_mode & 0o777) == "0o700")
check("mute's copy, uv, the config", all(os.path.exists(os.path.join(far_dir, p)) for p in ("tools/uv", "config.toml", "state/mute.sock")))
far_settings = os.path.join(far_dir, "claude", "settings.json")
if os.path.exists(os.path.expanduser("~/.claude/settings.json")):
    try:
        with open(far_settings, encoding="utf-8") as f:
            text = f.read()
        json.loads(text)
        check("our settings.json there is valid JSON, its ~/.claude paths moved",
              "$HOME/.claude/" not in text and "~/.claude/" not in text and (far_dir + "/claude/" in text or ".claude" not in text))
    except (OSError, ValueError) as e:
        check("our settings.json there is valid JSON", False, e)
try:
    with open(os.path.join(far_dir, "claude", "CLAUDE.md"), encoding="utf-8") as f:
        far_md = f.read()
except OSError as e:
    far_md = str(e)
ours = open(os.path.expanduser("~/.claude/CLAUDE.md"), encoding="utf-8").read() if os.path.exists(os.path.expanduser("~/.claude/CLAUDE.md")) else ""
check("our CLAUDE.md there, then an import of that computer's own",
      far_md.startswith(ours.rstrip("\n")) and far_md.rstrip("\n").endswith("\n@~/.claude/CLAUDE.md"), far_md[-200:])

# -- a session there
s = call("POST", "/api/sessions", {"host": "fakebox", "name": "far shell"})
sid = s.get("id", "")
check("a session there gets an id ending in @fakebox", sid.endswith("@fakebox"), s)
check("it starts in that computer's home folder", s.get("cwd") == h["home"], s.get("cwd"))
check("it is in the state, with its computer", wait_for("in the state", lambda: (x := far_sess(sid)) and x.get("host") == "fakebox"))
time.sleep(1)
typed(sid, "echo far-$((6*7)) $MUTE_SESSION")
check("typing reaches it, and its screen comes back", wait_for("far-42 on its screen", lambda: "far-42 " in screen(sid)))
check("$MUTE_SESSION there is its own id, without @", f"far-42 {sid.split('@')[0]}" in screen(sid), screen(sid)[-200:])


async def terminal():
    async with aiohttp.ClientSession() as http:
        async with http.ws_connect(f"{U.replace('http', 'ws')}/ws/term/{sid}") as ws:
            await ws.send_str('{"type":"resize","cols":100,"rows":30}')
            await asyncio.sleep(0.5)
            await ws.send_bytes(b"echo through-the-$((1+1))-tunnels; stty size\r")
            got = b""
            end = time.time() + 15
            while time.time() < end and not (b"through-the-2-tunnels" in got and b"30 100" in got):
                try:
                    msg = await ws.receive(timeout=2)
                except asyncio.TimeoutError:
                    continue
                if msg.type == aiohttp.WSMsgType.BINARY:
                    got += msg.data
            return got


out = asyncio.run(terminal())
check("its terminal, through the controller", b"through-the-2-tunnels" in out, out[-200:])
check("a resize reaches it", b"30 100" in out, out[-200:])

# Hooks: curl to the socket file, then mute's own Python with no curl to be found. (No real
# Claude runs there, so the session soon goes back to a shell: its last prompt stays.)
typed(sid, """printf '{"hook_event_name":"UserPromptSubmit","prompt":"far work","session_id":"c1"}' | mute-hook""")
check("a hook from there (curl)", wait_for("its prompt", lambda: (x := far_sess(sid)) and x["last_prompt"] == "far work"))
wait_for("it settles (a working Claude's session queues what is typed)", lambda: (x := far_sess(sid)) and x["state"] != "working")
typed(sid, """printf '{"hook_event_name":"UserPromptSubmit","prompt":"far fallback","session_id":"c1"}' | PATH=/nonexistent "$MUTE_BIN/mute-hook" """)
check("a hook from there (no curl: mute's Python)", wait_for("its prompt", lambda: (x := far_sess(sid)) and x["last_prompt"] == "far fallback"))
wait_for("it settles again", lambda: (x := far_sess(sid)) and x["state"] != "working")
typed(sid, 'mute-notify "built on the far side" -t "Far note"')
n = wait_for("its note in the bell here", lambda: next((n for n in state()["notes"] if n["title"] == "Far note"), None))
check("the note is tied to the session, and its computer", n and n["session"] == sid and n.get("host") == "fakebox", n)
typed(sid, 'mute-state waiting "a far CI run"')
check("mute-state from there", wait_for("waiting", lambda: (x := far_sess(sid)) and x["bucket"] == "waiting"))
r = call("PATCH", f"/api/sessions/{sid}", {"name": "renamed far"})
check("renaming it", r.get("label") == "renamed far" and r.get("id") == sid, r)

# -- projects there
p = call("POST", "/api/projects", {"host": "fakebox", "name": "far project", "repo": "~"})
pid = p.get("id", "")
check("a project there", pid.endswith("@fakebox") and p.get("repo") == h["home"], p)
sub = call("POST", "/api/projects", {"name": "far sub", "parent": pid})
check("a sub-project, there because its parent is", sub.get("id", "").endswith("@fakebox") and sub.get("parent") == pid, sub)
s2 = call("POST", "/api/sessions", {"project": sub["id"]})
check("a session in it starts in the parent's folder", s2.get("id", "").endswith("@fakebox") and s2.get("cwd") == h["home"]
      and s2.get("project") == sub["id"], s2)
x = wait_for("the sub-project lists its session", lambda: next((q for q in state()["projects"] if q["id"] == sub["id"] and q["sessions"]), None))
check("the project lists its sessions with @", x and x["sessions"] == [s2["id"]], x)
mine = call("POST", "/api/projects", {"name": "here project"})
check("a session there can't move into a project here",
      call("PATCH", f"/api/sessions/{sid}", {"project": mine["id"]}).get("error") == 400)
here = call("POST", "/api/sessions", {"name": "here shell", "cwd": "/tmp"})
check("a session here can't move into a project there",
      call("PATCH", f"/api/sessions/{here['id']}", {"project": pid}).get("error") == 400)
check("nor a project here inside one there", call("PATCH", f"/api/projects/{mine['id']}", {"parent": pid}).get("error") == 400)
r = call("PATCH", f"/api/sessions/{sid}", {"project": pid})
check("moving within that computer works", r.get("project") == pid, r)
s3 = call("POST", "/api/sessions", {"project": pid, "name": "far second"})
first = next(x for x in state()["sessions"] if x["id"] == sid)["order"]
r = call("PATCH", f"/api/sessions/{s3['id']}", {"order": first - 1})
check("a session there takes an order", r.get("order") == first - 1, r)
x = wait_for("its project lists it first", lambda: next((q for q in state()["projects"] if q["id"] == pid and q["sessions"] == [s3["id"], sid]), None))
check("its project there lists its sessions in that order", bool(x), next((q["sessions"] for q in state()["projects"] if q["id"] == pid), None))
call("DELETE", f"/api/sessions/{s3['id']}")
r = call("PATCH", f"/api/sessions/{sid}", {"color": "#F472B6"})
check("a session there takes a colour", r.get("color") == "#f472b6", r)
check("and refuses one that isn't", call("PATCH", f"/api/sessions/{sid}", {"color": "pink"}).get("error") == 400)
x = wait_for("its colour here", lambda: next((s for s in state()["sessions"] if s["id"] == sid and s.get("color") == "#f472b6"), None))
check("its colour shows here", bool(x))
r = call("PATCH", f"/api/sessions/{sid}", {"full": True})
check("it is kept full screen there", r.get("full") is True, r)
check("full must be true or false", call("PATCH", f"/api/sessions/{sid}", {"full": "yes"}).get("error") == 400)
x = wait_for("full screen here", lambda: next((s for s in state()["sessions"] if s["id"] == sid and s.get("full") is True), None))
check("and it shows here", bool(x))
# -- a file given to a session there: over 1 MB, as aiohttp's own limit is, and kept on that computer
blob = os.urandom(3 << 20)
req = urllib.request.Request(f"{U}/api/sessions/{sid}/files?name=far%20shot.png&type=1", method="POST", data=blob, headers={"Content-Type": "application/octet-stream"})
r = json.load(urllib.request.urlopen(req, timeout=60))
check("a file for a session there is kept there", r["path"].startswith(os.path.join(h["home"], ".mute-far")) and open(r["path"], "rb").read() == blob, r["path"])
time.sleep(0.8)
check("and its path typed there", r["name"] in "".join(call("GET", f"/api/sessions/{sid}/screen")["lines"]).replace(" ", ""))
call("POST", f"/api/sessions/{sid}/send", {"text": "|| true"})  # the line it is on, done with
# Stop goes there too: real hooks put it at work, then end the turn, as Claude's do after Esc.
typed(sid, """for e in UserPromptSubmit Interrupt SessionEnd; do printf '{"hook_event_name":"%s","prompt":"to stop","session_id":"c1"}' $e | mute-hook; sleep 2; done""")
wait_for("at work there", lambda: far_sess(sid)["state"] == "working")
r = call("POST", f"/api/sessions/{sid}/stop")
check("Stop goes there, and sees the turn end", r.get("ok") is True and r.get("stopped") is True, r)
wait_for("a plain shell again", lambda: not far_sess(sid)["agent"])
typed(sid, "true")  # there is no agent here: the Esc waits for bash, which takes it with the next key
log = call("GET", f"/api/projects/{pid}/log")
check("its project log, with sessions as @", isinstance(log, list) and any(e.get("session") == sid for e in log), log[:2])
folders = call("GET", "/api/folders?host=fakebox")
check("its folder suggestions", isinstance(folders, list), folders)
os.makedirs(os.path.join(h["home"], "far-typed-folder"), exist_ok=True)
done = call("GET", "/api/folders?host=fakebox&prefix=~/far-typed")
check("what is typed is completed there, in its home folder", done == ["~/far-typed-folder/"], done)
check("and not here", call("GET", "/api/folders?prefix=~/far-typed") == [])
convos = call("GET", "/api/claude/conversations?host=fakebox")
check("its Claude conversations", isinstance(convos, list), convos)

# -- a worktree there: made and removed by that computer's mute
far_origin, far_repo = os.path.join(h["home"], "far-origin.git"), os.path.join(h["home"], "far-repo")
G = ["-c", "user.name=mute test", "-c", "user.email=test@example.invalid"]
for d in (far_origin, far_repo, far_repo + "-worktrees"):
    shutil.rmtree(d, ignore_errors=True)  # a run before this one's
subprocess.run(["git", "init", "-q", "--bare", "-b", "master", far_origin], check=True)
subprocess.run(["git", "clone", "-q", far_origin, far_repo], check=True, capture_output=True)
subprocess.run(["git", "-C", far_repo, *G, "commit", "-q", "--allow-empty", "-m", "start"], check=True)
subprocess.run(["git", "-C", far_repo, "push", "-q", "origin", "HEAD:master"], check=True, capture_output=True)
rp = call("POST", "/api/projects", {"host": "fakebox", "name": "far repo", "repo": far_repo})
call("POST", f"/api/projects/{rp['id']}/refresh")
wt = call("POST", f"/api/projects/{rp['id']}/worktree", {"branch": "fix/far"})
far_wt = os.path.join(h["home"], "far-repo-worktrees", "fix-far")
check("a worktree there, with its project there", wt.get("id", "").endswith("@fakebox") and wt.get("parent") == rp["id"]
      and wt.get("repo") == far_wt and os.path.isdir(far_wt)
      and os.path.realpath(wt.get("worktree_of") or "/nonexistent") == os.path.realpath(far_repo), wt)
lst = call("GET", f"/api/projects/{rp['id']}/worktrees")
check("the repo's Worktrees list there, its project's id tagged", isinstance(lst, list) and len(lst) == 1
      and lst[0].get("path") == far_wt and lst[0].get("project") == wt.get("id"), lst)
r = call("GET", f"/api/projects/{rp['id']}/worktrees/size?path={far_wt}")
check("its size, measured there", isinstance(r.get("size"), int) and r["size"] > 0, r)
with open(os.path.join(far_wt, "from-there.txt"), "w") as f:
    f.write("hello\nthere\n")
r = call("GET", f"/api/projects/{wt['id']}/changes")
check("what changed in a project there", [(x["path"], x["adds"]) for x in r.get("work", {}).get("files", [])] == [("from-there.txt", 2)], r)
r = call("GET", f"/api/projects/{wt['id']}/changes/diff?path=from-there.txt&scope=work")
check("and a file's diff", "+hello" in r.get("diff", ""), r)
# its files, read there: the tree, one file, its bytes as they are, found by name, named in a terminal
os.makedirs(os.path.join(far_wt, "src"))
with open(os.path.join(far_wt, "src", "far away.py"), "w") as f:
    f.write("print('far')\n")
with open(os.path.join(far_wt, "src", "dot.svg"), "w") as f:
    f.write('<svg xmlns="http://www.w3.org/2000/svg"/>')
r = call("GET", f"/api/projects/{wt['id']}/tree?" + urlencode({"folders": json.dumps(["", "src"])}))
check("a project's files there, several folders at once", r.get("folder") == far_wt
      and [[e["name"] for e in r["dirs"][d]["entries"]] for d in ("", "src")] == [["src", "from-there.txt"], ["dot.svg", "far away.py"]], r)
r = call("GET", f"/api/projects/{wt['id']}/file?" + urlencode({"path": "src/far away.py"}))
check("one of them, read there", r.get("text") == "print('far')\n" and r.get("path") == os.path.join(far_wt, "src", "far away.py"), r)
r = call("GET", f"/api/projects/{wt['id']}/file?path=nowhere.py")
check("one that isn't there", r.get("error") == 404, r)
for path, how, kind in (("src/dot.svg", "to look at", "image/svg+xml"), ("src/far away.py", "to download", "application/octet-stream")):
    with urllib.request.urlopen(f"{U}/api/projects/{wt['id']}/file/raw?" + urlencode({"path": path})) as r:
        got, body = r.headers, r.read()
    check(f"the bytes of {path}, {how}, still boxed in through the relay", body == open(os.path.join(far_wt, path), "rb").read()
          and ("attachment" in (got["Content-Disposition"] or "")) == (how == "to download") and "sandbox" in got["Content-Security-Policy"]
          and got["X-Content-Type-Options"] == "nosniff" and got["Content-Type"].startswith(kind), dict(got))
r = call("GET", f"/api/projects/{wt['id']}/find?q=far%20away")
check("found by name there", "src/far away.py" in json.dumps(r), r)
ws = call("POST", "/api/sessions", {"project": wt["id"]})
r = wait_for("a path named in a terminal there", lambda: (x := call("GET", f"/api/sessions/{ws['id']}/paths?"
             + urlencode({"names": json.dumps(["from-there.txt", "not-there.txt"])}))) and "from-there.txt" in json.dumps(x) and x, timeout=15)
check("only the one that exists", r and "not-there.txt" not in json.dumps(r), r)
call("DELETE", f"/api/sessions/{ws['id']}")
shutil.rmtree(os.path.join(far_wt, "src"))
os.unlink(os.path.join(far_wt, "from-there.txt"))
r = call("DELETE", f"/api/projects/{wt.get('id')}?worktree=1&close=1")
check("and removed there with its project", r.get("id") == wt.get("id") and not os.path.exists(far_wt)
      and r.get("worktree", {}).get("folder") == far_wt, r)
call("DELETE", f"/api/projects/{rp['id']}")
for d in (far_origin, far_repo, far_repo + "-worktrees"):
    shutil.rmtree(d, ignore_errors=True)

# -- reconnecting keeps its sessions
call("POST", "/api/hosts/fakebox/reconnect")
wait_for("it drops", lambda: (x := host("fakebox")) and x["state"] != "online", timeout=10, every=0.1)
wait_for("and comes back", lambda: (x := host("fakebox")) and x["state"] == "online", timeout=60)
check("its sessions are still there after reconnecting", far_sess(sid) and far_sess(s2["id"]))
typed(sid, "echo still-$((3+4))")
check("and still answer", wait_for("still-7", lambda: "still-7" in screen(sid)))

# -- that computer restarts: its sessions die, then its mute a second later; they come back
before = [(x["name"], x["project"]) for x in (far_sess(sid), far_sess(s2["id"]))]
running = lambda what: subprocess.run(["pgrep", "-f", f"{far_dir}/.*{what}"], capture_output=True, text=True).stdout.split()  # noqa: E731
subprocess.run(["pkill", "-TERM", "-f", f"{far_dir}/.*mute-dtach"])
time.sleep(1)
subprocess.run(["pkill", "-TERM", "-f", f"{far_dir}/.*server.py"])
wait_for("it goes offline", lambda: (x := host("fakebox")) and x["state"] != "online", timeout=30, every=0.2)
wait_for("nothing of mute runs there", lambda: not running("mute-dtach") and not running("server.py"), timeout=30)
call("POST", "/api/hosts/fakebox/reconnect")
wait_for("it comes back after the restart", lambda: (x := host("fakebox")) and x["state"] == "online", timeout=90)
back = wait_for("its sessions are back", lambda: (a := far_sess(sid)) and (b := far_sess(s2["id"])) and (a, b), timeout=30)
check("its sessions are back after the restart, under their ids, names and project",
      back and [(x["name"], x["project"]) for x in back] == before and back[1]["project"] == sub["id"], (before, back))
typed(sid, "echo back-$((5+6))")
check("and they answer", wait_for("back-11", lambda: "back-11" in screen(sid)))

# -- removing it
r = call("DELETE", "/api/hosts/fakebox")
check("removing it", r.get("name") == "fakebox" and not r.get("problem"), r)
check("its sessions and projects are gone from here", not any(x["id"].endswith("@fakebox") for x in state()["sessions"] + state()["projects"]))
check("its folder there is deleted", not os.path.exists(far_dir))
left = subprocess.run(["pgrep", "-f", far_dir + "/"], capture_output=True, text=True).stdout.split()
check("nothing of it runs there any more", not left, left)
check("its notes are read", all(n["read"] for n in state()["notes"] if n.get("host") == "fakebox"))

call("DELETE", f"/api/sessions/{here['id']}")
call("DELETE", f"/api/projects/{mine['id']}")
print("FAILED: " + ", ".join(failed) if failed else "ALL OK")
sys.exit(1 if failed else 0)
