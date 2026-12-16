"""Other computers on a real Linux, through a real ssh: tests/linux-box's container (Debian 13
with no curl, no python3 and no ps/pkill/pgrep), against a throwaway mute on 7710.

    tests/linux-box up                     # prints <folder>
    ./server.py --port 7710 --state <folder>/state --config <folder>/config.toml &
    uv run --no-project --with aiohttp python -I tests/remote_linux.py
    tests/linux-box down                   # after closing that mute

- mute, uv (Linux's, downloaded and checked) and uv's own Python go into a private folder;
- Claude is downloaded for Linux, checked against the manifest, and runs with our settings;
  our preferences (theme, onboarding done) go into its state file, our machine's ids do not;
  the token reaches its sessions, and `claude` there starts without the first-run wizard;
- mute's commands and Claude are on PATH after Debian's /etc/profile resets it;
- the terminal (mute-dtach) through the controller, a resize, hooks and mute-notify/mute-state
  on mute's Python (no curl there), the foreground program and closing a session from /proc;
- reconnecting keeps its sessions; removing it deletes the folder and leaves nothing running.
"""
import asyncio
import json
import os
import subprocess
import sys
import time

import aiohttp

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import U, call  # noqa: E402

failed = []
DIR = "/home/muter/.mute-remote-test"


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra and not ok else ''}", flush=True)
    if not ok:
        failed.append(label)


def far(cmd):
    """A shell command in the container, as muter."""
    r = subprocess.run(["docker", "exec", "-u", "muter", "mute-linux-box", "sh", "-c", cmd], capture_output=True, text=True)
    return r.stdout


def far_procs():
    """Processes there whose command line mentions the folder, from /proc (no ps there)."""
    # The folder is put together at run time, so this scan's own command line does not match it.
    out = far(f'd="{DIR[:10]}""{DIR[10:]}/"; for p in /proc/[0-9]*; do a=$(tr "\\000" " " < "$p/cmdline" 2>/dev/null); case "$a" in *"$d"*) echo "${{p#/proc/}} $a";; esac; done')
    return [line for line in out.splitlines() if line.strip()]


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


assert not state()["hosts"], "start from a fresh mute"

h = call("POST", "/api/hosts", {"ssh": "lx"})
check("named after its ssh host", h.get("name") == "lx", h)
t0 = time.time()
last = ""


def online():
    global last
    x = host("lx")
    line = f"{x['state']}: {x['detail']}" if x else "?"
    if line != last:
        print(f"     {time.time() - t0:5.1f} s  {line}", flush=True)
        last = line
    return x and x["state"] == "online" and x


h = wait_for("it comes online", online, timeout=600, every=1)
if not h:
    sys.exit(1)
print(f"     online after {time.time() - t0:.1f} s: {h['system']}, home {h['home']}")
check("its folder is there, private", far(f'stat -c %a {DIR}').strip() == "700", far(f"stat -c %a {DIR}"))
check("uv's own Python, not the computer's (it has none)", far(f'ls {DIR}/python').strip() != "", far(f"ls {DIR}"))


def claude_ready():
    x = host("lx")
    c = (x or {}).get("claude") or {}
    line = f"claude {c.get('state')}: {c.get('detail')}"
    global last
    if line != last:
        print(f"     {time.time() - t0:5.1f} s  {line}", flush=True)
        last = line
    return c.get("state") in ("ready", "error") and c


c = wait_for("Claude is installed there", claude_ready, timeout=600, every=1)
check("Claude downloaded and checked", c and c.get("state") == "ready", c)
check("claude is among its agents", "claude" in (host("lx") or {}).get("agents", []), host("lx"))

s = call("POST", "/api/sessions", {"host": "lx", "name": "linux shell"})
sid = s.get("id", "")
check("a session there", sid.endswith("@lx") and s.get("cwd") == "/home/muter", s)
time.sleep(1.5)
typed(sid, "echo lx-$((6*7)) $MUTE_SESSION; command -v ps curl python3 || echo none-of-them")
check("typing reaches it, and its screen comes back", wait_for("lx-42", lambda: "lx-42 " in screen(sid)))
check("$MUTE_SESSION is its own id", f"lx-42 {sid.split('@')[0]}" in screen(sid), screen(sid)[-300:])
check("no ps, curl or python3 there", "none-of-them" in screen(sid), screen(sid)[-300:])
typed(sid, "echo PATH=$PATH; type mute-notify claude")
check("mute's commands are on PATH after /etc/profile", wait_for("mute-notify on PATH", lambda: "mute-notify is /home/muter/" in screen(sid), timeout=10), screen(sid)[-400:])
typed(sid, "clear; claude --version; echo CLAUDE_CONFIG_DIR=$CLAUDE_CONFIG_DIR")
check("claude runs there", wait_for("its version", lambda: "(Claude Code)" in screen(sid), timeout=60), screen(sid)[-400:])
check("with our settings folder", f"CLAUDE_CONFIG_DIR={DIR}/claude" in screen(sid), screen(sid)[-300:])
check("our CLAUDE.md is there", far(f"test -f {DIR}/claude/CLAUDE.md && echo yes").strip() == "yes")

here = json.load(open(os.path.expanduser("~/.claude.json")))  # this side's Claude state (the Mac's)
there = json.loads(far(f"cat {DIR}/claude/.claude.json") or "{}")
check("Claude's onboarding counts as done there", there.get("hasCompletedOnboarding") is True, sorted(there))
check("with our theme", there.get("theme") == here.get("theme"), (there.get("theme"), here.get("theme")))
mine = [k for k in ("machineID", "userID", "anonymousId", "oauthAccount", "projects") if k in here and there.get(k) == here[k]]
check("but none of this machine's ids, account or projects", not mine, mine)
typed(sid, "clear; echo TOKEN-LEN=${#CLAUDE_CODE_OAUTH_TOKEN}")
check("the token reaches its sessions", wait_for("token", lambda: "TOKEN-LEN=44" in screen(sid), timeout=10), screen(sid)[-200:])
c = call("POST", "/api/sessions", {"host": "lx", "name": "claude there"})  # its own session, closed after
time.sleep(1.5)
typed(c["id"], "claude")
time.sleep(12)
first = screen(c["id"])
call("DELETE", f"/api/sessions/{c['id']}")
print("     claude's first screen there: " + " | ".join(line.strip() for line in first.splitlines() if line.strip())[:600])
check("claude starts without the first-run wizard", "Choose the text style" not in first and "Let's get started" not in first)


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
check("its terminal, through the controller (mute-dtach on Linux)", b"through-the-2-tunnels" in out, out[-200:])
check("a resize reaches it", b"30 100" in out, out[-200:])

typed(sid, """printf '{"hook_event_name":"UserPromptSubmit","prompt":"linux work","session_id":"c1"}' | mute-hook""")
check("a hook from there (no curl: mute's Python)", wait_for("its prompt", lambda: (x := far_sess(sid)) and x["last_prompt"] == "linux work"))
wait_for("it settles", lambda: (x := far_sess(sid)) and x["state"] != "working")
typed(sid, 'mute-notify "built on linux" -t "Linux note"')
n = wait_for("its note in the bell here", lambda: next((n for n in state()["notes"] if n["title"] == "Linux note"), None))
check("mute-notify (uv's Python) reaches the bell here", n and n["session"] == sid and n.get("host") == "lx", n)
typed(sid, 'mute-state waiting "a linux CI run"')
check("mute-state from there", wait_for("waiting", lambda: (x := far_sess(sid)) and x["bucket"] == "waiting"))

# the foreground program, read from /proc
typed(sid, "sleep 300")
check("its foreground program, without ps", wait_for("sleep", lambda: (x := far_sess(sid)) and (x.get("fg") or "") == "sleep", timeout=20),
      {k: v for k, v in (far_sess(sid) or {}).items() if k in ("fg", "state", "agent")})

s2 = call("POST", "/api/sessions", {"host": "lx", "name": "closing"})
time.sleep(1.5)
typed(s2["id"], "sleep 600")
time.sleep(2)
before = [p for p in far_procs() if "sleep 600" in p or s2["id"].split("@")[0] in p]
r = call("DELETE", f"/api/sessions/{s2['id']}")
time.sleep(2)
after = [p for p in far_procs() if "sleep 600" in p or s2["id"].split("@")[0] in p]
check("closing a session there kills it, without pkill", before and not after, f"before {before} after {after}")

# A token made after mute started there reaches the shells opened after the next connection.
with open("/tmp/mute-linux-box.dir") as f:
    box = f.read().strip()
with open(f"{box}/claude-token", "w") as f:
    f.write("sk-ant-oat01-a-second-fake-one\n")
call("POST", "/api/hosts/lx/reconnect")
wait_for("it drops", lambda: (x := host("lx")) and x["state"] != "online", timeout=10, every=0.1)
wait_for("and comes back", lambda: (x := host("lx")) and x["state"] == "online", timeout=90)
check("its session is still there after reconnecting", far_sess(sid))
s4 = call("POST", "/api/sessions", {"host": "lx", "name": "new token"})
time.sleep(1.5)
typed(s4["id"], "echo TOKEN-LEN=${#CLAUDE_CODE_OAUTH_TOKEN}")
check("a new token reaches new shells without restarting mute there", wait_for("new token", lambda: "TOKEN-LEN=30" in screen(s4["id"]), timeout=10),
      screen(s4["id"])[-200:])
call("DELETE", f"/api/sessions/{s4['id']}")
typed(sid, "\x03")
time.sleep(0.5)
typed(sid, "echo still-$((3+4))")
check("and still answers", wait_for("still-7", lambda: "still-7" in screen(sid)))

r = call("DELETE", "/api/hosts/lx")
check("removing it", r.get("name") == "lx" and not r.get("problem"), r)
check("its folder there is deleted", far(f"test -e {DIR} && echo there || echo gone").strip() == "gone")
time.sleep(1)
left = far_procs()
check("nothing of it runs there any more (found from /proc)", not left, left)
print("FAILED: " + ", ".join(failed) if failed else "ALL OK")
sys.exit(1 if failed else 0)
