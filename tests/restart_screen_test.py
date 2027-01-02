"""A terminal open after mute restarts shows its screen at once, without typing Ctrl+L or Enter.

    uv run --no-project --with aiohttp python -I tests/restart_screen_test.py [claude]

Runs its own throwaway mute on port 7720 (its own state and config in /tmp; never 1984), and
restarts it while its sessions go on under dtach:
- a shell's recent output is replayed, though the mute that read it is gone (state/replay);
- a program that, like Node and so Claude Code, redraws only when the size really changes, is
  made to draw again: before, dtach's redraw was a SIGWINCH at the same size, and a terminal
  opened after a restart stayed blank until something was typed;
- the size it ends with is the one it had;
- what was written at another width is still replayed at that width (`?sizes=1`, as the page asks),
  also when a mute from before kept it, without its sizes: they are read off what Claude drew;
- a session with no name of its own keeps its terminal's title, which a program sends again only when
  it changes; one that a mute from before restarted without it gets it back from what was replayed;
- with `claude`, a real Claude Code (nothing is sent to it) is drawn again too.
"""
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import aiohttp

PORT = 7720
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, str(Path(__file__).parent))
from common import ROOT, call, screen  # noqa: E402

fails = 0

# Like a Node program: SIGWINCH is only a resize when the size differs from the last one read.
PROBE = r'''
import fcntl, signal, struct, sys, termios, time
def size():
    return struct.unpack("HHHH", fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8))[:2]
last, n = size(), 0
def draw():
    global n
    n += 1
    sys.stdout.write(f"\x1b[2J\x1b[HPROBE DRAWN {n} AT {last[0]}x{last[1]}\r\n")
    sys.stdout.flush()
def winch(*_):
    global last
    if size() != last:
        last = size()
        draw()
signal.signal(signal.SIGWINCH, winch)
draw()
while True:
    time.sleep(1)
'''

# Draws as Claude Code does after a new size: every row erased, then a box between two rules.
BOX = r'''
import os, signal, time
def draw(*_):
    cols, rows = os.get_terminal_size()
    rule = "\x1b[38;2;136;136;136m" + "\u2500" * cols + "\x1b[39m\r\r\n"
    os.write(1, ("\x1b[2D\x1b[3B\x1b[H" + "\x1b[1B".join(["\x1b[2K"] * rows) + f"\x1b[HBOX {cols}x{rows}\r\r\n{rule}> \r\r\n{rule}").encode())
signal.signal(signal.SIGWINCH, draw)
draw()
while True:
    time.sleep(1)
'''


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


def start():
    proc = subprocess.Popen([str(ROOT / "server.py"), "--port", str(PORT), "--state", str(state), "--config", str(cfg),
                             "--log", str(tmp / "mute.log")],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(120):
        if up():
            return proc
        time.sleep(0.5)
    sys.exit("mute did not start; see " + str(tmp / "mute.log"))


def stop(proc):
    proc.terminate()  # uv, which passes it on to server.py
    proc.wait(timeout=30)
    for _ in range(40):
        if not up():
            return
        time.sleep(0.25)


def until(pred, timeout=30):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if got := pred():
            return got
        time.sleep(0.5)
    return None


async def parts(sid, resize=None):
    """The replay as the page asks for it: [cols, rows, what was written at that size], until "live".
    With `resize`, that size is asked for, and what comes in the second after is the last part."""
    out = []
    async with aiohttp.ClientSession() as http, http.ws_connect(f"http://127.0.0.1:{PORT}/ws/term/{sid}?sizes=1") as ws:
        async def read(seconds):
            while True:
                try:
                    msg = await ws.receive(timeout=seconds)
                except asyncio.TimeoutError:
                    return
                if msg.type == aiohttp.WSMsgType.BINARY:
                    out[-1][2] += msg.data.decode("utf-8", "replace")
                elif (m := json.loads(msg.data))["type"] == "live":
                    return
                else:
                    out.append([m["cols"], m["rows"], ""])
        await read(5)
        if resize:
            await ws.send_str(json.dumps({"type": "resize", "cols": resize[0], "rows": resize[1]}))
            await read(1)
    return out


async def watch(sid, seconds):
    """What a page opening the terminal now gets: the replay, then what comes in `seconds`."""
    out = bytearray()
    async with aiohttp.ClientSession() as http, http.ws_connect(f"http://127.0.0.1:{PORT}/ws/term/{sid}") as ws:
        t0 = time.monotonic()
        while (left := seconds - (time.monotonic() - t0)) > 0:
            try:
                msg = await ws.receive(timeout=left)
            except asyncio.TimeoutError:
                break
            if msg.type != aiohttp.WSMsgType.BINARY:
                break
            out += msg.data
    return out.decode("utf-8", "replace")


if up():
    sys.exit(f"something already listens on {PORT}")
real_claude = "claude" in sys.argv[1:]
tmp = Path(tempfile.mkdtemp(prefix="mute-rs.", dir="/tmp"))  # short: dtach sockets live in it
state, cfg = tmp / "state", tmp / "config.toml"
cfg.write_text("")
(tmp / "probe.py").write_text(PROBE)
(tmp / "box.py").write_text(BOX)
sids = []
proc = start()
try:
    shell = call("POST", "/api/sessions", {"name": "shell", "cwd": str(tmp)})["id"]
    probe = call("POST", "/api/sessions", {"name": "probe", "cwd": str(tmp), "command": f"python3 {tmp / 'probe.py'}"})["id"]
    box = call("POST", "/api/sessions", {"name": "box", "cwd": str(tmp), "command": f"python3 {tmp / 'box.py'}"})["id"]
    titled, lost, plain = (call("POST", "/api/sessions", {"cwd": str(tmp), "command": f"printf '\\033]0;First\\007\\033]2;{t}\\007'; sleep 600"})["id"]
                           for t in ("✳ UI tweaks", "✳ 2 weeks plan", "Thanks for flying Vim"))
    sids += [shell, probe, box, titled, lost, plain]
    if real_claude:
        # In the repo, which Claude already trusts (a new folder stops it at its trust prompt).
        claude = call("POST", "/api/sessions", {"name": "claude", "cwd": str(ROOT / "tests"),
                                                "command": "claude --model haiku --setting-sources project,local"})["id"]
        sids.append(claude)
    time.sleep(1)
    call("POST", f"/api/sessions/{shell}/send", {"text": "echo BEFORE-$((6*7))"})
    check("the shell answers", bool(until(lambda: "BEFORE-42" in screen(shell))), screen(shell))
    check("the probe draws", bool(until(lambda: "PROBE DRAWN 1" in screen(probe))), screen(probe))
    asyncio.run(parts(shell, (133, 45)))
    call("POST", f"/api/sessions/{shell}/send", {"text": "echo WIDE-$((6*7))"})
    until(lambda: "WIDE-42" in screen(shell))
    asyncio.run(parts(shell, (56, 38)))
    call("POST", f"/api/sessions/{shell}/send", {"text": "echo NARROW-$((6*7))"})
    until(lambda: "NARROW-42" in screen(shell))

    def at(got, word):
        return [x[:2] for x in got if word in x[2]]
    sizes = asyncio.run(parts(shell))
    check("each part of the replay comes after its size", at(sizes, "WIDE-42") == [[133, 45]] and at(sizes, "NARROW-42") == [[56, 38]], sizes)
    if real_claude:
        check("Claude draws its prompt", bool(until(lambda: "? for shortcuts" in screen(claude) or "❯" in screen(claude), 60)),
              screen(claude))
    until(lambda: "BOX" in screen(box))
    for size in ((133, 45), (56, 38), (150, 40)):
        asyncio.run(parts(box, size))
    said = [x[:2] for x in asyncio.run(parts(box))]
    check("a box drawn at three sizes", said[-3:] == [[133, 45], [56, 38], [150, 40]], said)
    rows = json.loads((state / "sessions.json").read_text())[probe]["size"][1]

    def labels():
        return {s["id"]: s["label"] for s in call("GET", "/api/state")["sessions"]}
    want = {titled: "✳ UI tweaks", lost: "✳ 2 weeks plan", plain: "Thanks for flying Vim"}
    check("without a name, a session has its terminal's title", bool(until(lambda: want.items() <= labels().items())), labels())

    stop(proc)
    kept = {sid: (state / "replay" / f"{sid}.bin").read_bytes().partition(b"\n")[2] if (state / "replay" / f"{sid}.bin").is_file() else b""
            for sid in sids}
    check("its screen is kept while mute is down", (state / "replay" / f"{shell}.bin").is_file()
          and b"BEFORE-42" in (state / "replay" / f"{shell}.bin").read_bytes())
    check("only by its owner", (state / "replay" / f"{shell}.bin").is_file()
          and (state / "replay" / f"{shell}.bin").stat().st_mode & 0o077 == 0)
    old = state / "replay" / f"{box}.bin"
    old.write_bytes(old.read_bytes().partition(b"\n")[2])  # as a mute from before leaves it
    metas = json.loads((state / "sessions.json").read_text())
    for sid, agent in ((lost, "claude"), (plain, "")):  # as a mute from before 2027-01-02 leaves them
        metas[sid].pop("title", None)
        metas[sid]["agent"] = agent
    (state / "sessions.json").write_text(json.dumps(metas))
    proc = start()

    got = labels()
    check("its title is kept through a restart", got[titled] == "✳ UI tweaks", got)
    check("an agent's lost by a mute from before comes back from its screen", got[lost] == "✳ 2 weeks plan", got)
    check("…a shell's doesn't: what an old program left there names nothing", got[plain] == tmp.name, got)
    check("one with a name keeps that", got[shell] == "shell", got)

    guessed = [x for x in asyncio.run(parts(box)) if "BOX" in x[2]]
    check("kept without its sizes, they are read off what it drew", [x[:2] for x in guessed][-3:] == [[133, 45], [56, 38], [150, 40]]
          and all(f"BOX {c}x{r}" in text for c, r, text in guessed[-3:]), guessed)
    again = asyncio.run(parts(shell))
    check("…and after the restart too", at(again, "WIDE-42") == [[133, 45]] and at(again, "NARROW-42") == [[56, 38]], again)
    got = asyncio.run(watch(shell, 2))
    check("after the restart, a shell's terminal shows what it showed", "BEFORE-42" in got, repr(got[-300:]))
    check("the kept screen is used once", not (state / "replay" / f"{shell}.bin").exists())
    got = asyncio.run(watch(probe, 3))
    check("a program that redraws only on a new size is drawn again", "PROBE DRAWN" in got and
          any(f"PROBE DRAWN {n}" in got for n in (2, 3)), repr(got[-300:]))
    check("at the size it had", f"AT {rows}x" in got.rsplit("PROBE DRAWN", 1)[-1], repr(got[-120:]))
    if real_claude:
        got = asyncio.run(watch(claude, 4)).encode()
        # Only what came after the kept screen: the replay alone has the prompt too.
        new = got[len(kept[claude]):].decode("utf-8", "replace") if got.startswith(kept[claude]) else ""
        check("a real Claude is drawn again", "? for shortcuts" in new or "❯" in new, repr(new[-300:]) or "nothing new")
finally:
    for s in sids:
        call("DELETE", f"/api/sessions/{s}")
    stop(proc)
print("ALL OK" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
