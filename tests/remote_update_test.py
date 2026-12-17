"""Another computer follows this one's Claude and uv as they update, without restarting anything
there: a new Claude is installed beside the old and `claude` points to it, so the next Claude
started there (in any shell, old ones included) is the new one, while those running keep theirs.

    uv run --no-project --with aiohttp python -I tests/remote_update_test.py

Runs its own throwaway mute on port 7718 (its own state and config in /tmp; never 1984), with
tests/fake/ssh (the other computer is a folder of the test), a fake `claude` here whose version
the test changes, and a fake Claude download server, so nothing is fetched from Anthropic.
- Claude 1.0.0 here: installed there, and `claude` there is 1.0.0;
- 1.0.1 here: within a ping, 1.0.1 there, in the same shell, mute there not restarted, a Claude
  still running on 1.0.0 kept; 1.0.2: 1.0.0 is removed, the running one goes on;
- a version that isn't one is refused there;
- uv there older than here: replaced on the next connection, mute there not restarted.
"""
import asyncio
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

import aiohttp

PORT = 7718
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import ROOT, call, screen  # noqa: E402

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


def until(label, pred, timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = pred()
        if got:
            return got
        time.sleep(0.5)
    check(label, False, "timed out")
    return None


def far_claude(version):
    """The Claude the fake download server hands out: says its version, or holds (a Claude running)."""
    return ("#!/bin/sh\n"
            f'case " $* " in *" --version "*) echo "{version} (Claude Code)"; exit 0;; esac\n'
            f'echo "fake claude {version} holding"\nwhile :; do sleep 1; done\n').encode()


class Downloads(http.server.BaseHTTPRequestHandler):
    """downloads.claude.ai's layout: <version>/manifest.json and <version>/<platform>/claude."""
    asked: list[str] = []

    def do_GET(self):
        m = re.fullmatch(r"/([0-9]+\.[0-9]+\.[0-9]+)/(manifest\.json|([a-z0-9-]+)/claude)", self.path)
        if not m:
            self.send_error(404)
            return
        body = far_claude(m.group(1))
        if m.group(2) == "manifest.json":
            entry = {"checksum": hashlib.sha256(body).hexdigest(), "size": len(body)}
            body = json.dumps({"version": m.group(1), "platforms": {p: entry for p in (
                "linux-x64", "linux-arm64", "linux-x64-musl", "linux-arm64-musl", "darwin-x64", "darwin-arm64")}}).encode()
        Downloads.asked.append(self.path)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if up():
    sys.exit(f"something already listens on {PORT}")
tmp = Path(tempfile.mkdtemp(prefix="mute-up.", dir="/tmp"))  # short: sockets live in it
here_bin, state, cfg = tmp / "here-bin", tmp / "state", tmp / "config.toml"
here_bin.mkdir()
far = tmp / "far" / ".mute-up"
link = far / "claude-bin" / "bin" / "claude"


def here_claude(version):
    """This computer's `claude`: a new file each time, as an update gives (mute notices its mtime)."""
    path = here_bin / "claude"
    new = path.with_name("claude.new")
    new.write_text(f'#!/bin/sh\necho "{version} (Claude Code)"\n')
    new.chmod(0o755)
    new.replace(path)


downloads = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Downloads)
threading.Thread(target=downloads.serve_forever, daemon=True).start()
cfg.write_text(f'''[ntfy]
push_cmd = ""
[remote]
ssh = "{ROOT}/tests/fake/ssh"
dir = ".mute-up"
python = "managed"
claude_token_file = ""
claude_downloads = "http://127.0.0.1:{downloads.server_address[1]}"
''')
here_claude("1.0.0")
proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(state), "--config", str(cfg),
                         "--log", str(tmp / "mute.log")],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
                        env={**os.environ, "PATH": f"{here_bin}:{os.environ['PATH']}", "FAKE_SSH_HOME": str(tmp / "far")})


def host():
    return next((h for h in call("GET", "/api/state")["hosts"] if h["name"] == "fakebox"), None)


def far_pid():
    return (far / "state" / "server.pid").read_text().strip()


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False


def versions():
    return sorted(p.name for p in (far / "claude-bin").iterdir())


added = False
try:
    if not until("mute starts", up):
        sys.exit(1)
    call("POST", "/api/hosts", {"ssh": "fakebox"})
    added = True
    h = until("the computer comes online, Claude ready there",
              lambda: (x := host()) and x["state"] == "online" and x.get("claude", {}).get("state") == "ready" and x, timeout=240)
    if not h:
        print(host())
        sys.exit(1)
    check("Claude 1.0.0 is installed there, and `claude` there is it",
          os.readlink(link) == "../1.0.0/claude" and versions() == ["1.0.0", "bin"], (os.readlink(link), versions()))
    sid = call("POST", "/api/sessions", {"host": "fakebox", "name": "far shell"})["id"]
    held = call("POST", "/api/sessions", {"host": "fakebox", "name": "far claude"})["id"]
    time.sleep(1)
    call("POST", f"/api/sessions/{sid}/send", {"text": "claude --version"})
    check("a shell there runs 1.0.0", until("its answer", lambda: "1.0.0 (Claude Code)" in screen(sid)), screen(sid))
    call("POST", f"/api/sessions/{held}/send", {"text": "claude"})
    until("a Claude running there", lambda: "fake claude 1.0.0 holding" in screen(held))
    running = subprocess.run(["pgrep", "-f", f"{far}/claude-bin/bin/claude"], capture_output=True, text=True).stdout.split()
    check("one Claude runs there", len(running) == 1, running)
    pid = far_pid()

    # Claude updates here: within a ping, there too.
    here_claude("1.0.1")
    t0 = time.time()
    got = until("1.0.1 there", lambda: os.path.islink(link) and os.readlink(link) == "../1.0.1/claude", timeout=60)
    check(f"Claude 1.0.1 here: there too, in {time.time() - t0:.0f} s", bool(got), os.readlink(link))
    check("the one before stays, for the Claude running on it", versions() == ["1.0.0", "1.0.1", "bin"], versions())
    check("the computer's line says so", until("its line", lambda: host().get("claude", {}).get("detail") == "Claude 1.0.1"), host().get("claude"))
    call("POST", f"/api/sessions/{sid}/send", {"text": "clear; claude --version"})
    check("the same shell runs 1.0.1 now", until("its answer", lambda: "1.0.1 (Claude Code)" in screen(sid)), screen(sid))
    check("the Claude that was running goes on", all(alive(p) for p in running), running)
    check("mute there was not restarted", far_pid() == pid and alive(pid), (pid, far_pid()))

    here_claude("1.0.2")
    until("1.0.2 there", lambda: os.path.islink(link) and os.readlink(link) == "../1.0.2/claude", timeout=60)
    check("Claude 1.0.2: 1.0.0 is removed, 1.0.1 kept", versions() == ["1.0.1", "1.0.2", "bin"], versions())
    check("the Claude running on 1.0.0 still goes on", all(alive(p) for p in running), running)
    check("each version was downloaded once", sorted(a for a in Downloads.asked if a.endswith("manifest.json"))
          == ["/1.0.0/manifest.json", "/1.0.1/manifest.json", "/1.0.2/manifest.json"], Downloads.asked)

    async def refused():
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=str(far / "state" / "mute.sock"))) as http:
            out = []
            for bad in ("../../x", "1.0", "1.0.0/../../x", ""):
                async with http.post("http://localhost/api/remote/claude", json={"version": bad}) as r:
                    out.append(r.status)
            return out
    got = asyncio.run(refused())
    check("mute there refuses a version that isn't one", got == [400, 400, 400, 400], got)
    check("and keeps the one it has", os.readlink(link) == "../1.0.2/claude", os.readlink(link))

    # uv there older than here: replaced at the next connection, mute there left running.
    real_uv = Path(shutil.which("uv")).resolve()
    (far / "tools" / "uv.real").write_bytes(real_uv.read_bytes())
    (far / "tools" / "uv.real").chmod(0o755)
    old = far / "tools" / "uv.old"
    old.write_text(f'#!/bin/sh\n[ "$1" = --version ] && {{ echo "uv 0.0.1 (fake)"; exit 0; }}\nexec "{far}/tools/uv.real" "$@"\n')
    old.chmod(0o755)
    old.replace(far / "tools" / "uv")
    call("POST", "/api/hosts/fakebox/reconnect")
    time.sleep(2)
    until("online again", lambda: (x := host()) and x["state"] == "online")
    check("uv there is replaced by this one", (far / "tools" / "uv").read_bytes() == real_uv.read_bytes())
    check("mute there was not restarted for it", far_pid() == pid and alive(pid), (pid, far_pid()))
    log = (tmp / "mute.log").read_text()
    check("the log says so", "uv " in log and "(was 0.0.1)" in log, [x for x in log.splitlines() if "uv " in x][-3:])
    check("its sessions are still there", {sid, held} <= {s["id"] for s in call("GET", "/api/state")["sessions"]})
finally:
    if added:
        call("DELETE", "/api/hosts/fakebox")  # closes its sessions, stops mute there, deletes its folder
    proc.terminate()
    try:
        proc.wait(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
    downloads.shutdown()
    left = subprocess.run(["pgrep", "-f", str(tmp)], capture_output=True, text=True).stdout.split()
    check("nothing of the test is left running", not left, left)
    shutil.rmtree(tmp, ignore_errors=True)

print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
