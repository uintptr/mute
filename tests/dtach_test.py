#!/usr/bin/env python3
"""bin/mute-dtach: what is typed before its client is ready still reaches the session, and clients
that come and go while the program writes don't end it.

    python3 tests/dtach_test.py [another mute-dtach]

No mute needed. mute types a new session's command as soon as its shell is at its prompt, which
can be before the client that carries it there has started; and it connects for a moment to see
whether a session is alive, as its shell writes its first prompt.
"""

import os
import select
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DTACH = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).parent.parent / "bin" / "mute-dtach")
failed = 0


def check(what: str, ok: bool, more: object = "") -> None:
    global failed
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {what}{'' if ok else f': {more!r}'}")


def read_for(fd: int, seconds: float, want: bytes) -> bytes:
    out, end = b"", time.time() + seconds
    while time.time() < end and want not in out:
        if select.select([fd], [], [], 0.05)[0]:
            try:
                out += os.read(fd, 65536)
            except OSError:
                break
    return out


with tempfile.TemporaryDirectory(prefix="mute-dt.", dir="/tmp") as d:
    for name, raw in (("in line mode", False), ("already raw, as mute leaves it", True)):
        sock = f"{d}/{int(raw)}.sock"
        subprocess.run([sys.executable, DTACH, "-n", sock, "-z", "/bin/bash", "--norc", "--noprofile", "-i"],
                       check=True, env={**os.environ, "PS1": "$ "})
        time.sleep(0.4)  # the shell is at its prompt; no client yet
        master, slave = os.openpty()
        if raw:
            import termios
            import tty
            tty.setraw(slave, termios.TCSANOW)
        os.write(master, b"echo he''llo\r")
        client = subprocess.Popen([sys.executable, DTACH, "-a", sock, "-E", "-z", "-r", "winch"],
                                  stdin=slave, stdout=slave, stderr=slave)
        out = read_for(master, 3, b"hello")
        check(f"typed before the client starts, its terminal {name}: it runs", b"hello" in out, out[-200:])
        if raw:
            check("and shows once", out.count(b"echo he''llo") == 1, out[-200:])
        os.write(master, b"exit\r")
        try:
            client.wait(3)
        except subprocess.TimeoutExpired:
            client.kill()
            check("the client ends with its session", False)
        os.close(master)
        os.close(slave)

with tempfile.TemporaryDirectory(prefix="mute-dt.", dir="/tmp") as d:
    sock = f"{d}/busy.sock"
    subprocess.run([sys.executable, DTACH, "-n", sock, "-z", "/bin/sh", "-c", f"echo $$ > {d}/pid; exec yes"], check=True)
    n, end = 0, time.time() + 3
    try:
        while time.time() < end:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.connect(sock)
                if n % 3 == 0:
                    s.recv(100)
            n += 1
        ok = True
    except OSError:
        ok = False
    time.sleep(0.2)
    pid = int(Path(f"{d}/pid").read_text())
    alive = os.path.exists(f"/proc/{pid}") or subprocess.run(["ps", "-p", str(pid)], capture_output=True).returncode == 0
    check(f"clients that come and go as it writes don't end it ({n} of them)", ok and alive, (n, ok, alive))
    if alive:
        os.kill(pid, 15)

print("ALL OK" if not failed else f"{failed} FAILED")
sys.exit(bool(failed))
