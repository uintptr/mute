"""A real Claude Code (Haiku) in a container of the default image.

    uv run --no-project --with aiohttp python -I tests/container_live.py [image]

Its own throwaway mute on port 7724 (tests/dockbox.py), with this computer's Claude and its login
token ([remote] claude_token_file's default place). Claude is told to commit a file, asks, is allowed
from the API, and the commit is brought to the repo here; the container stopped and started, its
conversation is carried on. Costs two Haiku calls; downloads the image the first time (950 MB).
"""
import asyncio
import json
import shutil
import sys
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dockbox import PORT, Box, call, git, host, online, until  # noqa: E402

token = Path("~/.config/mute/claude-token").expanduser()
real = Path(shutil.which("claude") or Path("~/.local/bin/claude").expanduser()).resolve()
if not token.exists() or not real.exists():
    sys.exit("needs Claude Code here, and a `claude setup-token` token in ~/.config/mute/claude-token")
image = sys.argv[1] if len(sys.argv) > 1 else "mcr.microsoft.com/devcontainers/base:debian"
failed = []


def check(what, ok, info=""):
    print(f"{'ok  ' if ok else 'FAIL'} {what}{f'  ({info})' if info != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(what)
    return ok


def claude(name="live"):
    return next((s for s in call("GET", "/api/state")["sessions"] if s.get("host") == name), None)


def screen(sid):
    return "\n".join(x for x in call("GET", f"/api/sessions/{sid}/screen")["lines"] if x.strip())


async def press(sid, keys):
    async with aiohttp.ClientSession() as http, http.ws_connect(f"http://127.0.0.1:{PORT}/ws/term/{sid}") as ws:
        await ws.receive(timeout=10)
        await ws.send_bytes(keys)
        await asyncio.sleep(1)


box = Box()
try:
    exe = box.home / ".local/bin/claude"
    exe.unlink()
    exe.symlink_to(real)
    (box.home / ".claude.json").write_text('{"hasCompletedOnboarding": true, "theme": "dark"}')
    (box.home / ".claude").mkdir()
    (box.home / ".claude/settings.json").write_text('{"model": "haiku", "permissions": {"defaultMode": "default"}}')
    config = box.tmp / "config.toml"
    config.write_text(config.read_text().replace(f"{box.tmp}/token", str(token)))
    box.start()
    pid = call("POST", "/api/projects", {"name": "Live", "repo": str(box.repo("live"))})["id"]
    t0 = time.time()
    call("POST", "/api/containers", {"project": pid, "name": "live", "image": image, "start": "claude"})
    if not check("it comes up", online("live", 600), host("live")):
        sys.exit(1)
    s = until(lambda: (x := claude()) and x["agent"] == "claude" and x, 60)
    if not check(f"Claude runs in it ({time.time() - t0:.1f} s after New container)", s, claude()):
        sys.exit(1)
    sid = s["id"]
    store = next((box.state / "claude").glob("*/*/claude"))
    print(f"     Claude's binary: {store.stat().st_size >> 20} MB, {'a link to' if store.samefile(real) else 'a copy of'} this computer's")
    if until(lambda: "Trust this folder?" in screen(sid), 20):
        check("a folder not trusted here: Claude asks", True)
        asyncio.run(press(sid, b"\x1b[B"))
        asyncio.run(press(sid, b"\r"))
    else:
        check("a folder not trusted here: Claude asks", False, screen(sid)[-400:])
        sys.exit(1)
    if not check("logged in, at its prompt", until(lambda: claude()["hooks"] and "Not logged in" not in screen(sid), 40), screen(sid)[-600:]):
        sys.exit(1)
    if until(lambda: "Make auto mode your default" in screen(sid), 8):  # offered once to an account that has it
        asyncio.run(press(sid, b"\x1b"))
    call("POST", f"/api/sessions/{sid}/send", {"text": "Run this bash command and nothing else: uname -n > made-by-claude.txt && git add made-by-claude.txt && git commit -qm made"})
    s = until(lambda: (x := claude())["bucket"] == "needs" and x, 90)
    if not check("it asks before running a command, and mute knows", s and s["need"]["kind"] == "permission", (claude()["state"], screen(sid)[-600:])):
        sys.exit(1)
    time.sleep(1)
    r = call("POST", f"/api/sessions/{sid}/answer", {"action": "allow"})
    check("allowed from the API, its turn ends", until(lambda: claude()["state"] == "done", 90), (r, claude()["state"], screen(sid)[-600:]))
    r = call("POST", "/api/hosts/live/commits")
    check("its commit is brought here", [(b["to"], b["commits"]) for b in r.get("brought", [])] == [("main-live", 1)] and git(box.home / "src/live", "show", "main-live:made-by-claude.txt") == "live", r)
    talk = claude()["claude_id"] if "claude_id" in claude() else ""
    state = box.home / ".claude.json"
    state.write_text(json.dumps({**json.loads(state.read_text()), "bypassPermissionsModeAccepted": True, "projects": {str(box.home / "src"): {"hasTrustDialogAccepted": True}}}))
    pid = call("POST", "/api/projects", {"name": "Known", "repo": str(box.repo("known"))})["id"]
    call("POST", "/api/containers", {"project": pid, "name": "known", "image": image, "start": "claude", "bypass": True})
    s = online("known", 60) and until(lambda: claude("known") and claude("known")["hooks"] and claude("known"), 40)
    check("a folder trusted here: Claude is at its prompt there at once", s and "Trust this folder?" not in screen(s["id"]), claude("known") and screen(claude("known")["id"])[-400:])
    check("Let Claude work there without asking: it does", s and until(lambda: "bypass permissions on" in screen(s["id"]), 10), s and screen(s["id"])[-300:])
    call("DELETE", "/api/hosts/known")
    call("POST", "/api/hosts/live/power", {"on": False})
    check("stopped", until(lambda: host("live")["state"] == "stopped", 20))
    call("POST", "/api/hosts/live/power", {"on": True})
    check("started: Claude is back in its conversation", online("live", 60) and until(lambda: claude() and claude()["agent"] == "claude" and "made-by-claude.txt" in screen(sid), 40), (talk, claude() and screen(sid)[-600:]))
finally:
    if host("live"):
        call("DELETE", "/api/hosts/live")
    box.finish()
print(f"{len(failed)} failed: {failed}" if failed else "ALL OK")
sys.exit(bool(failed))
