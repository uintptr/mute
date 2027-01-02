#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["aiohttp>=3.9", "pyte>=0.8", "certifi"]
# ///
"""mute: one page for many coding-agent sessions.

Every session is a shell held by `dtach -n`, as in webterm, so sessions outlive the
server and the browser. On top of that the server keeps what the agent in each
session is doing: Claude Code reports it through hooks (bin/mute-hook); other agents
are read from the terminal (foreground process, output, bell). Projects group
sessions and follow their pull request on GitHub with `gh`. The page gets every
change pushed over one WebSocket.
"""

import argparse
import asyncio
import contextlib
import datetime
import fcntl
import glob
import hashlib
import hmac
import importlib.util
import io
import ipaddress
import json
import logging
import logging.handlers
import math
import os
import platform
import pwd
import re
import shlex
import shutil
import signal
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time
import tomllib
import tty
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import IO, Any, ClassVar
from urllib.parse import quote, urlparse

import aiohttp
import pyte
from aiohttp import WSMsgType, web

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
BIN = ROOT / "bin"
DTACH = shutil.which("dtach")
GH = shutil.which("gh")
# launchd sets no $SHELL, so fall back to the login shell from the user database.
SHELL = os.environ.get("SHELL") or pwd.getpwuid(os.getuid()).pw_shell or "/bin/bash"
HOST = socket.gethostname().split(".")[0]  # the real one: also what the Host header may name (allowed_host)
# What the page set for this mute, in <state>/settings.json: "push" and "push_since", whether
# the bell pushes to the phone (see push_on); "folded" and "folded_hosts", the Explorer's folds
# (see api_folds); "page", what else the page remembers (see api_prefs); "name", what the page
# calls this computer instead of its hostname (asked for on 2026-12-17). See my_name and api_here.
SETTINGS: dict[str, Any] = {}


def my_name() -> str:
    return str(SETTINGS.get("name") or HOST)


# What happened, for troubleshooting: <state>/mute.log and the terminal mute runs in (see setup_logging).
log = logging.getLogger("mute")

# Set from the command line in main() (see --help); these are the defaults.
STATE = ROOT / "state"
SOCKS = STATE / "sessions"
HOOKS_FILE = STATE / "claude-hooks.json"
RCFILE = STATE / "bashrc"  # on another computer, what its sessions' bash starts with
CONFIG_PATH = Path.home() / ".config/mute/config.toml"
BIND = "127.0.0.1"
PORT = 1984
TOKEN = ""
EXTRA_HOSTS: set[str] = set()
GH_POLL = 60  # seconds
# --remote: this mute runs on another computer, started over SSH by the mute the page talks
# to (see "other computers"), and listens on a socket file the SSH tunnel reaches. Its
# sessions are held by bin/mute-dtach, which needs nothing installed; it installs the Claude
# the other side asked for (--claude-version) in --claude-dir, and puts it on its sessions' PATH.
REMOTE = False
SOCKET_PATH = Path()
DTACH_CMD: list[str] = [DTACH] if DTACH else []
CLAUDE_DIR: Path | None = None
CLAUDE_VERSION = ""
CLAUDE_ARGS = ""
IMAGE_PATH = ""  # (in a container) the PATH its image has, for its sessions
CLAUDE_STATE: dict[str, str] = {"state": "", "detail": ""}
CLAUDE_TASK: asyncio.Task[None] | None = None  # install_claude, started again for a new version
# A Claude version, as `claude --version` gives it and as it goes into a URL and a folder name.
CLAUDE_VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.+-]*")
# Sessions are brought back after the computer restarts (restore_sessions). STOPPING: mute is
# stopping, so sessions that end now are kept; GONE: sessions that ended on their own, kept in
# sessions.json for ENDED_GRACE seconds in case mute is about to stop too.
STOPPING = False
GONE: dict[str, tuple[float, dict[str, Any]]] = {}
ENDED_GRACE = 5.0
# The sessions still to bring back, by id: all of them for as long as ubw is locked (UBW_LOCKED,
# see unlock_loop), until BRING is set. They stay in sessions.json, so a restart loses none.
# UNLOCK_SID: the one brought back first, for its shell to ask ubw's password.
HELD: dict[str, dict[str, Any]] = {}
UBW_LOCKED = False
UNLOCK_SID = ""
BRING = asyncio.Event()


def load_config() -> dict[str, Any]:
    """~/.config/mute/config.toml, over the defaults (see config.example.toml)."""
    config: dict[str, Any] = {
        "notify": {"waiting_after_minutes": 10},
        "ntfy": {"subscribe": [], "push_after_minutes": 5, "push_url": "", "public_url": "",
                 "quiet_start": "17:00", "quiet_end": "08:00"},
        "projects": {"default_folder": ""},
        "claude": {"hooks": True},
        "opencode": {"plugin": True},
        "plugins": {},
    }
    try:
        with CONFIG_PATH.open("rb") as f:
            user = tomllib.load(f)
    except FileNotFoundError:
        return config
    except (OSError, tomllib.TOMLDecodeError) as e:
        sys.exit(f"{CONFIG_PATH}: {e}")
    for section, values in user.items():
        if isinstance(values, dict):
            config.setdefault(section, {}).update(values)
    return config


CONFIG: dict[str, Any] = {}  # load_config(), in main()


def find_program(name: str) -> str:
    """A program on PATH, or in the usual per-user places a service's PATH tends to miss."""
    extra = [Path.home() / ".local/bin", Path.home() / f".{name}/bin", Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(map(str, extra))) or ""


def agents_here() -> list[str]:
    """The agents that can be started here. In a container Claude is where the other side put it."""
    return [a for a in ("claude", "opencode", "codex") if find_program(a) or (a == "claude" and claude_bin_dir() and os.path.exists(f"{claude_bin_dir()}/claude"))]


AVAILABLE: list[str] = []  # agents_here(), at the start and every 15 s: one can be installed meanwhile

ID = re.compile(r"^[0-9a-z]{1,32}$")
AGENTS = ("claude", "codex", "opencode", "gemini", "aider")
# OSC sequences: 0/2 set the title, 9 and 777 are desktop notifications.
OSC = re.compile(rb"\x1b\]([0-9]+);([^\x07\x1b]*)(?:\x07|\x1b\\)")
LOG_KEEP = 200


def now() -> float:
    return time.time()


def short(text: Any, n: int = 200) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def span(seconds: float) -> str:
    """A duration for the log: 42s, 3m05s, 2h10m."""
    s = int(seconds)
    return f"{s}s" if s < 60 else f"{s // 60}m{s % 60:02d}s" if s < 3600 else f"{s // 3600}h{s % 3600 // 60:02d}m"


def write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def sock_path(sid: str) -> Path:
    return SOCKS / f"{sid}.sock"


def pid_path(sid: str) -> Path:
    return SOCKS / f"{sid}.pid"


def is_alive(path: Path) -> bool:
    """A dtach socket is live if something accepts on it; stale files are left by crashes."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        s.connect(str(path))
        return True
    except OSError:
        return False
    finally:
        s.close()


def hook_url() -> str:
    if REMOTE:
        return "http://localhost"  # over $MUTE_SOCKET
    host = BIND if BIND not in ("", "0.0.0.0", "::") else "127.0.0.1"
    return f"http://{'[' + host + ']' if ':' in host else host}:{PORT}"


def set_winsize(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def make_controlling_tty() -> None:
    # Runs in the child after setsid(): take stdin's pty as the controlling terminal
    # so resizes reach dtach as SIGWINCH.
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


def program_name(args: str) -> str:
    """The program a command line runs: `node …/codex.js` is codex, not node."""
    parts = args.split()
    if not parts:
        return ""
    name = os.path.basename(parts[0]).lstrip("-")
    if name in ("node", "bun", "deno", "python", "python3", "npx") and len(parts) > 1:
        name = next((os.path.basename(p) for p in parts[1:] if not p.startswith("-")), name)
    for ext in (".js", ".mjs", ".cjs", ".py"):
        name = name.removesuffix(ext)
    return name


# What a terminal sends back on its own when a program queries it (device attributes,
# cursor position, colours, modes, focus) is not someone typing. Mouse reports are
# someone looking, not someone asking for work.
TERM_REPLIES = re.compile(rb"\x1b\[[?>=]?[\d;]*[cRn]|\x1b\[\?[\d;]*\$y|\x1b\[\?[\d;]*u|\x1b\[[IO]"
                          rb"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1bP.*?\x1b\\", re.S)
MOUSE_REPORTS = re.compile(rb"\x1b\[<[\d;]+[Mm]|\x1b\[M[\s\S]{3}")


def asks_for_work(args: str) -> bool:
    """`opencode --prompt …` or `codex "fix it"` starts working at once; bare `opencode` waits."""
    parts = args.split()
    name = program_name(args)
    # Skip to the agent itself: `node …/codex.js "fix it"` has the script path first.
    start = next((i + 1 for i, p in enumerate(parts) if program_name(p) == name), 1)
    return any(not a.startswith("-") for a in parts[start:])


async def run(*args: str, cwd: str | None = None, timeout: float = 30,
              env: dict[str, str] | None = None, data: bytes | None = None) -> tuple[int, str, str]:
    try:
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=cwd, env=env, stdin=asyncio.subprocess.DEVNULL if data is None else asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        out, err = await asyncio.wait_for(proc.communicate(data), timeout)
    except (OSError, asyncio.TimeoutError) as e:
        return -1, "", str(e)
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


# ---------------------------------------------------------------- change bus

class Bus:
    """Pushes the whole state to every page when something changes, at most ~7 times a second."""

    clients: ClassVar[set[web.WebSocketResponse]] = set()
    _flush: ClassVar[asyncio.TimerHandle | None] = None
    _save: ClassVar[asyncio.TimerHandle | None] = None

    @classmethod
    def changed(cls, save: bool = True) -> None:
        loop = asyncio.get_running_loop()
        if cls._flush is None:
            cls._flush = loop.call_later(0.15, lambda: asyncio.ensure_future(cls.flush()))
        if save and cls._save is None:
            cls._save = loop.call_later(1.0, cls.save)

    @classmethod
    async def flush(cls) -> None:
        cls._flush = None
        if not cls.clients:
            return
        payload = json.dumps(snapshot())
        await asyncio.gather(*(cls._send(ws, payload) for ws in list(cls.clients)))

    @staticmethod
    async def _send(ws: web.WebSocketResponse, payload: str) -> None:
        try:
            await asyncio.wait_for(ws.send_str(payload), 5)
        except (ConnectionError, RuntimeError, asyncio.TimeoutError):
            Bus.clients.discard(ws)

    @classmethod
    def save(cls) -> None:
        cls._save = None
        metas = {sid: s.meta() for sid, s in Session.all.items()}
        for sid, (t, meta) in list(GONE.items()):  # ended on their own a moment ago: see Session.ended
            if STOPPING or now() - t < ENDED_GRACE:
                metas.setdefault(sid, meta)
            else:
                del GONE[sid]
        for sid, meta in HELD.items():
            metas.setdefault(sid, meta)
        write_json(STATE / "sessions.json", metas)
        write_json(STATE / "projects.json", PROJECTS)
        write_json(STATE / "notifications.json", NOTES)


def snapshot() -> dict[str, Any]:
    sessions = [s.view() for s in sorted(Session.all.values(), key=lambda s: s.created)]
    projects = [project_view(p) for p in sorted(PROJECTS.values(), key=lambda p: p["created"])]
    far_sessions, far_projects = remote_parts()  # other computers', ids ending in @<name>
    snap = {
        "type": "state", "host": HOST, "name": my_name(), "now": now(),
        "sessions": sessions + far_sessions,
        "projects": projects + far_projects,
        "notes": NOTES[-100:][::-1], "agents": AVAILABLE,
        "default_folder": tilde(default_folder()) if default_folder() else "",
        "home": os.path.expanduser("~"),  # the page shows folders in it without "~/"
        "plugins": [p.view() for p in PLUGINS.values()],
        "unread": sum(1 for n in NOTES if not n["read"]),
        "push": push_view(),
        "folds": folds_view(),
        "prefs": prefs_view(),
        "hosts": [r.view() for r in HOSTS.values()],
        "held": held_view(),
    }
    if not REMOTE:
        snap["remote_dir"] = str(remote_settings()["dir"]).strip("/")
        snap["docker"] = bool(docker_program())  # whether to offer containers
    if REMOTE:
        snap["remote"] = {"claude": CLAUDE_STATE}
    return snap


# ---------------------------------------------------------------- terminal

class Term:
    """One long-lived `dtach -a` client per session, shared by every browser viewing it.

    As in webterm, it keeps the tail of the output so a browser that connects later is
    replayed the recent screen, and stays attached with no viewers so nothing is lost.
    It also keeps a server-side copy of the screen (pyte), fed lazily, which is what
    previews and the check before answering a prompt read.

    The tail is kept with the sizes it was written at (`sizes`: where each starts, its columns
    and rows): what was drawn for a laptop's width, replayed at a phone's, came out in scraps of
    a letter a line (2026-12-27). A page that asks for them (`?sizes=1`) follows them, and hears
    of each new size in its place in the output.
    """

    HISTORY = 512 * 1024
    PENDING_MAX = 256 * 1024

    def __init__(self, session: "Session", size: tuple[int, int], replay: bytes = b"", sizes: list[list[int]] | None = None) -> None:
        self.s = session
        self.history = bytearray(replay)  # what it showed before mute restarted
        self.sizes = sizes or [[0, *size]]
        self.viewers: dict[web.WebSocketResponse, asyncio.Queue[bytes | dict[str, Any] | None]] = {}
        self.size = size
        self._sized()
        self.screen = pyte.Screen(*size)
        self.stream = pyte.ByteStream(self.screen)
        self.pending = bytearray()
        self.preview: list[str] = []
        self.preview_at = 0.0
        self._tail = b""  # an OSC sequence cut off at the end of the last read
        self.aside: bytearray | None = None  # what it writes during a peek
        self.peeking = asyncio.Lock()
        self.master, slave = os.openpty()
        set_winsize(self.master, *size)
        # Raw from the start, not once the client gets to it: until then this side would echo what
        # is typed, and a client that flushes its input as it starts would lose it (2026-12-30: a
        # new session's command, one time in four, with four containers starting at once).
        tty.setraw(slave, termios.TCSANOW)
        self.proc = subprocess.Popen(
            [*DTACH_CMD, "-a", str(sock_path(session.id)), "-E", "-z", "-r", "winch"],
            stdin=slave, stdout=slave, stderr=slave,
            start_new_session=True, preexec_fn=make_controlling_tty,  # noqa: PLW1509
        )
        os.close(slave)
        os.set_blocking(self.master, False)
        asyncio.get_running_loop().add_reader(self.master, self._on_readable)

    def _on_readable(self) -> None:
        try:
            data = os.read(self.master, 65536)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._ended()
            return
        self._signals(data)
        if self.aside is not None:
            self.aside += data
            return
        self.history += data
        if len(self.history) > self.HISTORY:
            cut = self.history.find(b"\n", len(self.history) - self.HISTORY) + 1 or len(self.history) - self.HISTORY
            del self.history[:cut]
            self.sizes = [[max(0, at - cut), cols, rows] for at, cols, rows in self.sizes]
            while len(self.sizes) > 1 and not self.sizes[1][0]:
                del self.sizes[0]
        self.pending += data
        if len(self.pending) > self.PENDING_MAX:
            # Too much unread output to be worth replaying through the emulator: start
            # it again from the last part, which is what decides the screen anyway.
            cut = self.pending.find(b"\n", len(self.pending) - self.PENDING_MAX // 2)
            del self.pending[: cut + 1 if cut >= 0 else 0]
            self.screen.reset()
        self.s.on_output()
        for queue in self.viewers.values():
            queue.put_nowait(data)

    def _signals(self, data: bytes) -> None:
        """Titles, desktop notifications (OSC 9 / 777) and the bell."""
        buf = self._tail + data
        end = 0
        for m in OSC.finditer(buf):
            code, payload = m.group(1), m.group(2).decode("utf-8", "replace")
            if code in (b"0", b"2"):
                self.s.title = payload.strip().removeprefix("OC | ")[:256]  # opencode's, before each title
            elif code == b"9" and not payload.startswith("4;"):  # 9;4 is a progress bar
                self.s.on_signal(payload)
            elif code == b"777" and payload.startswith("notify;"):
                self.s.on_signal(payload.split(";", 1)[1].replace(";", ": "))
            end = m.end()
        start = buf.rfind(b"\x1b]", end)
        if start < 0 and buf.endswith(b"\x1b"):
            start = len(buf) - 1
        done = buf[: start if start >= 0 else len(buf)]
        self._tail = buf[start:] if start >= 0 and len(buf) - start < 1024 else b""
        if b"\x07" in OSC.sub(b"", done):
            self.s.on_signal("")

    def lines(self) -> list[str]:
        """The screen as text, one string per row."""
        if self.pending:
            data = bytes(self.pending)
            self.pending.clear()
            try:
                self.stream.feed(data)
            except Exception:  # noqa: BLE001 - a confused emulator only costs the preview
                self.screen.reset()
        return [line.rstrip() for line in self.screen.display]

    def preview_lines(self, n: int = 8) -> list[str]:
        if self.pending and now() - self.preview_at > 1.5:
            rows = [r for r in self.lines() if r.strip()]
            self.preview = [r[:200] for r in rows[-n:]]
            self.preview_at = now()
        elif not self.preview:
            self.preview = [r[:200] for r in self.lines() if r.strip()][-n:]
        return self.preview

    def _ended(self) -> None:
        # The dtach client exited on its own: the session's shell is gone.
        self._detach()
        self.proc.wait()
        for queue in self.viewers.values():
            queue.put_nowait(None)
        self.s.ended(by_itself=True)

    def _detach(self) -> None:
        try:
            asyncio.get_running_loop().remove_reader(self.master)
            os.close(self.master)
        except OSError:
            pass

    def join(self, ws: web.WebSocketResponse, sized: bool = False) -> "asyncio.Queue[bytes | dict[str, Any] | None]":
        """What a page is sent: the recent output, then what comes. `sized`, the recent output is in
        parts, each after its size, and "live" says where it ends."""
        queue: asyncio.Queue[bytes | dict[str, Any] | None] = asyncio.Queue()
        if sized:
            for (at, cols, rows), end in zip(self.sizes, [at for at, *_ in self.sizes[1:]] + [len(self.history)]):
                queue.put_nowait({"type": "size", "cols": cols, "rows": rows})
                if end > at:
                    queue.put_nowait(bytes(self.history[at:end]))
            queue.put_nowait({"type": "live"})
        else:
            queue.put_nowait(bytes(self.history))
        self.viewers[ws] = queue
        return queue

    def leave(self, ws: web.WebSocketResponse) -> None:
        self.viewers.pop(ws, None)

    async def write(self, data: bytes) -> None:
        # The pty's input queue is small; a big paste has to wait for the shell to drain it.
        while data and self.s.term is self:
            try:
                data = data[os.write(self.master, data):]
            except BlockingIOError:
                await asyncio.sleep(0.01)

    def bracketed_paste(self) -> bool:
        """Whether the program on screen asked for pastes to be marked (mode 2004)."""
        self.lines()
        return (2004 << 5) in self.screen.mode  # pyte keeps private modes shifted by 5

    async def type_text(self, text: str, enter: bool = True) -> None:
        """Type text, as one marked paste where the program understands that, then Enter
        on its own so it submits rather than lands in the text as a new line."""
        if text:
            data = text.encode()
            await self.write(b"\x1b[200~" + data + b"\x1b[201~" if self.bracketed_paste() else data)
        if enter:
            await asyncio.sleep(0.25)
            await self.write(b"\r")

    def redraw(self) -> None:
        """Have the program draw its screen again, after mute restarted. dtach's own redraw is a
        SIGWINCH at the same size, which Node (so Claude Code) ignores and bash only answers with
        its prompt line, so the size really changes, by a row, and back. Each step waits for the
        program: a size changed and back before it looks is no change to it."""
        cols, rows = self.size

        def step(r: int) -> None:
            if self.s.term is self and self.size == (cols, rows):  # else the page resized it already
                try:
                    set_winsize(self.master, cols, r)
                except OSError:
                    pass
        loop = asyncio.get_running_loop()
        loop.call_later(0.5, step, rows - 1)
        loop.call_later(1.0, step, rows)

    def _sized(self) -> None:
        """What is written from here on is at `size`."""
        if self.sizes[-1][1:] == [*self.size]:
            return
        if self.sizes[-1][0] == len(self.history):  # nothing was written at the last one
            self.sizes.pop()
        if not self.sizes or self.sizes[-1][1:] != [*self.size]:
            self.sizes.append([len(self.history), *self.size])

    def resize(self, cols: int, rows: int, by: web.WebSocketResponse | None = None) -> None:
        """The size a page (`by`) asks for. The others hear of it, and that it is no longer theirs."""
        cols, rows = max(20, min(cols, 500)), max(5, min(rows, 200))
        if (cols, rows) != self.size and self.s.term is self:
            self.size = (cols, rows)
            self._sized()
            if self.aside is None:  # else the peek's end sets it
                set_winsize(self.master, cols, rows)
            self.lines()
            self.screen.resize(rows, cols)
            self.screen.ensure_vbounds()  # pyte leaves the cursor where it was, under a shorter screen
            for ws, queue in self.viewers.items():
                queue.put_nowait({"type": "size", "cols": cols, "rows": rows, "mine": ws is by})

    PEEK_ROWS = 120

    async def peek(self, there: Callable[[list[str]], bool]) -> list[str] | None:
        """The screen as the program draws it on a taller terminal: what this one has no room for.
        None if what was wanted is not `there` within a second. Nobody sees it: what is written
        meanwhile is kept from the pages and the replay, and back at its own size the program
        draws its whole screen again, as Claude does at each new size (2.1.358: in 15 ms)."""
        async with self.peeking:
            cols, rows = self.size
            if self.s.term is not self or rows >= self.PEEK_ROWS:
                return None
            self.aside = bytearray()
            seen, end = 0, time.monotonic() + 1
            try:
                set_winsize(self.master, cols, self.PEEK_ROWS)
                while time.monotonic() < end and self.s.term is self:
                    await asyncio.sleep(0.05)
                    if len(self.aside) != seen:
                        seen = len(self.aside)  # still drawing
                    elif seen:
                        screen = pyte.Screen(cols, self.PEEK_ROWS)
                        with contextlib.suppress(Exception):  # a confused emulator: not there
                            pyte.ByteStream(screen).feed(bytes(self.aside))
                        if there(lines := [line.rstrip() for line in screen.display]):
                            return lines
                return None
            except OSError:
                return None
            finally:
                self.aside = None
                if self.s.term is self:
                    with contextlib.suppress(OSError):
                        set_winsize(self.master, *self.size)

    async def shutdown(self) -> None:
        for ws in list(self.viewers):
            await ws.close(code=1001, message=b"server restarting")
        self._detach()
        self.proc.terminate()


# ---------------------------------------------------------------- sessions

def describe_tool(tool: str, inp: dict[str, Any]) -> str:
    """A one-line description of a tool call, for "what is it doing now"."""
    path = inp.get("file_path") or inp.get("path") or inp.get("notebook_path") or ""
    rel = os.path.basename(str(path)) if path else ""
    match tool:
        case "Bash":
            return short(inp.get("description"), 120) or "Running " + short(inp.get("command"), 110)
        case "Edit" | "MultiEdit" | "Write" | "NotebookEdit":
            return f"Editing {rel}" if tool != "Write" else f"Writing {rel}"
        case "Read":
            return f"Reading {rel}"
        case "Grep" | "Glob":
            return "Searching " + short(inp.get("pattern"), 80)
        case "WebFetch" | "WebSearch":
            return "Reading the web: " + short(inp.get("url") or inp.get("query"), 80)
        case "Agent" | "Task":
            return "Delegating: " + short(inp.get("description"), 100)
        case "TodoWrite" | "TaskCreate" | "TaskUpdate":
            return "Updating its task list"
    return f"Using {tool}"


def last_assistant_text(path: str, limit: int = 384 * 1024) -> str:
    """The agent's last words in the current turn: what it said just before asking."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - limit))
            data = f.read()
    except OSError:
        return ""
    lines = data.split(b"\n")
    if size > limit:
        lines = lines[1:]
    for raw in reversed(lines):
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict) or entry.get("isMeta") or entry.get("isSidechain"):
            continue
        content = (entry.get("message") or {}).get("content")
        if entry.get("type") == "assistant" and isinstance(content, list):
            text = "\n".join(c.get("text", "") for c in content
                             if isinstance(c, dict) and c.get("type") == "text").strip()
            if text:
                return text[-2000:]
        elif entry.get("type") == "user":
            # A prompt from the person: anything earlier belongs to the previous turn.
            if isinstance(content, str) or (isinstance(content, list) and any(
                    isinstance(c, dict) and c.get("type") == "text" for c in content)):
                return ""
    return ""


class Session:
    all: ClassVar[dict[str, "Session"]] = {}
    last_id: ClassVar[int] = 0  # the newest id given, as a number (spawn)

    def __init__(self, sid: str, meta: dict[str, Any]) -> None:
        self.id = sid
        self.name: str = meta.get("name", "")
        self.project: str = meta.get("project", "")
        self.cwd: str = meta.get("cwd", "")
        self.created: float = meta.get("created", now())
        self.order: float = meta.get("order", self.created)  # among its project's sessions (dragged in the page)
        self.color: str = meta.get("color", "")  # #rrggbb chosen in the page, or ""
        self.full: bool = meta.get("full", False)  # opens full screen on wide screens (its Full screen button)
        self.agent: str = meta.get("agent", "")        # the agent reporting through hooks
        self.hooks: bool = meta.get("hooks", False)    # hook events are arriving
        self.claude_id: str = meta.get("claude_id", "")  # its conversation (opencode's too: ses_…)
        self.transcript: str = meta.get("transcript", "")
        # idle (nothing asked yet) | working | needs (blocked on the person) | done (turn over)
        self.state: str = meta.get("state", "idle")
        self.since: float = meta.get("since", now())
        self.need: dict[str, Any] | None = meta.get("need")
        # A bucket set by the person or declared by the agent: waiting | parked.
        self.pin: dict[str, Any] | None = meta.get("pin")
        if self.pin and self.pin.get("by") == "agent" and OLD_BG_PIN.match(str(self.pin.get("reason") or "")):
            self.pin = None  # background tasks no longer make it waiting (see Stop)
        elif self.pin and self.pin.get("by") == "agent" and self.pin.get("reason") == "A scheduled wakeup":
            self.pin["auto"] = True  # set before "auto" was: cleared by a turn without one
        self.seen: bool = meta.get("seen", True)
        self.schedule: list[str] = meta.get("schedule") or []  # the prompts of its repeating jobs
        self.scheduled = False  # one of them started this turn
        self.snooze: float = meta.get("snooze", 0)
        self.activity: str = meta.get("activity", "")
        self.last_message: str = meta.get("last_message", "")
        self.last_prompt: str = meta.get("last_prompt", "")
        self.prompt = ""  # the last one whole, and as the page sent it, if it did
        self.sent = ""
        self.spoke = False  # it did something in this turn, so Claude won't give the prompt back
        self.interrupted = False  # Claude's box may hold a prompt it gave back (take_back, set_aside)
        self.held = 0.0  # interrupted in its terminal then: what is queued waits for that prompt
        self.aside = False  # set_aside did, for the message being sent
        self.stopping = False  # by the page's Stop
        self.typing = asyncio.Lock()  # what mute types is one thing at a time
        self.answering = False  # an answer from the page is on its way
        # For mute's plugin in opencode (bin/opencode-mute): what it is asked to do, the request it
        # has open for that, when it last had one, and what waits for its word that it is done.
        self.asked: list[dict[str, Any]] = []
        self.asking: asyncio.Future[bool] | None = None
        self.asked_at = 0.0
        self.done: dict[str, asyncio.Future[str]] = {}
        self.queued: list[str] = meta.get("queued", [])
        self.todos: list[dict[str, Any]] = meta.get("todos", [])
        self.notified: float = meta.get("notified", 0)
        self.log: list[dict[str, Any]] = meta.get("log", [])
        self.size: tuple[int, int] = tuple(meta.get("size") or (120, 36))  # type: ignore[assignment]
        self.command: str = meta.get("command", "")  # to type once its shell is at its prompt (command_loop)
        self.resume: str = meta.get("resume", "")    # the Claude conversation it is to carry on, until Claude runs
        # Live only.
        self.command_since = now()
        self.tty = ""  # its shell's terminal
        self.title = ""
        self.fg = ""            # the terminal's foreground program
        self.fg_agent = ""      # fg, if it is a known agent
        self.fg_missing = 0     # scans in a row with the hook-reporting agent gone
        self.agent_since = 0.0  # when fg_agent appeared
        self.last_output = 0.0
        self.last_agent_output = 0.0  # output that is not the echo of the person typing
        self.last_input = 0.0
        # No hooks: output counts as work only after something was asked of the agent
        # (typing, a first prompt, a reply from the page), so its start-up screen or a
        # redraw on its own does not read as a finished turn.
        self.armed = False
        self.prompted = False   # started from mute with a first prompt
        self.fg_args = ""
        self.subagents = 0
        self.shell_pid = 0
        self.fg_pid = 0  # the program in the foreground, 0 for the shell itself
        self.term: Term | None = None
        self.closing = False    # being closed from mute (kill), rather than ending on its own

    # -- persistence and view

    def meta(self) -> dict[str, Any]:
        keys = ("name", "project", "cwd", "created", "order", "color", "full", "agent", "fg_agent", "hooks", "claude_id", "transcript",
                "state", "since", "need", "pin", "seen", "snooze", "activity", "last_message",
                "last_prompt", "queued", "todos", "notified", "log", "command", "resume", "schedule")
        meta = {k: getattr(self, k) for k in keys}
        meta["size"] = list(self.term.size if self.term else self.size)
        return meta

    def label(self) -> str:
        return self.name or self.title or os.path.basename(self.cwd.rstrip("/")) or self.id

    def bucket(self) -> str:
        if self.state == "needs":
            return "snoozed" if self.snooze > now() else "needs"
        if self.pin:
            return self.pin["bucket"]
        if self.state == "working":
            return "working"
        if self.agent or self.fg_agent:
            return "done"
        return "shell"

    def view(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "label": self.label(), "project": self.project,
            "cwd": self.cwd, "created": self.created, "order": self.order, "color": self.color,
            "full": self.full, "agent": self.agent or self.fg_agent,
            "hooks": self.hooks, "fg": self.fg, "title": self.title, "state": self.state,
            "since": self.since, "need": self.need, "pin": self.pin, "seen": self.seen,
            "snooze": self.snooze, "activity": self.activity,
            "last_message": self.last_message[-3000:], "last_prompt": self.last_prompt,
            "queued": self.queued, "todos": self.todos, "subagents": self.subagents,
            "last_output": self.last_output, "bucket": self.bucket(),
            "pending": bool(self.command),
            "preview": self.term.preview_lines() if self.term else [],
        }

    def add_log(self, who: str, text: str) -> None:
        self.log.append({"t": now(), "who": who, "text": short(text, 400), "session": self.id})
        del self.log[:-LOG_KEEP]

    # -- lifecycle

    @classmethod
    async def spawn(cls, name: str, project: str, cwd: str, sid: str = "",
                    meta: dict[str, Any] | None = None) -> "Session":
        """A new shell; or, with `sid` and `meta`, one brought back under its old id (restore_session)."""
        if not sid:
            # Never the last one given again: a session starting has no socket or entry yet, and two
            # started within a millisecond would take the same.
            n = max(int(now() * 1000), cls.last_id + 1)
            while format(n, "x") in cls.all or sock_path(format(n, "x")).exists():
                n += 1
            cls.last_id, sid = n, format(n, "x")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE", "MUTE_")) and k not in ("TMUX", "TMUX_PANE")}
        env.update(TERM="xterm-256color", COLORTERM="truecolor", MUTE_SESSION=sid,
                   MUTE_URL=hook_url(), MUTE_BIN=str(BIN), PATH=f"{BIN}:{env.get('PATH', '')}")
        if TOKEN:
            env["MUTE_TOKEN"] = TOKEN
        if REMOTE:
            # mute's socket file, its Python (for the hook when curl is missing), the Claude it
            # installed and that Claude's settings folder (the other side's, copied over).
            env.update(MUTE_SOCKET=str(SOCKET_PATH), MUTE_PYTHON=sys.executable)
            env.update({k: os.environ[k] for k in ("CLAUDE_CONFIG_DIR", "DISABLE_AUTOUPDATER") if os.environ.get(k)})
            # The token as of the last connection (each one rewrites the file), not as of mute's start.
            try:
                token = (STATE / "claude-token").read_text(encoding="utf-8").strip()
            except OSError:
                token = ""
            if token:
                env["CLAUDE_CODE_OAUTH_TOKEN"] = token
            if claude_bin_dir():
                env["PATH"] = f"{BIN}:{claude_bin_dir()}:{env['PATH'].split(':', 1)[1]}"
        if CLAUDE_ARGS:
            env["MUTE_CLAUDE_ARGS"] = CLAUDE_ARGS
        bash = os.path.basename(SHELL) == "bash"
        if bash and (hooks_on() or CLAUDE_ARGS):
            # `claude` typed by hand (aliases included) loads mute's hooks too (unless [claude]
            # hooks = false), and this computer's claude_args: a function exported into this
            # shell only, so nothing changes outside mute.
            settings = ""
            if hooks_on():
                env["MUTE_HOOKS"] = str(HOOKS_FILE)
                settings = '--settings "$MUTE_HOOKS" '
            env["BASH_FUNC_claude%%"] = ('() {  case " $* " in\n'
                                        '    *" --settings "*) command claude "$@" ;;\n'
                                        f'    *) command claude {settings}$MUTE_CLAUDE_ARGS "$@" ;;\n'
                                        '  esac\n}')
        env.update(opencode_env(env))
        # The shell writes its pid before it starts, so the foreground program can be found.
        # (Through bash itself when it is the shell: dash drops the exported function.) On
        # another computer bash reads mute's rcfile, which puts mute's PATH back after the profile.
        rc = REMOTE and bash
        plain = REMOTE and os.path.basename(SHELL) in ("sh", "ash", "dash")
        if plain:
            env["ENV"] = str(RCFILE)
        proc = await asyncio.create_subprocess_exec(
            *DTACH_CMD, "-n", str(sock_path(sid)), "-z",
            SHELL if bash else "/bin/sh", "-c",
            'echo $$ > "$1"; exec "$2" --rcfile "$3" -i' if rc else 'echo $$ > "$1"; exec "$2" -i' if plain else 'echo $$ > "$1"; exec "$2" -l',
            "mute", str(pid_path(sid)), SHELL, str(RCFILE), cwd=cwd, env=env)
        if await proc.wait() != 0:
            raise web.HTTPInternalServerError(text="dtach failed to start the session")
        for _ in range(100):
            if is_alive(sock_path(sid)):
                break
            await asyncio.sleep(0.02)
        s = cls(sid, {**(meta or {}), "name": name, "project": project, "cwd": cwd,
                      "created": (meta or {}).get("created") or now()})
        cls.all[sid] = s
        s.attach()
        log.info("session %s started in %s%s", sid, cwd, f", project {project}" if project else "")
        if meta is None:
            s.add_log("you", f"Started a session in {cwd}")
        Bus.changed()
        return s

    def attach(self, replay: bytes = b"", sizes: list[list[int]] | None = None, redraw: bool = False) -> None:
        self.term = Term(self, self.size, replay, sizes)
        if redraw:
            self.term.redraw()

    def ended(self, by_itself: bool = False) -> None:
        if STOPPING:
            # mute is stopping, with the computer perhaps: what ends now stays in sessions.json,
            # to be brought back on the next start (restore_sessions).
            self.term = None
            return
        if Session.all.get(self.id) is self:
            if by_itself and not self.closing:
                # Ended on its own, not closed from the page. When the computer goes down, the
                # sessions can die a moment before mute does: kept in sessions.json for a few
                # seconds more, so they come back if mute is about to follow (Bus.save).
                GONE[self.id] = (now(), self.meta())
                asyncio.get_running_loop().call_later(ENDED_GRACE + 0.5, Bus.changed)
            del Session.all[self.id]
            log.info("session %s (%s) ended", self.id, self.label())
        self.term = None
        sock_path(self.id).unlink(missing_ok=True)
        pid_path(self.id).unlink(missing_ok=True)
        settle_notes(session=self.id)  # a closed session's notes have nothing left to act on
        Bus.changed()

    async def kill(self) -> None:
        # Killing the `dtach -n` master closes the shell's pty, which hangs up everything in it.
        log.info("session %s (%s): closing it", self.id, self.label())
        self.closing = True
        if self.has_plugin() and self.state in ("working", "needs"):
            # Its turn runs in opencode's own server, which would carry on with nobody watching.
            try:
                await self.ask_plugin("interrupt", 3)
            except web.HTTPException as e:
                log.info("session %s (%s): its turn may go on: %s", self.id, self.label(), e.text)
        master = rf"dtach -n [^ ]*/{self.id}\.sock "
        if shutil.which("pkill"):
            await run("pkill", "-TERM", "-f", master)
        else:  # no procps there: the same, from the process table
            for pid, (*_, args) in (await proc_table() or {}).items():
                if re.search(master, args + " "):
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except OSError:
                        pass
        for _ in range(50):
            if not is_alive(sock_path(self.id)):
                break
            await asyncio.sleep(0.02)
        if self.term:
            self.term._detach()
            self.term.proc.terminate()
        self.ended()

    # -- state

    def set_state(self, state: str) -> None:
        if state != self.state:
            log.info("session %s (%s): %s -> %s", self.id, self.label(), self.state, state)
            self.state = state
            self.since = now()
            self.notified = 0
        if state != "needs":
            self.need = None
            self.snooze = 0
            settle_notes(session=self.id, kind="waiting")  # it no longer waits on you

    def set_need(self, kind: str, title: str, **detail: Any) -> None:
        settle_notes(session=self.id, kind="waiting")  # about the question this one replaces
        self.need = {"kind": kind, "title": title, "at": now(), "why": "", "context": self.last_prompt, **detail}
        log.info("session %s (%s): %s -> needs (%s: %s)", self.id, self.label(), self.state, kind, short(title, 120))
        self.state = "needs"
        self.since = now()
        self.notified = 0
        self.add_log("agent", title)
        if self.transcript:
            asyncio.ensure_future(self._fill_why(self.need))

    async def _fill_why(self, need: dict[str, Any]) -> None:
        why = await asyncio.to_thread(last_assistant_text, self.transcript)
        if why and self.need is need:
            need["why"] = why
            Bus.changed()

    def on_output(self) -> None:
        self.last_output = now()
        if self.last_output - self.last_input > 1.0:
            self.last_agent_output = self.last_output

    def on_signal(self, message: str) -> None:
        """The terminal rang the bell or posted a notification."""
        if self.hooks:
            return  # hooks say more, and say it first
        if (self.fg_agent or self.agent) and self.state != "needs":
            self.set_need("attention", message or "The terminal rang the bell")
            Bus.changed()

    def on_input(self, data: bytes = b"") -> None:
        """The person typed into the terminal (or the terminal answered a query)."""
        typed = MOUSE_REPORTS.sub(b"", TERM_REPLIES.sub(b"", data)) if data else b"?"
        if not typed and not MOUSE_REPORTS.search(data):
            return  # only the terminal answering the program
        changed = not self.seen
        self.seen = True
        if not typed:
            if changed:
                Bus.changed()
            return
        self.last_input = now()
        self.armed = True
        if not self.hooks and self.state == "needs":
            self.set_state("working")
            changed = True
        if changed:
            Bus.changed()

    def on_hook(self, ev: dict[str, Any]) -> None:
        name = str(ev.get("hook_event_name") or "")
        cid = str(ev.get("session_id") or "")
        log.debug("session %s: hook %s%s (claude %s)", self.id, name,
                  f" {ev['tool_name']}" if ev.get("tool_name") else "", cid[:8])
        agent = "opencode" if ev.get("mute_agent") == "opencode" else "claude"
        if self.hooks and self.agent and agent != self.agent and self.fg == self.agent:
            return  # one started from inside the other
        if self.hooks and agent != self.agent:  # the other one was killed: it said nothing
            self.hooks, self.claude_id = False, ""
        if agent == "opencode":
            self.on_opencode(name, cid, ev)
            Bus.changed()
            return
        # A second Claude started from inside this one (claude -p in a Bash call) reports
        # here too, through the inherited environment: keep to the first.
        if self.hooks and self.claude_id and cid and cid != self.claude_id and name != "SessionStart":
            return
        if name == "SessionStart" and self.hooks and self.claude_id and cid != self.claude_id \
                and ev.get("source") not in ("clear", "resume", "compact", "fork"):
            return
        self.hooks = True
        self.agent = "claude"
        self.claude_id = cid or self.claude_id
        self.resume = ""
        self.transcript = str(ev.get("transcript_path") or self.transcript)
        if ev.get("cwd"):
            self.cwd = str(ev["cwd"])
        tool = str(ev.get("tool_name") or "")
        inp = ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
        sub = bool(ev.get("agent_id"))
        match name:
            case "SessionStart":
                if ev.get("source") in ("startup", "clear", None):
                    self.set_state("idle")
                    self.add_log("agent", "Claude started")
            case "UserPromptSubmit":
                self.pin = None
                self.prompt = plain_prompt(str(ev.get("prompt") or ""))
                self.scheduled = self.on_schedule()
                if not self.scheduled:  # else nobody was there: an earlier turn is as unseen as it was
                    self.seen = True
                self.last_prompt = short(self.prompt, 500)
                if not self.is_ours(self.prompt):
                    self.sent = ""  # typed in its terminal
                # What was set aside for ours to go is in the box again.
                self.interrupted, self.aside = self.aside, False
                self.spoke, self.held = False, 0.0
                self.activity = "Thinking"
                self.set_state("working")
                self.add_log("you", self.last_prompt)
            case "PreToolUse":
                self.spoke = self.spoke or not sub
                if tool == "AskUserQuestion" and not sub:
                    qs = inp.get("questions") or []
                    first = qs[0].get("question", "") if qs and isinstance(qs[0], dict) else ""
                    self.set_need("question", first or "It has a question", questions=qs, step=0, review=[])
                elif tool == "ExitPlanMode" and not sub:
                    self.set_need("plan", "Approve its plan?", plan=str(inp.get("plan") or ""))
                else:
                    if tool == "TodoWrite" and isinstance(inp.get("todos"), list):
                        self.todos = inp["todos"]
                    # A background subagent still at work after the turn ended doesn't
                    # make the session busy again.
                    if not (sub and self.state in ("done", "idle")):
                        if self.state != "needs":
                            self.set_state("working")
                        self.activity = describe_tool(tool, inp)
            case "PermissionRequest":
                if tool == "ExitPlanMode":
                    if not (self.need and self.need["kind"] == "plan"):
                        self.set_need("plan", "Approve its plan?", plan=str(inp.get("plan") or ""))
                elif tool != "AskUserQuestion":
                    self.set_need("permission", permission_title(tool, inp), tool=tool, input=inp,
                                  suggestions=ev.get("permission_suggestions") or [])
            case "Notification":
                kind = ev.get("notification_type")
                if kind == "permission_prompt" and self.state != "needs":
                    self.set_need("permission", str(ev.get("message") or "It needs your permission"))
                elif kind in ("elicitation_dialog", "elicitation_url_dialog") and self.state != "needs":
                    self.set_need("elicitation", str(ev.get("message") or "An MCP server asks for input"))
            case "Elicitation":
                self.set_need("elicitation", str(ev.get("message") or "An MCP server asks for input"),
                              server=ev.get("mcp_server_name"), url=ev.get("url"))
            case "PostToolUse" | "PostToolUseFailure":
                if self.state == "needs" and not sub:
                    # Answered in the terminal (an answer from the page is logged already).
                    # (Several questions answered from the page: Claude's own summary, here.)
                    if self.need and self.need["kind"] in ("question", "plan", "permission") \
                            and (not self.need.get("answered") or self.need.get("log_answers")):
                        self.add_log("you", answer_summary(self.need, tool, ev))
                    self.set_state("working")
            case "Stop":
                self.last_message = str(ev.get("last_assistant_message") or "")
                self.activity = ""
                self.subagents = 0
                # A scheduled wakeup makes it waiting, until a turn ends without one. Background
                # tasks don't (asked for on 2026-12-17): a dev server or a watch may never end,
                # and the turn is over all the same. Nor do jobs that repeat (2027-01-02: a check
                # every half hour kept its project's dot on for days): there is always a next one.
                # A turn that one of them started isn't to review either, or the dot would be back
                # at each run: what matters in it, the agent sends (mute-notify).
                crons = [c for c in ev.get("session_crons") or [] if isinstance(c, dict)]
                self.schedule = [str(c.get("prompt") or "") for c in crons if c.get("recurring") is True]
                once = len(crons) > len(self.schedule)
                if once and not self.pin:
                    self.pin = {"bucket": "waiting", "reason": "A scheduled wakeup", "by": "agent", "auto": True, "since": now()}
                elif not once and self.pin and self.pin.get("auto"):
                    self.pin = None
                self.set_state("done")
                if not (self.scheduled or self.on_schedule()):
                    self.seen = False
                self.scheduled = False
                first = next((ln for ln in self.last_message.splitlines() if ln.strip()), "Turn finished")
                self.add_log("agent", first)
                if self.queued:
                    asyncio.ensure_future(self.deliver_queued())
            case "StopFailure":
                self.set_need("error", f"The turn failed: {ev.get('error') or 'unknown error'}",
                              detail=str(ev.get("last_assistant_message") or ev.get("error_details") or ""))
            case "Interrupt":
                self.activity = ""
                if not (self.need and self.need.get("answered")):  # else logged when answered
                    self.add_log("you", "Interrupted it" if ev.get("reason") != "permission_denied"
                                 else "Denied the request")
                self.set_state("done")
                self.seen = self.interrupted = True
                # Its turn is over, as at Stop: what is queued goes, or it would wait there for ever.
                # But not into a prompt given back to be changed (scan). Stop sends it itself.
                self.held = 0.0 if self.stopping else now()
            case "SubagentStart":
                self.subagents += 1
            case "SubagentStop":
                self.subagents = max(0, self.subagents - 1)
            case "SessionEnd":
                self.end_agent(f"Claude exited ({ev.get('reason') or 'other'})")
        Bus.changed()

    def on_opencode(self, name: str, cid: str, ev: dict[str, Any]) -> None:
        """What mute's plugin in opencode says of the conversation on its screen. Its requests have
        an id, and are answered by it (answer_request), not with keys."""
        if name == "CommandDone":
            if (f := self.done.get(str(ev.get("id")))) and not f.done():
                f.set_result(str(ev.get("error") or ""))
            return
        if name == "SessionEnd":
            if self.hooks:
                self.end_agent("opencode exited")
            return
        started = not self.hooks
        self.hooks, self.agent, self.claude_id, self.transcript = True, "opencode", cid, ""
        if cid:
            self.resume = ""
        if ev.get("cwd"):
            self.cwd = str(ev["cwd"])
        tool, inp = str(ev.get("tool_name") or ""), ev.get("tool_input") if isinstance(ev.get("tool_input"), dict) else {}
        said = str(ev.get("last_assistant_message") or "")
        ask = {"request": str(ev.get("request") or ""), "in": str(ev.get("in") or cid), "why": str(ev.get("said") or "")[-2000:]}
        waits = self.need is not None and bool(self.need.get("request"))
        match name:
            case "SessionStart":
                if started and ev.get("source") == "startup":
                    if self.log and self.log[-1]["text"].startswith("opencode started ("):
                        self.log.pop()  # the scan saw it first
                    self.add_log("agent", "opencode started")
                self.activity, self.subagents = "", 0
                # Another conversation on its screen. The one mute knew, after a restart of mute's
                # or opencode's own, keeps what is known of it: the plugin says what changed.
                if self.state != "idle":
                    self.set_state("idle")
            case "UserPromptSubmit":
                self.pin, self.seen, self.held, self.interrupted = None, True, 0.0, False
                self.prompt = str(ev.get("prompt") or "")
                self.last_prompt = short(self.prompt, 500)
                self.add_log("you", self.last_prompt)
                if not waits:  # said to it while it waits for an answer: it still does
                    self.activity = "Thinking"
                    self.set_state("working")
            case "Working":
                if self.state != "working" and not waits:
                    self.pin, self.activity = None, "Thinking"
                    self.set_state("working")
            case "PreToolUse":
                # Not a background subagent's, still at work after the turn ended.
                if not waits and not (ev.get("agent_id") and self.state in ("done", "idle")):
                    self.set_state("working")
                    self.activity = describe_tool(tool, inp)
            case "PermissionRequest":
                self.set_need("permission", permission_title(tool, inp), tool=tool, input=inp, message=str(ev.get("message") or ""),
                              always=[str(x) for x in ev.get("always") or []], **ask)
            case "Question":
                qs = [q for q in ev.get("questions") or [] if isinstance(q, dict)]
                self.set_need("question", str((qs or [{}])[0].get("question") or "It has a question"), questions=qs, step=0,
                              review=[], answers={}, **ask)
            case "Elicitation":
                self.set_need("elicitation", str(ev.get("message") or "It asks for something"), url=ev.get("url"), **ask)
            case "Answered":
                if waits and self.need and self.need["request"] == ask["request"]:
                    if not self.need.get("answered"):  # in the terminal: from the page it is logged already
                        self.add_log("you", opencode_answer(self.need, ev))
                    self.set_state("working" if ev.get("busy") else "done")
            case "Stop":
                self.last_message, self.activity = said, ""
                self.set_state("done")
                self.seen = False
                self.add_log("agent", next((ln for ln in said.splitlines() if ln.strip()), "Turn finished"))
                if self.queued:
                    asyncio.ensure_future(self.deliver_queued())
            case "StopFailure":
                self.set_need("error", f"The turn failed: {ev.get('error') or 'unknown error'}", detail=said)
            case "Interrupt":
                self.activity = ""
                if not (self.log and self.log[-1]["text"] in ("Denied it", "Dismissed the question")):  # which ends its turn
                    self.add_log(*(("you", "Interrupted it") if ev.get("reason") == "user" else ("agent", "Its turn was cut off")))
                self.set_state("done")
                self.seen = ev.get("reason") == "user"
                self.held = 0.0 if self.stopping else now()  # what is queued goes (follow_held)

    # -- asking mute's plugin in opencode

    def has_plugin(self) -> bool:
        """Whether opencode's plugin is there to be asked, with a conversation on its screen."""
        return self.hooks and self.agent == "opencode" and bool(self.claude_id) and (self.asking is not None or now() - self.asked_at < 3)

    async def commands(self) -> list[dict[str, Any]]:
        """What the plugin is asked to do, as soon as there is something, or nothing after a while."""
        self.wake_plugin(False)  # a plugin started anew: the request the old one had open is dead
        if not self.asked:
            self.asking = mine = asyncio.get_running_loop().create_future()
            await asyncio.wait({mine}, timeout=25)
            if mine.done() and not mine.result():
                return []
            self.asking = None
        self.asked_at = now()
        asked, self.asked = self.asked, []
        return asked

    def wake_plugin(self, go: bool) -> None:
        """End the request the plugin has open: with what it is asked (go), or with nothing."""
        if self.asking and not self.asking.done():
            self.asking.set_result(go)
        if not go:
            self.asking = None

    async def ask_plugin(self, op: str, wait: float = 10, **what: Any) -> None:
        """Have the plugin do something; 409 with the reason when it can't."""
        if not self.has_plugin():
            raise web.HTTPConflict(text="opencode is out of reach just now: use its terminal.")
        i = os.urandom(6).hex()
        self.done[i] = asyncio.get_running_loop().create_future()
        ask = {"id": i, "op": op, "session": self.claude_id, **what}
        self.asked.append(ask)
        self.wake_plugin(True)
        try:
            error = await asyncio.wait_for(self.done[i], wait)
        except asyncio.TimeoutError:
            if ask in self.asked:
                self.asked.remove(ask)  # never fetched: it must not be done later
            raise web.HTTPConflict(text="opencode did not answer: look at its terminal.")
        finally:
            self.done.pop(i, None)
        if error:
            raise web.HTTPConflict(text=f"opencode refused: {error}")

    async def answer_request(self, need: dict[str, Any], action: str, index: int | None, text: str,
                             step: int | None, indices: list[int] | None) -> str:
        """Answer a permission or a form of opencode's, by its id. It asks its questions in one
        form, sent whole: they are gathered here one by one, then reviewed, as Claude's are."""
        kind, text = need["kind"], text.strip()
        where = {"in": need["in"], "request": need["request"]}
        if kind == "permission":
            decision = {"allow": "once", "always": "always", "deny": "reject"}.get(action)
            if not decision:
                raise web.HTTPBadRequest(text=f"Unknown action {action!r}.")
            if action == "always" and not need["always"]:
                raise web.HTTPConflict(text="opencode has no “always” for this one: allow it, or deny it.")
            ask = ("permission", {**where, "decision": decision, "message": text if action == "deny" else ""})
            said = {"allow": "Allowed it", "always": "Allowed from now on: " + ", ".join(need["always"]), "deny": "Denied it"}[action]
        elif action == "deny":
            ask, said = ("cancel", where), "Dismissed the question"
        elif kind == "question":
            qs, at = need["questions"], need["step"]
            if step is not None and step != at:
                raise web.HTTPConflict(text="It has moved on to another question: answer that one.")
            if at < len(qs):
                value, shown = form_value(qs[at], action, index, text, indices)
                need["answers"][str(qs[at]["key"])] = value
                need["review"] = [*need["review"][:at], [str(qs[at].get("header") or qs[at].get("question")), shown]]
                if len(qs) > 1:
                    need["step"] = at + 1
                    self.seen = True
                    Bus.changed()
                    return f"Answered: {shown}"
                said = f"Answered: {shown}"
            elif action != "submit":
                raise web.HTTPBadRequest(text="Submit the answers, or dismiss them.")
            else:
                said = "; ".join(f"{h}: {a}" for h, a in need["review"])
            ask = ("form", {**where, "answer": {k: v for k, v in need["answers"].items() if v is not None}})
        else:
            raise web.HTTPConflict(text="Answer this one in the terminal.")
        need["answered"] = {"action": action, "at": now()}
        try:
            await self.ask_plugin(ask[0], **ask[1])
        except web.HTTPException:
            need.pop("answered", None)
            raise
        self.seen = True
        self.add_log("you", said)
        Bus.changed()
        return said

    def end_agent(self, why: str) -> None:
        self.hooks = False
        self.agent = ""
        self.activity = ""
        self.subagents = 0
        self.pin = None
        self.set_state("idle")
        self.add_log("agent", why)

    def file_parts(self, text: str) -> list[str]:
        """The text, split around the paths of the files given to this session (keep_file), which
        are the odd ones."""
        return re.split(rf"({re.escape(str(STATE / 'files' / self.id))}/[A-Za-z0-9._-]+)", text)

    def on_schedule(self) -> bool:
        """Whether one of Claude's repeating jobs sent the prompt, rather than somebody. Its hook
        cuts a job's prompt at 1,000 characters, and then says by how many."""
        for job in self.schedule:
            start, cut, _ = job.rpartition("… [+") if CUT_PROMPT.search(job) else (job, "", "")
            a, b = squash(start), squash(self.prompt)
            if a and (b.startswith(a) if cut else a == b):
                return True
        return False

    def is_ours(self, prompt: str) -> bool:
        """Whether a prompt is the last message mute typed: with its files' paths, or [Image #1]."""
        parts = [re.escape(squash(x)) + (r"|\[Image#\d+\]" if i % 2 else "") for i, x in enumerate(self.file_parts(self.sent))]
        return bool(self.sent) and bool(re.fullmatch("".join(f"(?:{x})" for x in parts), squash(prompt)))

    async def type_message(self, text: str) -> None:
        """Type a message and enter it (once what is being typed is)."""
        async with self.typing:
            await self._type_message(text)

    async def _type_message(self, text: str) -> None:
        """Claude Code takes a path pasted on its own as an image, but one within other text as
        text, and then asks to read it: so files given to this session from the page are pasted
        one by one, and what is written around them apart."""
        if not self.term:
            return
        if self.has_plugin():  # handed to opencode itself, whatever is on its prompt line
            parts = self.file_parts(text)
            await self.ask_plugin("prompt", text=" ".join(x.strip() for x in parts[::2] if x.strip()), files=parts[1::2])
            return
        await self.set_aside()
        self.sent = text
        parts = self.file_parts(text)
        if len(parts) == 1 or "claude" not in (self.agent, self.fg_agent) or not self.term.bracketed_paste():
            await self.term.type_text(text)
            return
        for i, part in enumerate(parts):
            if part.strip():
                await self.term.type_text(part.strip() + " ", enter=False)
                await asyncio.sleep(0.5 if i % 2 else 0.1)  # it reads the file before it shows [Image #1]
        await self.term.type_text("")  # Enter

    # Interrupted before it said anything, Claude puts the prompt back in its box, where the next
    # message would be added to it. Stop takes it out, for the page to give it back on its line; any
    # other message sets it aside, as somebody may be changing it there (Esc, for a typo).

    async def take_back(self) -> dict[str, Any]:
        """The prompt out of Claude's box, as it was sent: {prompt, files}. {} when there is none:
        Claude had begun to answer. {left} when only its box has all of it (a picture given in the
        terminal). Ctrl+U clears a row of the box, or joins an empty one to the row above; unlike
        Ctrl+C, it does nothing to an empty box."""
        async with self.typing:
            if not self.term or not self.prompt or self.spoke or self.agent != "claude":
                return {}
            for _ in range(15):  # until its box is drawn: a slow computer takes a while
                if holds(prompt_box(self.term.lines()), self.prompt):
                    break
                await asyncio.sleep(0.1)
            else:
                return {}
            if not self.sent and re.search(r"\[Image #\d+\]", self.prompt):
                return {"left": True}
            rows = 2 * self.prompt.count("\n") + 2 * len(self.prompt) // max(10, self.term.size[0] - 6)
            for _ in range(rows + 10):
                await self.term.write(b"\x15")
                await asyncio.sleep(0.05)
                if not holds(prompt_box(self.term.lines()), self.prompt):
                    self.interrupted = False
                    break
            parts = self.file_parts(self.sent or self.prompt)
            return {"prompt": " ".join(x.strip(" ") for x in parts[::2] if x.strip(" ")),
                    "files": [{"name": Path(x).name, "path": x} for x in parts[1::2]]}

    async def set_aside(self) -> None:
        """Before a message is typed: Ctrl+S has Claude stash what its box holds, changes included,
        and put it back once the message is sent."""
        if not self.interrupted or not self.term or "claude" not in (self.agent, self.fg_agent) or not prompt_box(self.term.lines()):
            return
        await self.term.write(b"\x13")
        for _ in range(10):
            await asyncio.sleep(0.1)
            if not prompt_box(self.term.lines()):
                self.aside = True
                return
        if holds(prompt_box(self.term.lines()), self.prompt):
            raise web.HTTPConflict(text="Its box still has the message you interrupted: send or clear that first, in the terminal.")

    async def deliver_queued(self) -> None:
        await asyncio.sleep(0.5)
        async with self.typing:
            if not (self.queued and self.term and self.state in ("done", "idle")):
                return
            text, self.held = self.queued.pop(0), 0.0
            self.armed = True
            try:
                await self._type_message(text)
                self.add_log("you", f"(queued) {text}")
            except web.HTTPConflict as e:
                self.queued.insert(0, text)
                self.held = now()
                log.info("session %s (%s): a queued message waits: %s", self.id, self.label(), e.text)
        Bus.changed()

    def follow_held(self) -> None:
        """Interrupted in its terminal, with messages queued: they go once its box is free. Not
        while it has the prompt Claude gave back, or something typed there since: that is sent
        first, and they follow its turn."""
        if not self.held or not self.queued or not self.term or now() - self.held < 1 or self.typing.locked() or self.state not in ("done", "idle"):
            return
        box = prompt_box(self.term.lines()) if self.agent != "opencode" else ""
        if not box or not (holds(box, self.prompt) or self.last_input > self.held):
            self.held = 0.0
            asyncio.ensure_future(self.deliver_queued())

    def scan(self, procs: dict[int, tuple[int, int, int, str]]) -> None:
        """Called every couple of seconds with the process table."""
        if not self.shell_pid:
            try:
                self.shell_pid = int(pid_path(self.id).read_text().strip())
            except (OSError, ValueError):
                pass
        fg, fg_pid = "", 0
        p = procs.get(self.shell_pid)
        if p:
            _, pgid, tpgid, _ = p
            if tpgid > 0 and tpgid != pgid:
                fg_pid = tpgid
                leader = procs.get(tpgid) or next((q for q in procs.values() if q[1] == tpgid), None)
                fg = program_name(leader[3]) if leader else ""
                self.fg_args = leader[3] if leader else ""
        changed = fg != self.fg
        self.fg, self.fg_pid = fg, fg_pid
        agent = fg if fg in AGENTS else ""
        if agent != self.fg_agent:
            if self.fg_agent and not agent and not self.hooks and (self.agent or self.state != "idle"):
                self.end_agent(f"{self.fg_agent} exited")
            elif agent and not self.hooks:
                self.add_log("agent", f"{agent} started (read from the terminal)")
                self.set_state("idle")
                self.armed = self.prompted or asks_for_work(self.fg_args)
                self.prompted = False
            self.fg_agent = agent
            self.agent_since = now()
            changed = True
        if agent == "claude" and not self.hooks and fg_pid:
            # No hooks ([claude] hooks = false, or a Claude started without them) to say which
            # conversation runs here: Claude's own file for its pid does. A restart resumes it.
            try:
                cid = str(json.loads((CLAUDE_HOME / "sessions" / f"{fg_pid}.json").read_text())["sessionId"])
            except (OSError, ValueError, KeyError, TypeError):
                cid = ""
            if CONVO_ID.fullmatch(cid) and (cid != self.claude_id or self.resume):
                self.claude_id, self.resume = cid, ""
                changed = True
        if self.hooks:
            # Claude killed without a SessionEnd: the shell is back in the foreground.
            # (Anything else in the foreground may be a program Claude itself started.)
            self.fg_missing = self.fg_missing + 1 if p and not fg else 0
            if self.fg_missing >= 3:
                self.end_agent(f"{'Claude' if self.agent == 'claude' else self.agent} is no longer running")
                changed = True
        elif agent and now() - self.agent_since > 5:
            # No hooks: guess from the output, leaving out the start-up screen and the
            # echo of typing. Output now means working; quiet after working means it
            # stopped, for an answer or for good.
            quiet = now() - self.last_agent_output
            if self.armed and self.state not in ("needs", "working") and quiet < 3:
                self.set_state("working")
                self.activity = "Output in the terminal"
                changed = True
            elif self.state == "working" and quiet > 8:
                self.armed = False
                self.activity = ""
                self.set_state("done")
                self.seen = False
                self.add_log("agent", "Stopped writing to the terminal")
                changed = True
        self.follow_held()
        self.follow_question_step()
        if changed:
            Bus.changed()

    # -- answering from the page

    async def prompt_lines(self) -> list[str]:
        """The screen's lines from Claude's prompt on. One too tall for the screen scrolls: on a
        phone, under the page's own bar, no more than a few words of an option were left, which
        say nothing of the question asked, and every answer was refused (2026-12-29). Such a one
        is read whole, off a taller terminal (Term.peek)."""
        if not self.term:
            return []
        lines = self.term.lines()
        if prompt_cut(lines) and (whole := await self.term.peek(lambda seen: bool(prompt_foot(seen)))):
            return whole[last_rule(whole) + 1:]  # the conversation above it is on that one too
        return lines

    def follow_question_step(self, lines: list[str] | None = None) -> bool:
        """Which of several questions Claude's dialog shows, or its review, read off the screen
        into need["step"] (and need["review"]), so the page offers that one. True if it moved."""
        need = self.need
        if self.state != "needs" or not need or need.get("kind") != "question" or need.get("request") or not self.term:
            return False
        qs = [q for q in need.get("questions") or [] if isinstance(q, dict)]
        if len(qs) < 2:
            return False
        dlg = question_dialog(self.term.lines() if lines is None else lines)
        at = question_step(qs, dlg)
        review = dlg["review"] if at == len(qs) else []
        if at is None or (at, review) == (need.get("step"), need.get("review")):
            return False
        need["step"], need["review"] = at, review
        Bus.changed()
        return True

    async def follow_question(self) -> None:
        """After an answer from the page, the dialog shows the next question within a moment."""
        for pause in (0.3, 0.5, 1.0, 2.0):
            await asyncio.sleep(pause)
            if self.state != "needs" or self.follow_question_step(await self.prompt_lines()):
                return

    async def answer(self, action: str, index: int | None, text: str, step: int | None = None,
                     indices: list[int] | None = None, request: str = "") -> str:
        """Answer the prompt on screen with the keys a person would press. For Claude's
        questions, `step` is the one the page showed: refused if the dialog has moved on. So is an
        answer to another of opencode's requests than the one that waits now."""
        if self.answering:  # a second tap
            raise web.HTTPConflict(text="Your last answer is still on its way.")
        if request and self.need and request != self.need.get("request"):
            raise web.HTTPConflict(text="It has moved on to another request: answer that one.")
        self.answering = True
        try:
            return await self._answer(action, index, text, step, indices)
        finally:
            self.answering = False

    async def _answer(self, action: str, index: int | None, text: str, step: int | None, indices: list[int] | None) -> str:
        need = self.need
        if self.state != "needs" or not need or not self.term:
            raise web.HTTPConflict(text="Nothing is waiting for an answer.")
        if need.get("request"):
            return await self.answer_request(need, action, index, text, step, indices)
        lines = await self.prompt_lines()
        if self.state != "needs" or self.need is not need or not self.term:  # answered in the terminal meanwhile
            raise web.HTTPConflict(text="Nothing is waiting for an answer.")
        screen = "\n".join(lines)
        kind = need["kind"]
        keys: bytes | list[bytes]
        final = log_it = True  # the answer ends the prompt; it goes to the log as `said`
        # The dialog's numbered options, read off the screen: their number and order
        # change with the tool and the version ("1. Yes", "2. Yes, and always…", "4. No").
        options = {int(n): label.strip() for n, label in
                   re.findall(r"^\s*(?:❯\s*)?(\d)\.\s+(.+)$", screen, re.M)}

        def pick(pattern: str, fallback: bytes) -> bytes:
            n = next((n for n, label in sorted(options.items()) if re.match(pattern, label, re.I)), None)
            return str(n).encode() if n else fallback

        if kind == "permission":
            if not re.search(r"Do you want|proceed\?", screen):
                raise web.HTTPConflict(text="The permission prompt is not on screen; open the terminal.")
            keys = {"allow": pick(r"Yes\b", b"1"),
                    "always": pick(r"Yes, and (always|don['’]t ask)", b""),
                    "deny": pick(r"No\b", b"\x1b")}.get(action, b"")
            if action == "always" and not keys:  # for an edit, "switch to accept edits": more than was asked
                raise web.HTTPConflict(text="Claude has no “always” for this one: allow it, or pick another choice in the terminal.")
            said = {"allow": "Allowed it", "always": "Allowed it from now on", "deny": "Denied it"}.get(action, "")
        elif kind == "plan":
            if not options:
                raise web.HTTPConflict(text="The plan prompt is not on screen; open the terminal.")
            keys = {"allow": pick(r"Yes\b", b"1"), "deny": pick(r"No\b", b"\x1b")}.get(action, b"")
            said = {"allow": "Approved the plan", "deny": "Sent it back to planning"}.get(action, "")
        elif kind == "question":
            qs = [q for q in need.get("questions") or [] if isinstance(q, dict)]
            dlg = question_dialog(lines)
            at = question_step(qs, dlg)
            if at is None:
                raise web.HTTPConflict(text="The question is not on screen; open the terminal.")
            if step is not None and step != at:
                self.follow_question_step(lines)  # so the page shows that one
                raise web.HTTPConflict(text="It has moved on to another question: answer that one.")

            def entry(pattern: str, fallback: bytes) -> bytes:
                n = next((o["n"] for o in dlg["options"] if re.match(pattern, o["label"], re.I)), None)
                return str(n).encode() if n else fallback

            # Of several questions, only the review's Submit ends it, and Claude's summary of the
            # answers is what goes to the log (PostToolUse).
            final = len(qs) <= 1 or at == len(qs) or action == "deny"
            log_it = len(qs) <= 1 or action == "deny"
            if action == "deny":
                keys, said = b"\x1b", "Dismissed the question"
            elif at == len(qs):
                if action != "submit":
                    raise web.HTTPBadRequest(text="Submit the answers, or dismiss them.")
                keys, said = entry(r"Submit answers", b"1"), "Sent the answers"
            else:
                q = qs[at]
                opts = [o for o in q.get("options") or [] if isinstance(o, dict)]
                if q.get("multiSelect") and action in ("options", "option"):
                    # A number toggles its box and leaves the cursor; the last, unnumbered entry
                    # (Next, or Submit when it is the only question) goes on.
                    want = set(indices if indices is not None else [] if index is None else [index])
                    if any(not 0 <= i < len(opts) for i in want):
                        raise web.HTTPBadRequest(text="No such option.")
                    boxes = {o["n"]: o for o in dlg["options"] if o["checked"] is not None}
                    if any(i + 1 not in boxes for i in range(len(opts))):
                        raise web.HTTPConflict(text="The question is not on screen; open the terminal.")
                    keys = [str(i + 1).encode() for i in range(len(opts)) if (i in want) != boxes[i + 1]["checked"]]
                    cursor = next((o["n"] for o in dlg["options"] if o["cursor"]), 1)
                    last = max(o["n"] for o in dlg["options"])
                    keys += [b"\x1b[B"] * (0 if dlg["end_cursor"] else last - cursor + 1) + [b"\r"]
                    said = "Answered: " + (", ".join(str(opts[i].get("label", "")) for i in sorted(want)) or "nothing")
                elif action == "option" and index is not None and not q.get("multiSelect"):
                    if not 0 <= index < len(opts):
                        raise web.HTTPBadRequest(text="No such option.")
                    keys, said = str(index + 1).encode(), "Answered: " + str(opts[index].get("label", ""))
                elif action == "other" and text.strip() and not q.get("multiSelect"):
                    keys = entry(r"(Type something|Other)", str(len(opts) + 1).encode())
                    said = "Answered: " + short(text, 120)
                else:
                    raise web.HTTPBadRequest(text="Pick an option.")
        else:
            if action == "deny":
                keys, said = b"\x1b", "Dismissed it"
            else:
                raise web.HTTPConflict(text="Answer this one in the terminal.")
        if not keys:
            raise web.HTTPBadRequest(text=f"Unknown action {action!r}.")
        self.armed = True
        async with self.typing:  # a queued message must not land in the middle: a denial ends the turn
            for i, key in enumerate(keys if isinstance(keys, list) else [keys]):
                if i:
                    await asyncio.sleep(0.15)  # one at a time, as a person presses them
                await self.term.write(key)
            if text and (action == "other" or (kind in ("permission", "plan") and action == "deny")):
                await asyncio.sleep(0.4)
                await self.term.type_text(text)
        self.seen = True
        if final:
            need["answered"] = {"action": action, "at": now()}
            if log_it:
                self.add_log("you", said)
            else:
                need["log_answers"] = True
        else:
            asyncio.ensure_future(self.follow_question())
        Bus.changed()
        return said


# What a turn left with background tasks was pinned with until 2026-12-17; such a pin is dropped
# when the session is read back.
OLD_BG_PIN = re.compile(r"\d+ background task\(s\) running")
CUT_PROMPT = re.compile(r"… \[\+\d+ chars\]\s*$")  # the end of a job's prompt in the Stop hook, when it is long


def permission_title(tool: str, inp: dict[str, Any]) -> str:
    match tool:
        case "Bash":
            return "Run a command?"
        case "Edit" | "MultiEdit" | "Write" | "NotebookEdit":
            return f"Edit {os.path.basename(str(inp.get('file_path') or inp.get('notebook_path') or 'a file'))}?"
        case "WebFetch":
            return f"Fetch {short(inp.get('url'), 60)}?"
    return f"Use {tool}?"


# Claude's question dialog (AskUserQuestion), read off the screen, as Claude Code 2.1.348 draws
# it (2026-12-16). Several questions are tabs, one shown at a time ("Colour ✔  Pet  Fruit  Submit").
# In a single-choice one, a number answers and moves on, and "Type something else" takes typed
# text and Enter. In a multiple-choice one ("1. [✔] Apples"), a number toggles its box and leaves
# the cursor; the last, unnumbered entry (Next; Submit when it is the only question) goes on.
# Several questions end on a review ("Colour:  Blue", then "1. Submit answers", "2. Cancel").
# On a screen too short for it, the dialog scrolls: "↓ 2. Pears" at an edge, "↑ 8 more lines" under it.
DIALOG_OPTION = re.compile(r"^\s*(❯\s*)?(?:[↑↓]\s*)?(\d)\.\s+(?:\[(.)\]\s+)?(.+?)\s*$")
# The bar Claude (2.1.357) draws before each line of a question. On a phone's width the question
# wraps early, and a bar in the middle of its text hid it: answers from a phone were refused.
DIALOG_BAR = re.compile(r"^\s*[│┃▏▎]\s?")
# Above a prompt's last line, when the screen has no room for the whole of it: " ↑ 13 more lines · +3 more options".
PROMPT_CUT = re.compile(r"^\s*(?:[↑↓]\s*\d+ more lines?\b|\+\d+ more options?\b)")


def prompt_foot(lines: list[str]) -> list[str]:
    """The screen's last few lines when it ends with a prompt of Claude's ("… · esc to cancel",
    which wraps on a phone), else none."""
    shown = [line for line in lines if line.strip()][-5:]
    return shown if "esc to cancel" in " ".join(" ".join(shown).split()).lower() else []


def prompt_cut(lines: list[str]) -> bool:
    """Whether the screen ends with a prompt that it has no room for."""
    return any(PROMPT_CUT.match(line) for line in prompt_foot(lines))


def last_rule(lines: list[str]) -> int:
    """Where the rule Claude draws above a prompt is, -1 without one."""
    return max((i for i, line in enumerate(lines) if re.match(r"^\s*─{10,}\s*$", line)), default=-1)


def question_dialog(lines: list[str]) -> dict[str, Any]:
    """What the screen shows under Claude's last rule: its text (one line), its numbered entries
    (number, label, checked or None, under the cursor), whether the cursor is on the last,
    unnumbered entry, and a review's "Header: answer" lines."""
    region = lines[last_rule(lines) + 1:]
    options: list[dict[str, Any]] = []
    end_cursor, review = False, []
    for line in region:
        if m := DIALOG_OPTION.match(line):
            options.append({"n": int(m[2]), "label": m[4], "checked": None if m[3] is None else m[3] != " ",
                            "cursor": bool(m[1])})
        elif options and re.match(r"^\s*❯\s+\S", line):
            end_cursor = True
        if r := re.match(r"^\s{1,4}(\S[^:]{0,40}):\s{2,}(\S.*?)\s*$", line):
            review.append([r[1], r[2]])
    text = " ".join(DIALOG_BAR.sub(" ", line) for line in region)
    return {"text": " ".join(text.split()), "options": options, "end_cursor": end_cursor,
            "review": review}


def question_step(qs: list[dict[str, Any]], dlg: dict[str, Any]) -> int | None:
    """Which question the dialog shows (its index), len(qs) for the review of several, or None
    when it is not on screen. Its whole text first, then its start (a long one may be cut), then
    its options, when a short screen has scrolled the text away: only if they are one question's."""
    if len(qs) > 1 and any(o["label"].startswith("Submit answers") for o in dlg["options"]):
        return len(qs)
    texts = [" ".join(str(q.get("question") or "").split()) for q in qs]
    for cut in (None, 40):
        for i, t in enumerate(texts):
            if t and t[:cut] in dlg["text"]:
                return i
    if "esc to cancel" not in dlg["text"].lower():
        return None

    def fits(q: dict[str, Any]) -> bool:
        labels = [" ".join(str(o.get("label") or "").split()) for o in q.get("options") or [] if isinstance(o, dict)]
        shown = [o for o in dlg["options"] if o["n"] <= len(labels)]  # past them: "Type something else"
        return bool(shown) and all(labels[o["n"] - 1].startswith(o["label"]) for o in shown)  # a long label wraps

    those = [i for i, q in enumerate(qs) if fits(q)]
    return those[0] if len(those) == 1 else None


def squash(text: str) -> str:
    """Without its white space, so where a terminal wrapped it makes no difference."""
    return re.sub(r"\s+", "", text)


def prompt_box(lines: list[str]) -> str:
    """What is written in Claude's own box, squashed: between the last two rules, or from the top of
    a screen too short for all of it."""
    rules = [i for i, line in enumerate(lines) if re.match(r"\s*─{10,}", line)]
    if not rules:
        return ""
    box = squash("".join(lines[rules[-2] + 1 if len(rules) > 1 else 0:rules[-1]]))
    return box.removeprefix("❯") if box.startswith("❯") or len(rules) == 1 else ""


def holds(box: str, prompt: str) -> bool:
    """Whether the box has the prompt, or a part of it: a long one shows as [Pasted text #1 +5 lines]."""
    parts = re.split(r"\[Pastedtext#\d+(?:\+\d+lines)?\]", box)
    return bool(box) and bool(re.search(".*".join(re.escape(x) for x in parts), squash(prompt), re.S))


def plain_prompt(text: str) -> str:
    """A prompt as it was written: Claude Code puts tags around what was pasted, when it is long."""
    return re.sub(r'\n</pasted_content id="\w+">\n?', "", re.sub(r'\n*<pasted_content id="\w+">\n', "", text))


def form_value(q: dict[str, Any], action: str, index: int | None, text: str, indices: list[int] | None) -> tuple[Any, str]:
    """The answer to one question of an opencode form, as it takes it, and as the page shows it."""
    opts = [o for o in q.get("options") or [] if isinstance(o, dict)]
    picked = indices if indices is not None else [] if index is None else [index]
    if any(not 0 <= i < len(opts) for i in picked):
        raise web.HTTPBadRequest(text="No such option.")
    labels = [str(opts[i].get("label") or opts[i].get("value")) for i in sorted(set(picked))]
    values = [opts[i].get("value", opts[i].get("label")) for i in sorted(set(picked))]
    if q.get("multiSelect") and action in ("options", "option"):
        return values, ", ".join(labels) or "nothing"
    if action == "option" and len(values) == 1 and not q.get("multiSelect"):
        return values[0], labels[0]
    if action == "other" and text and q.get("custom"):
        if q.get("type") in ("number", "integer"):
            try:
                return (int if q["type"] == "integer" else float)(text), text
            except ValueError:
                raise web.HTTPBadRequest(text="It asks for a number.")
        return text, short(text, 120)
    raise web.HTTPBadRequest(text="Pick an option." if opts else "Type an answer.")


def opencode_answer(need: dict[str, Any], ev: dict[str, Any]) -> str:
    """What was answered in opencode's own terminal, for the log."""
    reply = {"once": "Allowed it", "always": "Allowed it from now on", "reject": "Denied it" if need["kind"] == "permission" else "Dismissed the question"}
    if isinstance(ev.get("answer"), dict):
        given = [", ".join(map(str, v)) if isinstance(v, list) else str(v) for v in ev["answer"].values()]
        return "Answered: " + short("; ".join(given), 200)
    return reply.get(str(ev.get("reply")), "Answered it")


def answer_summary(need: dict[str, Any], tool: str, ev: dict[str, Any]) -> str:
    if need["kind"] == "question":
        resp = ev.get("tool_response")
        answers = resp.get("answers") if isinstance(resp, dict) else None
        if isinstance(answers, dict) and answers:
            return "Answered: " + "; ".join(str(v) for v in answers.values())
        return "Answered the question"
    if need["kind"] == "plan":
        return "Approved the plan"
    return f"Allowed {tool}"


PS = shutil.which("ps")
if PS and os.path.basename(os.path.realpath(PS)) in ("busybox", "toybox"):  # Alpine's: no tpgid, no -p
    PS = None


def proc_table_linux() -> dict[int, tuple[int, int, int, str]]:
    """What ps would say, from /proc: a computer reached over SSH may have no ps (procps)."""
    procs: dict[int, tuple[int, int, int, str]] = {}
    for d in os.scandir("/proc"):
        if not d.name.isdigit():
            continue
        try:
            with open(f"/proc/{d.name}/stat", "rb") as f:
                stat = f.read().decode("utf-8", "replace")
            with open(f"/proc/{d.name}/cmdline", "rb") as f:
                cmd = f.read()
        except OSError:
            continue
        head, _, rest = stat.rpartition(")")
        fields = rest.split()  # state ppid pgrp session tty_nr tpgid ...
        if len(fields) < 6:
            continue
        args = cmd.rstrip(b"\0").replace(b"\0", b" ").decode("utf-8", "replace") or f"[{head.split('(', 1)[-1]}]"
        procs[int(d.name)] = (int(fields[1]), int(fields[2]), int(fields[5]), args)
    return procs


async def proc_table() -> dict[int, tuple[int, int, int, str]] | None:
    """pid -> (ppid, pgid, tpgid, command line), or None when it can't be read."""
    if not PS:
        return await asyncio.to_thread(proc_table_linux) if os.path.isdir("/proc") else None
    code, out, _ = await run(PS, "-A", "-o", "pid=,ppid=,pgid=,tpgid=,args=", timeout=10)
    if code != 0:
        return None
    procs: dict[int, tuple[int, int, int, str]] = {}
    for line in out.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4 and all(x.lstrip("-").isdigit() for x in parts[:4]):
            pid, ppid, pgid, tpgid = (int(x) for x in parts[:4])
            procs[pid] = (ppid, pgid, tpgid, parts[4] if len(parts) > 4 else "")
    return procs


def shell_waits(s: Session, procs: dict[int, tuple[int, int, int, str]] | None) -> bool:
    """Whether a session's shell is at its prompt, and not still in its profile, which may ask
    something: a command typed at a password prompt is a wrong password (2026-12-27: `claude
    --resume …` went to ubw's in every session, at the restart of the computer)."""
    if not s.term:
        return False
    if s.term.bracketed_paste():
        return True  # bash, zsh and fish ask for marked pastes at their prompt, and only there
    if not s.shell_pid:
        try:
            s.shell_pid = int(pid_path(s.id).read_text().strip())
        except (OSError, ValueError):
            return False
    if procs is None or any(p[0] == s.shell_pid for p in procs.values()):
        return False  # it runs something
    try:
        s.tty = s.tty or os.readlink(f"/proc/{s.shell_pid}/fd/0")
    except OSError:  # a Mac
        out = subprocess.run([PS or "ps", "-o", "tty=", "-p", str(s.shell_pid)], capture_output=True, text=True, check=False).stdout.strip()
        s.tty = f"/dev/{out}" if re.fullmatch(r"tty\w+|pts/\d+", out) else ""
    try:
        fd = os.open(s.tty, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            mode = termios.tcgetattr(fd)[3]
        finally:
            os.close(fd)
    except (OSError, termios.error):
        return False
    if not mode & termios.ICANON:
        return True  # its line editor has the terminal (an old bash, such as the Mac's)
    # A shell without a line editor, or with it turned off: nothing tells its prompt from a
    # profile that sleeps, but a password would not be echoed.
    known = os.path.basename(SHELL) in ("bash", "zsh", "fish")
    return bool(mode & termios.ECHO) and now() - s.command_since > (10 if known else 0.3)


async def command_loop() -> None:
    """Type what a new session is to run once its shell is at its prompt: at once most of the
    time, or when the person has answered what its profile asks."""
    while True:
        waiting = [s for s in Session.all.values() if s.command]
        if not waiting:
            await asyncio.sleep(0.1)
            continue
        procs = None
        if any(s.term and not s.term.bracketed_paste() for s in waiting):
            procs = await proc_table()
        for s in waiting:
            try:  # one session must not keep the others from starting
                if not s.term or not s.command or not shell_waits(s, procs):
                    continue
                command, s.command = s.command, ""
                log.info("session %s (%s): its shell was ready after %.1f s; running %s", s.id, s.label(), now() - s.command_since, short(command, 120))
                await asyncio.wait_for(s.term.write(command.encode() + b"\r"), 20)
            except Exception:  # noqa: BLE001
                s.command = ""
                log.warning("session %s (%s): could not start what it was to run", s.id, s.label(), exc_info=True)
            Bus.changed()
        await asyncio.sleep(0.15 if any(now() - s.command_since < 10 for s in waiting) else 1)


async def scan_loop() -> None:
    global AVAILABLE
    looked = 0.0
    while True:
        if now() - looked > 15:
            looked = now()
            if (agents := agents_here()) != AVAILABLE:
                AVAILABLE = agents
                Bus.changed(save=False)
        await asyncio.sleep(2)
        procs = await proc_table()
        if procs is None:
            continue
        for s in list(Session.all.values()):
            s.scan(procs)
        # Previews follow the output of busy sessions.
        if any(s.term and s.term.pending for s in Session.all.values()):
            Bus.changed(save=False)


# ---------------------------------------------------------------- notifications (the bell)

NOTES: list[dict[str, Any]] = []  # oldest first
NOTES_KEEP = 300


def add_note(title: str, body: str = "", url: str = "", source: str = "mute", session: str = "",
             project: str = "", push: bool = True, kind: str = "") -> dict[str, Any]:
    """Post to the bell. A note still unread after a while is pushed to ntfy (if `push`)."""
    note = {"id": format(int(now() * 1e6), "x"), "t": now(), "title": short(title, 200),
            "body": str(body or "")[:2000], "url": str(url or "")[:2000], "source": source,
            "session": session, "project": project, "read": False, "push": push, "pushed": 0.0,
            "kind": kind}
    NOTES.append(note)
    del NOTES[:-NOTES_KEEP]
    log.info("note %s from %s%s%s: %s", note["id"], source, f", session {session}" if session else "",
             f", project {project}" if project else "", note["title"])
    Bus.changed()
    return note


def settle_notes(session: str = "", project: str = "", kind: str = "") -> None:
    """Mark notes read once what they are about is over (the session closed, the question
    answered, the project deleted), so they leave the bell's count and are not pushed.
    With `session`: that session's notes. With `project` alone: the project's own notes,
    not its sessions'. With `kind`: only notes of that kind."""
    changed = 0
    for n in NOTES:
        if n["read"] or (kind and n.get("kind") != kind):
            continue
        if session and n.get("session") != session:
            continue
        if not session and (not project or n.get("project") != project or n.get("session")):
            continue
        n["read"] = True
        changed += 1
    if changed:
        log.info("notes: %d marked read (%s)", changed, f"session {session}" if session else f"project {project}" + (f", {kind}" if kind else ""))
        Bus.changed()


async def waiting_loop() -> None:
    """Post to the bell when a session has been waiting on the person for a while."""
    while True:
        await asyncio.sleep(20)
        after = float(CONFIG["notify"].get("waiting_after_minutes") or 0)
        if after <= 0:
            continue
        for s in list(Session.all.values()):
            if s.bucket() == "needs" and not s.notified and now() - s.since > after * 60:
                s.notified = now()
                add_note(f"{s.label()} is waiting on you", (s.need or {}).get("title", ""),
                         source="mute", session=s.id, project=s.project, kind="waiting")


def note_link(note: dict[str, Any]) -> str:
    """Where tapping the pushed notification should go."""
    if note["url"]:
        return note["url"]
    base = str(CONFIG["ntfy"].get("public_url") or "").rstrip("/")
    if not base:
        return ""
    if note["session"]:
        return f"{base}/#/inbox/{note['session']}"
    return f"{base}/#/project/{note['project']}" if note["project"] else f"{base}/"


# [ntfy] quiet_start and quiet_end (asked for on 2026-12-17; 17:00 to 08:00 unless set, both ""
# for none): no push between them, in this computer's local time; minutes after midnight, read
# once in main(). A note that comes due then waits in the bell, and is pushed when they end if it
# is still unread.
QUIET: tuple[int, int] | None = None


def quiet_hours(cfg: dict[str, Any]) -> tuple[int, int] | None:
    """"22:00" or "2200" (or a TOML time, 22:00:00 unquoted) as minutes; both "": none."""
    def minutes(key: str) -> int | None:
        v = cfg.get(key)
        if v in (None, ""):
            return None
        if isinstance(v, datetime.time):
            return v.hour * 60 + v.minute
        m = re.fullmatch(r"\s*(\d{1,2}):?(\d{2})\s*", v) if isinstance(v, str) else None
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            raise ValueError(f"{key} = {v!r}: expected a time such as \"22:00\"")
        return int(m[1]) * 60 + int(m[2])
    start, end = minutes("quiet_start"), minutes("quiet_end")
    if (start is None) != (end is None):
        raise ValueError('quiet_start and quiet_end go together: set both, or both to "" for no quiet hours')
    return None if start is None or start == end else (start, end)


def is_quiet(t: float | None = None) -> bool:
    if not QUIET:
        return False
    local = time.localtime(now() if t is None else t)
    minute, (start, end) = local.tm_hour * 60 + local.tm_min, QUIET
    return start <= minute < end if start < end else minute >= start or minute < end  # past midnight


def hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


# Pushing to the phone turns off with a switch in the bell (asked for on 2026-12-19, rather than
# the config and a restart): SETTINGS["push"] is False while off. Turned back on, SETTINGS
# ["push_since"] is when: notes posted before then are never pushed, so what piled up meanwhile
# doesn't all reach the phone at once. Notes still collect in the bell either way.
def push_after() -> float:
    try:
        return float(CONFIG["ntfy"].get("push_after_minutes") or 0)
    except (TypeError, ValueError):
        return 0


def push_target() -> tuple[str, str] | None:
    """[ntfy] push_url, a topic's address as in `subscribe`: the server's, and the topic."""
    m = re.fullmatch(r"(https?://[^\s/?#]+(?:/[^\s/?#]+)*)/([A-Za-z0-9_-]{1,64})/?", str(CONFIG["ntfy"].get("push_url") or "").strip())
    return (m[1], m[2]) if m else None


def push_on() -> bool:
    return SETTINGS.get("push") is not False


def push_view() -> dict[str, Any]:
    """What the bell's switch shows: `on` as set from the page, and `why` the config rules
    pushes out whatever it says."""
    cfg = CONFIG["ntfy"]
    why = ("push_after_minutes = 0 in the config" if push_after() <= 0 else
           "" if push_target() else
           "push_url in the config is not a topic's address, such as https://ntfy.sh/my_topic" if cfg.get("push_url") else
           "push_cmd is no longer used, set push_url in the config" if cfg.get("push_cmd") else
           "no push_url in the config")
    return {"on": push_on(), "why": why, "after": push_after(),
            "quiet": f"{hhmm(QUIET[0])}–{hhmm(QUIET[1])}" if QUIET else ""}


async def push_note(server: str, topic: str, note: dict[str, Any]) -> tuple[str, bool]:
    """Publish a note to an ntfy topic, tagged "mute" so that ntfy_loop doesn't read it back: what
    went wrong ("" if nothing did), and whether it may work later."""
    import aiohttp

    where = f"@{note['host']}" if note.get("host") else ""
    msg = {"topic": topic, "title": f"🤖 mute{where} · {note['title']}", "message": note["body"] or note["title"], "tags": ["mute"]}
    if link := note_link(note):
        msg["click"] = link
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as http:
            # To the server's root, as JSON: the topic's own address takes the title as a header,
            # which can't hold an emoji. A redirect followed would become a GET, and a 200.
            async with http.post(f"{server}/", json=msg, allow_redirects=False) as resp:
                if resp.status == 200:
                    return "", False
                said = (await resp.content.read(2000)).decode(errors="replace")
                return short(f"{resp.status} {said}", 200), resp.status not in (400, 413)  # those two are about this note
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError) as e:
        return short(str(e) or type(e).__name__, 200), True


async def push_loop() -> None:
    """Send notes nobody has read to ntfy, so they reach the phone when the page isn't open. When
    ntfy can't be reached (no network yet, as a laptop wakes up), they wait for a later round."""
    wait = again = 0.0
    while True:
        await asyncio.sleep(20)
        after, target = push_after(), push_target()
        if after <= 0 or not target or not push_on() or now() < again:
            continue
        since = float(SETTINGS.get("push_since") or 0)
        quiet = is_quiet()
        for note in list(NOTES):
            if note["read"] or not note["push"] or note["pushed"] or note["t"] < since or now() - note["t"] < after * 60:
                continue
            if quiet:
                if not note.get("held"):
                    note["held"] = now()
                    log.info("note %s: quiet hours, pushed at %s if still unread", note["id"], hhmm(QUIET[1]))
                    Bus.changed()
                continue
            error, retry = await push_note(*target, note)
            if retry:
                wait = min(max(wait * 2, 20), 600)
                again = now() + wait
                log.warning("note %s: pushing to ntfy failed (%s); again in %ds", note["id"], error, wait)
                break
            wait = 0
            note["pushed"] = now()
            if error:
                note["push_error"] = error
                log.warning("note %s: ntfy refused it (%s)", note["id"], error)
            else:
                log.info("note %s: unread for %g min, pushed to ntfy%s", note["id"], after,
                         " after quiet hours" if note.get("held") else "")
            Bus.changed()


async def ntfy_loop(url: str) -> None:
    """Follow an ntfy topic and post its messages to the bell (not the ones mute pushed)."""
    import aiohttp

    url = url.rstrip("/")
    since = ""
    backoff = 1
    while True:
        try:
            timeout = aiohttp.ClientTimeout(total=None, sock_read=90)
            async with aiohttp.ClientSession(timeout=timeout) as http:
                async with http.get(f"{url}/json" + (f"?since={since}" if since else "")) as resp:
                    resp.raise_for_status()
                    log.info("ntfy: following %s%s", url, f" from message {since}" if since else "")
                    backoff = 1
                    async for raw in resp.content:
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if msg.get("event") != "message":
                            continue
                        since = str(msg.get("id") or since)
                        log.debug("ntfy: message %s on %s%s", msg.get("id"), url, " (mute's own, skipped)" if "mute" in (msg.get("tags") or []) else "")
                        if "mute" in (msg.get("tags") or []):
                            continue
                        link = msg.get("click") or next(
                            (a.get("url") for a in msg.get("actions") or [] if a.get("url")), "")
                        add_note(msg.get("title") or msg.get("topic") or "ntfy", msg.get("message", ""),
                                 url=link, source="ntfy", push=False)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001 - keep following through network trouble
            log.warning("ntfy %s: %s; again in %ds", url, e or type(e).__name__, backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 60)


# ---------------------------------------------------------------- projects and GitHub

PROJECTS: dict[str, dict[str, Any]] = {}
STAGES = ["plan", "build", "pr", "ci", "review", "merged"]


def project_sessions(pid: str) -> list[Session]:
    """In their order: the page shows them so, and a drag sets it."""
    return sorted((s for s in Session.all.values() if s.project == pid), key=lambda s: s.order)


def project_view(p: dict[str, Any]) -> dict[str, Any]:
    sessions = project_sessions(p["id"])
    buckets = [s.bucket() for s in sessions]
    gh = p.get("gh") or {}
    checks = gh.get("checks") or {}
    if gh.get("state") == "MERGED":
        stage = "merged"
    elif gh.get("number"):
        if checks.get("pending") or checks.get("fail"):
            stage = "ci"
        elif gh.get("draft"):  # not up for review yet, whatever reviewDecision says
            stage = "pr"
        elif checks.get("total") or gh.get("review"):
            stage = "review"
        else:
            stage = "pr"
    elif any(b in ("working", "needs") for b in buckets) or any(s.agent or s.fg_agent for s in sessions):
        stage = "build"
    else:
        stage = "plan"
    needs = [s for s in sessions if s.bucket() == "needs"]
    if needs:
        holder, blocker = "you", needs[0].need["title"] if needs[0].need else "It needs you"
    elif "working" in buckets:
        s = next(s for s in sessions if s.bucket() == "working")
        holder, blocker = "agent", s.activity or "Working"
    elif any(b == "done" and not s.seen for s, b in zip(sessions, buckets)):
        holder, blocker = "you", "A turn finished: have a look"
    elif "waiting" in buckets or checks.get("pending") or (gh.get("review") == "REVIEW_REQUIRED" and not gh.get("draft")):
        s = next((s for s in sessions if s.bucket() == "waiting"), None)
        holder = "external"
        blocker = (s.pin or {}).get("reason") if s else ("CI running" if checks.get("pending") else "Waiting on review")
    elif stage == "merged":
        holder, blocker = "done", "Merged"
    else:
        holder, blocker = "idle", "Nothing running" if not sessions else "Idle"
    events = list(p.get("log") or []) + [e for s in sessions for e in s.log]
    fresh = [e for e in events if e["t"] > p.get("seen_at", 0)]
    last = max(events, key=lambda e: e["t"]) if events else None
    return {**{k: v for k, v in p.items() if k != "log"}, "stage": stage, "holder": holder,
            "blocker": blocker or "", "sessions": [s.id for s in sessions],
            "new_events": len(fresh), "last_event": last}


def new_project(body: dict[str, Any]) -> dict[str, Any]:
    pid = format(int(now() * 1000), "x")
    while pid in PROJECTS:
        pid = format(int(pid, 16) + 1, "x")
    p = {"id": pid, "name": "", "goal": "", "repo": "", "github": "", "branch": "", "pr": 0,
         "wake": False, "created": now(), "seen_at": now(), "gh": None, "gh_error": "", "build": None, "log": [],
         "parent": "", "order": now(), "color": ""}
    update_project(p, body)
    PROJECTS[pid] = p
    return p


def typed_folder(value: Any) -> str:
    """A folder as it was typed, or "": from the home folder unless it starts with / or ~, as the
    suggestions take it (complete_folder); one picked from those ends in /."""
    text = str(value or "").strip()
    return os.path.normpath(os.path.join(Path.home(), os.path.expanduser(text))) if text else ""


def need_folder(folder: str, make: bool) -> None:
    """The folder of a project or a session is there, or made when that was asked for (the page
    offers it: another computer, or a container, starts with none)."""
    if os.path.isdir(folder):
        return
    if not make:
        raise web.HTTPBadRequest(text=f"No such folder: {folder}")
    try:
        os.makedirs(folder)
    except OSError as e:
        raise web.HTTPConflict(text=f"{folder} could not be made: {e.strerror}") from None
    log.info("made the folder %s", folder)


def update_project(p: dict[str, Any], body: dict[str, Any]) -> None:
    for key in ("name", "goal"):
        if key in body:
            p[key] = str(body[key] or "").strip()[:500 if key == "goal" else 80]
    if "repo" in body:
        repo = typed_folder(body["repo"])
        if repo:
            need_folder(repo, body.get("mkdir") is True)
        p["repo"] = repo
        if not repo:  # what came from the old folder goes with it, in the reply already
            p["branch"] = ""
            p["github"] = p.get("github_set") or ""
    if "github" in body:
        gh = str(body["github"] or "").strip()
        if gh and not re.fullmatch(r"[\w.-]+/[\w.-]+", gh):
            raise web.HTTPBadRequest(text="GitHub repo must look like owner/name")
        p["github_set"] = gh
    if "pr" in body:
        try:
            p["pr"] = max(0, int(body["pr"] or 0))
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text="PR must be a number")
    if "wake" in body:
        p["wake"] = bool(body["wake"])
    if "parent" in body:
        parent = str(body["parent"] or "")
        if parent and parent not in PROJECTS:
            raise web.HTTPBadRequest(text="No such parent project")
        up = parent
        while up:  # a project cannot go inside itself or one of its own sub-projects
            if up == p["id"]:
                raise web.HTTPBadRequest(text="A project cannot go inside itself or its own sub-project")
            up = PROJECTS.get(up, {}).get("parent", "")
        p["parent"] = parent
    if "order" in body:
        try:
            p["order"] = float(body["order"])
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text="order must be a number")
    if "color" in body:  # shown on its folder in the explorer; "" for none
        p["color"] = body_color(body)
    if body.get("seen"):
        p["seen_at"] = now()
    if not p["name"]:
        p["name"] = os.path.basename(p["repo"].rstrip("/")) or "Untitled project"


def project_folder(pid: str) -> str:
    """Where a project's sessions start: its own folder, or else its nearest ancestor's. A
    sub-project left without one works in its parent's, and follows it when that changes.
    Its branch and PR are its own folder's only, so a sub-project does not repeat its parent's."""
    seen: set[str] = set()
    while pid in PROJECTS and pid not in seen:
        seen.add(pid)
        if PROJECTS[pid].get("repo"):
            return PROJECTS[pid]["repo"]
        pid = PROJECTS[pid].get("parent", "")
    return ""


def project_log(p: dict[str, Any], who: str, text: str) -> None:
    p.setdefault("log", []).append({"t": now(), "who": who, "text": short(text, 400)})
    del p["log"][:-LOG_KEEP]


async def git_info(path: str) -> tuple[str, str]:
    """The folder's current branch and its GitHub owner/name, read locally."""
    _, branch, _ = await run("git", "-C", path, "rev-parse", "--abbrev-ref", "HEAD", timeout=10)
    _, remote, _ = await run("git", "-C", path, "remote", "get-url", "origin", timeout=10)
    m = re.search(r"github\.com[:/]+([^/\s]+)/([^/\s]+?)(?:\.git)?/?$", remote.strip())
    return branch.strip(), f"{m.group(1)}/{m.group(2)}" if m else ""


def check_verdict(item: dict[str, Any]) -> str:
    if item.get("__typename") == "StatusContext":
        state = str(item.get("state") or "")
        return {"SUCCESS": "pass", "FAILURE": "fail", "ERROR": "fail"}.get(state, "pending")
    if item.get("status") != "COMPLETED":
        return "pending"
    return "pass" if item.get("conclusion") in ("SUCCESS", "NEUTRAL", "SKIPPED") else "fail"


def gh_change(old: dict[str, Any] | None, new: dict[str, Any] | None) -> str:
    """What changed on the pull request, in words, or "" if nothing worth saying."""
    if not new:
        return ""
    n = f"PR #{new['number']}"
    if not old or old.get("number") != new.get("number"):
        return f"Found {n}: {new['title']}"
    if new["state"] != old.get("state"):
        return f"{n} was {new['state'].lower()}"
    if new["state"] == "OPEN" and bool(new.get("draft")) != bool(old.get("draft")):
        return f"{n} went back to draft" if new.get("draft") else f"{n} is ready for review"
    oc, nc = old.get("checks") or {}, new.get("checks") or {}
    if nc.get("total") and (oc.get("pending") or oc.get("fail") != nc.get("fail") or not oc.get("total")) \
            and not nc.get("pending"):
        if nc.get("fail"):
            names = ", ".join(c["name"] for c in new.get("failing", [])[:3])
            return f"CI failed on {n}: {names}"
        return f"CI passed on {n} ({nc['pass']} of {nc['total']})"
    if new.get("review") != old.get("review") and new.get("review"):
        return f"Review on {n}: {new['review'].replace('_', ' ').lower()}"
    return ""


def iso_time(text: Any) -> float:
    """GitHub's 2026-12-16T13:24:22Z as epoch seconds; 0 if it isn't one."""
    try:
        return datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


async def poll_build(p: dict[str, Any]) -> None:
    """The branch's newest run started by hand (workflow_dispatch: Run workflow, `gh workflow
    run`), shown in the project's strip (asked for on 2026-12-16). Only shown: no note, no
    log line, no Wake. A failure to read it leaves it out quietly; the PR's error says enough."""
    gh = p.get("gh") or {}
    branch = gh.get("branch") if p.get("pr") and gh.get("branch") else p.get("branch") or ""
    if not GH or not p.get("github") or not branch or branch in ("main", "master", "HEAD"):
        p["build"] = None
        return
    fields = "databaseId,number,attempt,workflowName,displayTitle,status,conclusion,createdAt,startedAt,updatedAt,headSha,url"
    code, out, _ = await run(GH, "run", "list", "-R", p["github"], "--branch", branch, "--event", "workflow_dispatch",
                             "--limit", "1", "--json", fields, timeout=40)
    try:
        runs = json.loads(out) if code == 0 else None
    except ValueError:
        runs = None
    if runs is None:
        return  # keep what was shown: GitHub hiccups now and then
    if not runs or not isinstance(runs[0], dict):
        p["build"] = None
        return
    r = runs[0]
    status, conclusion = str(r.get("status") or ""), str(r.get("conclusion") or "")
    if status != "completed":
        verdict = "pending"
    elif conclusion in ("success", "neutral", "skipped"):
        verdict = "pass"
    elif conclusion == "cancelled":
        verdict = "cancelled"
    else:
        verdict = "fail"
    head = ""
    if p.get("repo") and branch == p.get("branch"):
        _, head, _ = await run("git", "-C", p["repo"], "rev-parse", "HEAD", timeout=10)
    sha = str(r.get("headSha") or "")
    p["build"] = {
        "workflow": r.get("workflowName") or r.get("displayTitle") or "build", "title": r.get("displayTitle") or "",
        "number": r.get("number"), "attempt": r.get("attempt") or 1, "url": r.get("url") or "",
        "status": status, "conclusion": conclusion, "verdict": verdict, "branch": branch,
        "sha": sha, "head": head.strip(), "old": bool(sha and head.strip() and sha != head.strip()),
        "started": iso_time(r.get("startedAt") or r.get("createdAt")), "updated": iso_time(r.get("updatedAt")),
        "checked": now(),
    }


async def poll_project(p: dict[str, Any]) -> None:
    if p.get("repo"):
        branch, github = await git_info(p["repo"])
        p["branch"] = branch
        p["github"] = p.get("github_set") or github
        gone = not os.path.isdir(p["repo"])
        # A worktree whose folder went (deleted by hand) stays one: Delete still cleans up git's record of it.
        p["worktree_of"] = (p.get("worktree_of") or "") if gone else await main_worktree(p["repo"])
        p["repo_real"] = os.path.realpath(p["repo"])  # what a worktree's worktree_of is compared with
        p["worktrees"] = 0 if gone or p["worktree_of"] else await count_worktrees(p["repo"])  # a main clone's
    else:  # no folder (or no longer one): nothing to read a branch from
        p["branch"] = ""
        p["github"] = p.get("github_set") or ""
        p["worktree_of"] = p["repo_real"] = ""
        p["worktrees"] = 0
    await poll_pr(p)
    await poll_build(p)


# The newest state of each pull request, by its URL, whichever project read it last. Several
# projects can watch one PR (two checkouts on its branch, sub-projects in the same folder): a
# change is one note in the bell, not one per project (asked for on 2026-12-16). Each project
# still logs it and wakes its own sessions. An entry nobody read again for a while is dropped.
PR_SEEN: dict[str, dict[str, Any]] = {}


def pr_news(gh: dict[str, Any], mine: dict[str, Any] | None) -> str:
    """What changed on the pull request since any project last read it, in words, or "": what
    the bell says, once for every project that watches it. `mine` is this project's last read,
    used when no other project has read the PR lately (after a restart, say)."""
    stale = now() - max(600, GH_POLL * 5)
    for url in [u for u, seen in PR_SEEN.items() if seen.get("checked", 0) < stale]:
        del PR_SEEN[url]
    if not gh.get("url"):
        return gh_change(mine, gh)
    seen = PR_SEEN.get(gh["url"]) or mine
    PR_SEEN[gh["url"]] = gh
    return gh_change(seen, gh)


async def poll_pr(p: dict[str, Any]) -> None:
    target = str(p["pr"]) if p.get("pr") else (p.get("branch") or "")
    if not GH or not p["github"] or not target or target in ("main", "master", "HEAD"):
        p["gh"], p["gh_error"] = None, ""
        return
    fields = "number,title,url,state,isDraft,reviewDecision,statusCheckRollup,headRefName,mergedAt"
    code, out, err = await run(GH, "pr", "view", target, "-R", p["github"], "--json", fields, timeout=40)
    if code != 0:
        p["gh"] = None
        p["gh_error"] = "" if "no pull requests found" in err else short(err, 200)
        return
    try:
        data = json.loads(out)
    except ValueError:
        return
    items = [i for i in data.get("statusCheckRollup") or [] if isinstance(i, dict)]
    verdicts = [(i, check_verdict(i)) for i in items]
    checks = {"total": len(items), **{k: sum(1 for _, v in verdicts if v == k) for k in ("pass", "fail", "pending")}}
    gh = {
        "number": data.get("number"), "title": data.get("title", ""), "url": data.get("url", ""),
        "state": data.get("state", ""), "draft": data.get("isDraft", False),
        "review": data.get("reviewDecision") or "", "branch": data.get("headRefName", ""),
        "checks": checks,
        "items": [{"name": i.get("name") or i.get("context") or "check", "verdict": v,
                   "url": i.get("detailsUrl") or i.get("targetUrl") or "",
                   "workflow": i.get("workflowName") or ""} for i, v in verdicts],
        "failing": [{"name": i.get("name") or i.get("context") or "check",
                     "url": i.get("detailsUrl") or i.get("targetUrl") or ""} for i, v in verdicts if v == "fail"],
        "checked": now(),
    }
    change = gh_change(p.get("gh"), gh)
    news = pr_news(gh, p.get("gh"))
    p["gh"], p["gh_error"] = gh, ""
    if change:
        log.info("project %s (%s): %s", p["id"], p["name"], change)
        project_log(p, "github", change)
    if news and not news.startswith("Found"):
        add_note(f"{p['name']}: {news}", gh["title"], url=gh["url"], source="mute", project=p["id"])
    if change and p.get("wake") and not change.startswith("Found"):
        await wake_agents(p, change)


async def wake_agents(p: dict[str, Any], change: str) -> None:
    """Tell the project's idle Claude sessions what changed, which starts a new turn."""
    for s in project_sessions(p["id"]):
        if s.hooks and s.term and s.state in ("done", "idle") and s.bucket() in ("waiting", "done"):
            await s.term.type_text(f"[mute] {change}. Carry on from there.")
            project_log(p, "mute", f"Woke {s.label()} with: {change}")


async def gh_loop() -> None:
    while True:
        for p in list(PROJECTS.values()):
            if p.get("repo") or p.get("github_set"):
                before = p.get("gh_error") or ""
                try:
                    await poll_project(p)
                except Exception as e:  # noqa: BLE001 - one project must not stop the others
                    p["gh_error"] = short(e, 200)
                    log.warning("project %s (%s): GitHub check crashed", p["id"], p["name"], exc_info=True)
                if (p.get("gh_error") or "") != before:  # said once, not every minute
                    if p.get("gh_error"):
                        log.warning("project %s (%s): GitHub check failed: %s", p["id"], p["name"], p["gh_error"])
                    else:
                        log.info("project %s (%s): GitHub check works again", p["id"], p["name"])
        Bus.changed()
        await asyncio.sleep(GH_POLL)


# ---------------------------------------------------------------- worktrees

# One branch of a repo, one project, one folder: a git worktree beside the repo's main clone,
# <repo>-worktrees/<branch>, made by New worktree and removed with its project (asked for on
# 2026-12-16, instead of keeping a_, b_ and c_ copies of one repo by hand). The branch stays.

def git_env() -> dict[str, str]:
    """git that never waits for a password: ssh would ask on the terminal mute runs in."""
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0",
            "GIT_SSH_COMMAND": os.environ.get("GIT_SSH_COMMAND") or "ssh -o BatchMode=yes"}


async def git(path: str, *args: str, timeout: float = 30, data: bytes | None = None) -> tuple[int, str, str]:
    return await run("git", "-C", path, *args, timeout=timeout, env=git_env(), data=data)


async def main_worktree(path: str) -> str:
    """The main clone that `path`, a linked worktree, belongs to; "" when it is not one."""
    code, out, _ = await git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", "--git-dir", timeout=10)
    lines = out.split("\n")
    if code != 0 or len(lines) < 2:
        return ""
    common, own = os.path.normpath(lines[0]), os.path.normpath(lines[1])
    if common == own or os.path.basename(common) != ".git":  # the main clone itself, or a bare repo's
        return ""
    return os.path.realpath(os.path.dirname(common))


async def repo_main(p: dict[str, Any]) -> str:
    """The main clone of the repo a project's folder is in: worktrees go beside it."""
    if not p.get("repo"):
        raise web.HTTPBadRequest(text="This project has no folder of its own")
    code, out, err = await git(p["repo"], "rev-parse", "--show-toplevel", timeout=10)
    if code != 0:
        raise web.HTTPBadRequest(text=f"Its folder is not in a git repo: {short(err.strip(), 200)}")
    top = out.strip()
    if os.path.realpath(p["repo"]) == os.path.realpath(top):
        top = p["repo"]  # as the project spells it: git gives /private/tmp for /tmp on a Mac
    return await main_worktree(p["repo"]) or top


def worktree_root(main: str) -> str:
    return os.path.join(os.path.dirname(main), os.path.basename(main) + "-worktrees")


def worktree_folder(main: str, branch: str) -> str:
    return os.path.join(worktree_root(main), re.sub(r"[^\w.-]+", "-", branch).strip("-.") or "branch")


async def default_base(main: str) -> str:
    """What a new branch starts from: origin's default branch."""
    code, out, _ = await git(main, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", timeout=10)
    if code == 0 and out.strip():
        return out.strip()
    for ref in ("origin/main", "origin/master"):
        if (await git(main, "rev-parse", "--verify", "--quiet", ref, timeout=10))[0] == 0:
            return ref
    return "HEAD"


async def fetch_origin(main: str) -> str:
    """Fetch origin's branches; what went wrong, or ""."""
    code, _, err = await git(main, "fetch", "--prune", "origin", timeout=90)
    return "" if code == 0 else short(err.strip() or "git fetch failed", 300)


async def api_project_branches(request: web.Request) -> web.Response:
    """The repo's branches, for New worktree: local, origin's, and where each is checked out."""
    p = get_project(request)
    main = await repo_main(p)
    fetch_error = await fetch_origin(main)
    _, refs, _ = await git(main, "for-each-ref", "--sort=-committerdate", "--format=%(refname)",
                           "refs/heads", "refs/remotes/origin", timeout=20)
    _, listed, _ = await git(main, "worktree", "list", "--porcelain", timeout=20)
    at: dict[str, str] = {}
    path = ""
    for line in listed.splitlines():
        if line.startswith("worktree "):
            path = line[len("worktree "):]
        elif line.startswith("branch refs/heads/"):
            at[line[len("branch refs/heads/"):]] = path
    branches: dict[str, dict[str, Any]] = {}
    for ref in refs.split():
        if ref.startswith("refs/heads/"):
            name, kind = ref[len("refs/heads/"):], "local"
        elif ref.startswith("refs/remotes/origin/") and ref != "refs/remotes/origin/HEAD":
            name, kind = ref[len("refs/remotes/origin/"):], "remote"
        else:
            continue
        b = branches.setdefault(name, {"name": name, "local": False, "remote": False, "at": at.get(name, "")})
        b[kind] = True
    return web.json_response({"main": main, "root": worktree_root(main), "base": await default_base(main),
                              "fetch_error": fetch_error, "branches": list(branches.values())[:500],
                              "include": await worktree_includes(main)})


# What a new worktree gets from the main clone (issue #1, 2026-12-18): Claude Code's convention, a
# .worktreeinclude at the repo's root in gitignore syntax, lists it, and only what matches it and is
# gitignored is copied (an .env, a toolchain kept out of git); what the checkout brought stays. Claude
# does this for its own worktrees, and so does the hook that makes them in the user's Claude settings
# (~/.claude/hooks/worktree.py, which also names its folders by worktree_folder's rule: the two change
# together). A toolchain can be 15 GB, on laptops short of disk: it is cloned (APFS's clonefile, a
# reflink on btrfs or XFS), which takes almost no room, and copied plainly only up to WORKTREE_COPY_MAX
# a path (the user chose 100 MB, the same day).
WORKTREE_COPY_MAX = 100 * 1024 * 1024


async def worktree_includes(main: str) -> list[str]:
    """What .worktreeinclude has a new worktree copy: paths relative to the main clone, a folder
    ending in /, none inside another."""
    listing = os.path.join(main, ".worktreeinclude")
    if not os.path.isfile(listing):
        return []

    async def untracked(*which: str) -> list[str]:  # a folder whose whole content is listed, as one
        code, out, _ = await git(main, "ls-files", "-z", "--others", "--ignored", "--directory", *which, timeout=60)
        return [x for x in out.split("\0") if x] if code == 0 else []

    wanted, ignored = await untracked(f"--exclude-from={listing}"), await untracked("--exclude-standard")
    whole = set(ignored)
    folders = [x for x in ignored if x.endswith("/")]
    picked: set[str] = set()
    for w in wanted:
        if w in whole or any(w.startswith(d) for d in folders):
            picked.add(w)
        elif w.endswith("/"):  # a folder listed, only part of which is ignored
            picked.update(x for x in ignored if x.startswith(w))
    return sorted(x for x in picked if not any(y != x and y.endswith("/") and x.startswith(y) for y in picked))


async def fs_type(path: str) -> str:
    """The type of the file system `path` is on, from `mount` (macOS): apfs, hfs, smbfs…"""
    _, out, _ = await run("mount", timeout=10)
    real, best, kind = os.path.realpath(path), "", ""
    for line in out.splitlines():
        m = re.match(r"^.+? on (.+) \(([^,)]+)", line)
        if m and (real == m[1] or real.startswith(m[1].rstrip("/") + "/")) and len(m[1]) > len(best):
            best, kind = m[1], m[2].strip()
    return kind


async def can_clone(main: str, folder: str) -> bool:
    """Whether files of `main` can be cloned into `folder`: one volume, one that clones. (On macOS,
    cp -c copies plainly where it can't clone, so the volume's type is asked first.)"""
    try:
        if os.stat(main).st_dev != os.stat(folder).st_dev:
            return False
    except OSError:
        return False
    if sys.platform == "darwin":
        return await fs_type(folder) == "apfs"
    probe = os.path.join(folder, f".mute-clone-probe-{os.getpid()}")
    try:
        with open(probe, "wb") as f:
            f.write(b"x")
        return (await run("cp", "--reflink=always", probe, probe + "-2", timeout=10))[0] == 0
    except OSError:
        return False
    finally:
        for x in (probe, probe + "-2"):
            with contextlib.suppress(OSError):
                os.unlink(x)


def tree_bytes(path: str, limit: int) -> int:
    """The bytes in a file or folder (apparent sizes), counted until past `limit`."""
    if not os.path.isdir(path) or os.path.islink(path):
        return os.lstat(path).st_size
    total = 0
    for top, _, names in os.walk(path):
        for name in names:
            with contextlib.suppress(OSError):
                total += os.lstat(os.path.join(top, name)).st_size
            if total > limit:
                return total
    return total


def remove_path(path: str) -> None:
    """A copy that failed halfway: what of it is there."""
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path, ignore_errors=True)
    else:
        with contextlib.suppress(OSError):
            os.unlink(path)


async def copy_includes(main: str, folder: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """Copy what .worktreeinclude lists from the main clone into the new worktree at `folder`: what
    was copied ({path, how: cloned | copied}) and what was not ({path, why})."""
    copied: list[dict[str, str]] = []
    skipped: list[dict[str, str]] = []
    paths = await worktree_includes(main)
    clones = bool(paths) and await can_clone(main, folder)
    mac = sys.platform == "darwin"
    for rel in paths:
        name = rel.rstrip("/")
        src, dst = os.path.join(main, name), os.path.join(folder, name)
        if os.path.lexists(dst):
            skipped.append({"path": rel, "why": "already there"})
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
        except OSError as e:
            skipped.append({"path": rel, "why": short(e.strerror or e, 100)})
            continue
        if clones:
            code, _, err = await run_until("cp", *(["-cRp"] if mac else ["-a", "--reflink=always"]), src, dst,
                                           deadline=asyncio.get_running_loop().time() + 1800)
            if code == 0:
                copied.append({"path": rel, "how": "cloned"})
                continue
            log.warning("worktree %s: %s not cloned: %s", folder, rel, short(err.strip(), 300))
            await asyncio.to_thread(remove_path, dst)
        try:
            size = await asyncio.to_thread(tree_bytes, src, WORKTREE_COPY_MAX)
        except OSError as e:
            skipped.append({"path": rel, "why": short(e.strerror or e, 100)})
            continue
        if size > WORKTREE_COPY_MAX:
            skipped.append({"path": rel, "why": f"over {WORKTREE_COPY_MAX // 1024 // 1024} MB, and this disk can't clone it"})
            continue
        code, _, err = await run_until("cp", "-Rp" if mac else "-a", src, dst, deadline=asyncio.get_running_loop().time() + 600)
        if code == 0:
            copied.append({"path": rel, "how": "copied"})
        else:
            await asyncio.to_thread(remove_path, dst)
            skipped.append({"path": rel, "why": short(err.strip() or "cp failed", 150)})
    return copied, skipped


def copies_text(copied: list[dict[str, str]], skipped: list[dict[str, str]]) -> str:
    """A worktree's copies, for its project's log."""
    done = ", ".join(c["path"] + (" (cloned)" if c["how"] == "cloned" else "") for c in copied)
    left = "; ".join(f"{s['path']}: {s['why']}" for s in skipped)
    return " · ".join(x for x in (f"Copied from the main clone (.worktreeinclude): {done}" if done else "",
                                  f"Not copied: {left}" if left else "") if x)


async def api_project_worktree(request: web.Request) -> web.Response:
    """A worktree for a branch, and a project in it: inside the repo's project, or beside the
    worktree project it was asked from."""
    p = get_project(request)
    body = await body_json(request)
    branch = str(body.get("branch") or "").strip()
    if not branch or branch.startswith("-"):
        raise web.HTTPBadRequest(text="Which branch?")
    main = await repo_main(p)
    code, out, _ = await git(main, "check-ref-format", "--branch", branch, timeout=10)
    if code != 0:
        raise web.HTTPBadRequest(text=f"git does not take {branch!r} as a branch name")
    branch = out.strip()
    folder = worktree_folder(main, branch)
    if os.path.exists(folder):
        raise web.HTTPConflict(text=f"{tilde(folder)} already exists")
    fetch_error = await fetch_origin(main)
    local = (await git(main, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}", timeout=10))[0] == 0
    remote = (await git(main, "show-ref", "--verify", "--quiet", f"refs/remotes/origin/{branch}", timeout=10))[0] == 0
    if local:
        args, how = ["worktree", "add", folder, branch], f"the branch {branch}"
    elif remote:
        args, how = ["worktree", "add", "--track", "-b", branch, folder, f"origin/{branch}"], f"origin's {branch}"
    else:
        base = await default_base(main)  # not tracked: a push must not go to the base's branch
        args, how = ["worktree", "add", "--no-track", "-b", branch, folder, base], f"a new branch {branch} from {base}"
    try:
        os.makedirs(worktree_root(main), exist_ok=True)
    except OSError as e:
        raise web.HTTPConflict(text=f"{worktree_root(main)}: {e.strerror}") from None
    code, _, err = await git(main, *args, timeout=300)
    if code != 0:
        with contextlib.suppress(OSError):
            os.rmdir(worktree_root(main))  # only if it is still empty
        raise web.HTTPConflict(text=short(err.strip() or "git worktree add failed", 500))
    try:
        copied, skipped = await copy_includes(main, folder)
    except Exception as e:  # noqa: BLE001 — the worktree is made: it gets its project all the same
        log.exception("worktree %s: copying what .worktreeinclude lists failed", folder)
        copied, skipped = [], [{"path": ".worktreeinclude", "why": short(e, 150)}]
    parent = p.get("parent", "") if p.get("worktree_of") else p["id"]
    child = new_project({"name": str(body.get("name") or "").strip() or branch, "repo": folder, "parent": parent})
    log.info("project %s (%s) created in a worktree of %s: %s", child["id"], child["name"], main, how)
    project_log(child, "you", f"Created in a worktree of {tilde(main)}: {how}")
    if copied or skipped:
        log.info("worktree %s: %s", folder, copies_text(copied, skipped))
        project_log(child, "you", copies_text(copied, skipped))
    await refresh(child)
    view = project_view(child)
    view["copied"], view["skipped"] = copied, skipped
    if fetch_error:
        view["warning"] = f"Not fetched from origin, so origin's branches may be old: {fetch_error}"
    return web.json_response(view)


def worktree_list(out: str) -> list[dict[str, Any]]:
    """`git worktree list --porcelain`, as dicts: the main clone first."""
    entries: list[dict[str, Any]] = []
    e: dict[str, Any] | None = None
    for line in [*out.splitlines(), ""]:
        if not line:
            if e:
                entries.append(e)
            e = None
            continue
        key, _, value = line.partition(" ")
        if key == "worktree":
            e = {"path": value, "branch": "", "head": "", "detached": False, "locked": False, "prunable": ""}
        elif e is None:
            continue
        elif key == "HEAD":
            e["head"] = value[:12]
        elif key == "branch":
            e["branch"] = value.removeprefix("refs/heads/")
        elif key in ("detached", "locked", "bare"):
            e[key] = True
        elif key == "prunable":
            e["prunable"] = value or "its folder is gone"
    return entries


async def linked_worktrees(main: str) -> list[dict[str, Any]]:
    """The main clone's linked worktrees (not the clone itself)."""
    code, out, err = await git(main, "worktree", "list", "--porcelain", timeout=30)
    if code != 0:
        raise web.HTTPBadRequest(text=f"git could not list its worktrees: {short(err.strip(), 200)}")
    return worktree_list(out)[1:]


async def count_worktrees(folder: str) -> int:
    """How many linked worktrees a main clone has; 0 for anything else."""
    if not os.path.isdir(os.path.join(folder, ".git")):
        return 0
    code, out, _ = await git(folder, "worktree", "list", "--porcelain", timeout=30)
    return max(0, len(worktree_list(out)) - 1) if code == 0 else 0


async def recount_worktrees(main: str) -> None:
    """After a removal or a prune: the count the repo's projects show."""
    real, n = os.path.realpath(main), await count_worktrees(main)
    for q in PROJECTS.values():
        if q.get("repo") and not q.get("worktree_of") and os.path.realpath(q["repo"]) == real:
            q["worktrees"] = n
    Bus.changed()


async def repo_of(p: dict[str, Any]) -> str:
    """The main clone of a project's repo, also when it is a worktree whose folder is gone."""
    if p.get("repo") and not os.path.isdir(p["repo"]) and p.get("worktree_of") and os.path.isdir(p["worktree_of"]):
        return p["worktree_of"]
    return await repo_main(p)


async def find_worktree(p: dict[str, Any], path: str) -> tuple[str, dict[str, Any]]:
    """The main clone and the linked worktree at `path`, which must be one of the project's repo's."""
    main = await repo_of(p)
    want = os.path.realpath(os.path.expanduser(str(path or "")))
    for e in await linked_worktrees(main):
        if os.path.realpath(e["path"]) == want:
            return main, e
    raise web.HTTPNotFound(text=f"{tilde(str(path))} is not a worktree of {tilde(main)}")


def sessions_inside(folder: str) -> list[Session]:
    real = os.path.realpath(folder)
    return [s for s in Session.all.values() if not s.closing and s.cwd
            and (os.path.realpath(s.cwd) == real or os.path.realpath(s.cwd).startswith(real + os.sep))]


def projects_in(folder: str) -> list[dict[str, Any]]:
    real = os.path.realpath(folder)
    return [q for q in PROJECTS.values() if q.get("repo") and os.path.realpath(q["repo"]) == real]


# What a worktree takes on the disk (asked for on 2026-12-17: some laptops run low), by real
# path: (when, bytes). du is slow on a big build tree, so it runs when asked and is kept.
SIZES: dict[str, tuple[float, int]] = {}

# What removing a folder frees, on a Mac (issue #1, 2026-12-18): du counts the blocks a file shares
# with a clone, and a worktree's toolchain cloned from the main clone (copy_includes) showed 15 GB
# where removing it frees 1 MB. APFS knows each file's own: ATTR_CMNEXT_PRIVATESIZE, "the number of
# bytes that are not trapped inside a clone or snapshot, and which would be freed immediately if the
# file were deleted" (getattrlist(2)). Summed over the folder, in a Python of its own so that the
# deadline can kill it; a hard link counts once, as in du; a file it can't read counts its blocks.
# (Two clones of each other both inside the folder count only what differs, though both go.)
# Elsewhere, and if this fails, du.
PRIVATE_SIZE = r"""
import ctypes, os, struct, sys
libc = ctypes.CDLL(None, use_errno=True)
getattrlist = libc.getattrlist
getattrlist.argtypes = [ctypes.c_char_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
getattrlist.restype = ctypes.c_int
class AttrList(ctypes.Structure):
    _fields_ = [("bitmapcount", ctypes.c_ushort), ("reserved", ctypes.c_uint16), ("commonattr", ctypes.c_uint32),
                ("volattr", ctypes.c_uint32), ("dirattr", ctypes.c_uint32), ("fileattr", ctypes.c_uint32),
                ("forkattr", ctypes.c_uint32)]
WANT = AttrList(5, 0, 0, 0, 0, 0, 0x8)  # ATTR_BIT_MAP_COUNT; forkattr read as extended: ATTR_CMNEXT_PRIVATESIZE
OPTIONS = 0x20 | 0x1                    # FSOPT_ATTR_CMN_EXTENDED | FSOPT_NOFOLLOW
buf = ctypes.create_string_buffer(64)
total, seen = 0, set()
for top, _, names in os.walk(sys.argv[1]):
    for name in names:
        path = os.path.join(top, name)
        try:
            st = os.lstat(path)
        except OSError:
            continue
        if st.st_nlink > 1:
            if (st.st_dev, st.st_ino) in seen:
                continue
            seen.add((st.st_dev, st.st_ino))
        if getattrlist(os.fsencode(path), ctypes.byref(WANT), buf, 64, OPTIONS) == 0:
            length, size = struct.unpack_from("<Iq", buf.raw)  # u_int32 length, then an off_t
            total += size if length >= 12 else st.st_blocks * 512
        else:
            total += st.st_blocks * 512
print(total)
"""


async def run_until(*args: str, deadline: float) -> tuple[int | None, str, str]:
    """Run a program, killed at `deadline` (the loop's time): its exit code (None when it could not
    start or was killed), stdout and stderr."""
    wait = max(0.1, deadline - asyncio.get_running_loop().time())
    try:
        proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    except OSError as e:
        return None, "", str(e)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), wait)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        return None, "", "took too long"
    return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def folder_size(path: str) -> int | None:
    """What removing `path` would free: APFS's private sizes on a Mac, else du -sk. Both killed 110 s
    from now (another computer's answer must beat the controller's 120)."""
    deadline = asyncio.get_running_loop().time() + 110
    size = None
    if sys.platform == "darwin":
        code, out, err = await run_until(sys.executable, "-I", "-c", PRIVATE_SIZE, path, deadline=deadline)
        try:
            size = int(out.strip()) if code == 0 else None
        except ValueError:
            pass
        if size is None:
            log.warning("size of %s: the private sizes could not be read (%s); du instead", path, short(err.strip(), 200))
    if size is None:
        _, out, _ = await run_until("du", "-sk", path, deadline=deadline)
        try:
            size = int(out.split()[0]) * 1024  # also when du could not read everything: it still adds up the rest
        except (IndexError, ValueError):
            return None
    SIZES[os.path.realpath(path)] = (now(), size)
    return size


async def remove_worktree_at(main: str, folder: str, close: bool = False, discard: bool = False) -> dict[str, Any]:
    """Remove a linked worktree of `main`; its branch stays. Refused while sessions run in it,
    unless `close` (they are closed), and while it has uncommitted changes, unless `discard`
    (asked for on 2026-12-17, an opt-in). A folder already gone (deleted by hand) leaves only
    git's record of it, which is pruned."""
    real = os.path.realpath(folder)
    if not os.path.isdir(folder):
        await git(main, "worktree", "prune", timeout=60)
        with contextlib.suppress(OSError):
            os.rmdir(worktree_root(main))
        log.info("worktree %s of %s: its folder was gone already; git's record of it pruned", folder, main)
        return {"folder": folder, "gone": True, "closed": [], "discarded": 0, "freed": None}
    inside = sessions_inside(folder)
    if inside and not close:
        raise web.HTTPConflict(text=f"Close what runs in its worktree first: {', '.join(s.label() for s in inside)}")
    code, changed, err = await git(folder, "status", "--porcelain", timeout=120)
    if code != 0:
        raise web.HTTPConflict(text=f"git could not tell whether it has changes: {short(err.strip(), 300)}")
    n = len(changed.strip().splitlines()) if changed.strip() else 0
    if n and not discard:
        raise web.HTTPConflict(text=f"Its worktree has {n} uncommitted change{'s' if n != 1 else ''}: "
                                    "commit or stash them, or tick Discard them")
    closed = [s.label() for s in inside]
    for s in inside:
        await s.kill()
    if inside:
        await asyncio.sleep(0.5)  # what ran there lets go of it
    code, _, err = await git(main, "worktree", "remove", *(["--force"] if n else []), folder, timeout=600)
    if code != 0 and not n and "submodule" in err:
        # git removes a worktree with submodules only with --force; this one has no changes
        code, _, err = await git(main, "worktree", "remove", "--force", folder, timeout=600)
    if code != 0:
        raise web.HTTPConflict(text=f"git would not remove it: {short(err.strip(), 300)}")
    with contextlib.suppress(OSError):
        os.rmdir(worktree_root(main))  # the last one: the -worktrees folder goes too
    freed = SIZES.pop(real, (0, None))[1]
    log.info("worktree %s of %s removed%s%s", folder, main,
             f", {n} uncommitted change{'s' if n != 1 else ''} discarded" if n else "",
             f"; closed {', '.join(closed)}" if closed else "")
    return {"folder": folder, "gone": False, "closed": closed, "discarded": n, "freed": freed}


async def remove_worktree(p: dict[str, Any], close: bool = False, discard: bool = False) -> dict[str, Any]:
    """Remove a project's worktree (Delete project with "Also remove its worktree")."""
    folder = p.get("repo") or ""
    main = await repo_of(p) if folder else ""
    if not main or not any(os.path.realpath(e["path"]) == os.path.realpath(folder) for e in await linked_worktrees(main)):
        raise web.HTTPBadRequest(text="Its folder is not a git worktree")
    result = await remove_worktree_at(main, folder, close, discard)
    log.info("project %s (%s): its worktree removed", p["id"], p["name"])
    return result


async def api_worktrees(request: web.Request) -> web.Response:
    """Every linked worktree of the project's repo, for the repo's Worktrees card: its branch,
    the project working there, what runs in it, its size when measured lately. A list, so that
    another computer's project ids come back as id@host (tag_ids)."""
    p = get_project(request)
    main = await repo_of(p)
    items = []
    for e in await linked_worktrees(main):
        exists = os.path.isdir(e["path"])
        used = projects_in(e["path"])
        size = SIZES.get(os.path.realpath(e["path"])) if exists else None
        items.append({**e, "main": main, "exists": exists, "project": used[0]["id"] if used else "",
                      "running": len(sessions_inside(e["path"])) if exists else 0,
                      "size": size[1] if size else None, "measured": size[0] if size else None})
    n = len(items)
    if not p.get("worktree_of") and p.get("worktrees") != n and os.path.realpath(p.get("repo") or "") == os.path.realpath(main):
        p["worktrees"] = n
        Bus.changed()
    return web.json_response(items)


async def api_worktree_info(request: web.Request) -> web.Response:
    """What removing the worktree at ?path= would do: what runs in it, its uncommitted changes."""
    p = get_project(request)
    main, e = await find_worktree(p, request.query.get("path", ""))
    folder = e["path"]
    info: dict[str, Any] = {"path": folder, "main": main, "branch": e["branch"], "exists": os.path.isdir(folder),
                            "inside": [], "changes": 0, "sample": [], "project": "", "size": None}
    used = projects_in(folder)
    info["project"] = used[0]["id"] if used else ""
    if info["exists"]:
        info["inside"] = [s.label() for s in sessions_inside(folder)]
        code, changed, _ = await git(folder, "status", "--porcelain", timeout=120)
        lines = changed.strip().splitlines() if code == 0 and changed.strip() else []
        info["changes"], info["sample"] = len(lines), [short(x, 120) for x in lines[:6]]
        size = SIZES.get(os.path.realpath(folder))
        info["size"] = size[1] if size else None
    return web.json_response(info)


async def api_worktree_size(request: web.Request) -> web.Response:
    p = get_project(request)
    _, e = await find_worktree(p, request.query.get("path", ""))
    size = await folder_size(e["path"]) if os.path.isdir(e["path"]) else 0
    return web.json_response({"path": e["path"], "size": size})


async def api_worktree_remove(request: web.Request) -> web.Response:
    """Remove a worktree no project works in, from the repo's Worktrees card."""
    p = get_project(request)
    body = await body_json(request)
    main, e = await find_worktree(p, str(body.get("path") or ""))
    used = projects_in(e["path"])
    if used:
        raise web.HTTPConflict(text=f"{used[0]['name']} works there: delete that project, with its worktree")
    result = await remove_worktree_at(main, e["path"], bool(body.get("close")), bool(body.get("discard")))
    await recount_worktrees(main)
    return web.json_response(result)


async def api_worktree_prune(request: web.Request) -> web.Response:
    """Forget the worktrees whose folders are gone (git worktree prune)."""
    p = get_project(request)
    main = await repo_of(p)
    before = [e["path"] for e in await linked_worktrees(main) if e["prunable"]]
    code, _, err = await git(main, "worktree", "prune", timeout=60)
    if code != 0:
        raise web.HTTPConflict(text=f"git worktree prune failed: {short(err.strip(), 300)}")
    with contextlib.suppress(OSError):
        os.rmdir(worktree_root(main))
    after = {e["path"] for e in await linked_worktrees(main)}
    pruned = [x for x in before if x not in after]
    log.info("worktrees of %s pruned: %s", main, ", ".join(pruned) or "none")
    await recount_worktrees(main)
    return web.json_response({"pruned": pruned})


# ---------------------------------------------------------------- plugins

PLUGINS_DIR = ROOT / "plugins"
PLUGIN_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
PLUGIN_KEYS = ("enabled", "path")  # what mute reads of a [plugins.<name>] table; the rest is the plugin's


class Plugin:
    """A plugin, as its plugin.py sees it: setup(plugin) is called once, before mute starts.

    A plugin is a folder (plugins/<name> in mute, or `path`) loaded when the config has a
    [plugins.<name>] table. Its plugin.py adds what the server does; its static/plugin.js
    and static/plugin.css, served at /plugins/<name>/, add what the page shows (see
    mute.register in static/app.js). Either may be missing."""

    def __init__(self, name: str, path: Path, config: dict[str, Any]) -> None:
        self.name = name
        self.path = path
        self.config = config  # its [plugins.<name>] table, without enabled and path
        self.log = logging.getLogger(f"mute.{name}")
        self.state_dir = STATE / "plugins" / name  # made on first use, by the plugin
        self.page: dict[str, Any] = {}  # handed to the page's script as mute.config(name)
        self.routes: list[web.RouteDef] = []
        self.tasks: list[Callable[[], Awaitable[None]]] = []
        self.startups: list[Callable[[], Awaitable[None]]] = []
        self.shutdowns: list[Callable[[], Awaitable[None]]] = []

    def route(self, method: str, path: str, handler: Callable[[web.Request], Awaitable[web.StreamResponse]]) -> None:
        """An API route, at /api/plugins/<name><path>."""
        self.routes.append(web.route(method, f"/api/plugins/{self.name}{path}", handler))

    def task(self, fn: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
        """A coroutine run from startup until mute stops (it is cancelled then)."""
        self.tasks.append(fn)
        return fn

    def on_startup(self, fn: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
        self.startups.append(fn)
        return fn

    def on_shutdown(self, fn: Callable[[], Awaitable[None]]) -> Callable[[], Awaitable[None]]:
        self.shutdowns.append(fn)
        return fn

    def notify(self, title: str, body: str = "", url: str = "") -> None:
        """A note in the bell, pushed to the phone like any other when nobody reads it."""
        add_note(title, body, url=url, source=self.name)

    @staticmethod
    def changed() -> None:
        """Send the page a new snapshot (what a plugin keeps in `page` included)."""
        Bus.changed()

    def static(self) -> Path | None:
        folder = self.path / "static"
        return folder if folder.is_dir() else None

    def view(self) -> dict[str, Any]:
        folder = self.static()
        files = {kind: f"/plugins/{self.name}/plugin.{kind}" for kind in ("js", "css")
                 if folder and (folder / f"plugin.{kind}").is_file()}
        return {"name": self.name, "script": files.get("js", ""), "style": files.get("css", ""), "page": self.page}


PLUGINS: dict[str, Plugin] = {}
PLUGIN_ERRORS: list[str] = []  # told in the bell once mute has started


def load_plugins() -> None:
    """The plugins the config names, each set up; one that fails is left out, and said so."""
    tables = CONFIG.get("plugins") or {}
    for name, table in tables.items():
        if not isinstance(table, dict) or table.get("enabled") is False:
            continue
        if not PLUGIN_NAME.match(name):
            PLUGIN_ERRORS.append(f"[plugins.{name}]: a plugin's name is lowercase letters, digits, - and _")
            continue
        path = Path(str(table.get("path") or PLUGINS_DIR / name)).expanduser()
        plugin = Plugin(name, path, {k: v for k, v in table.items() if k not in PLUGIN_KEYS})
        main = path / "plugin.py"
        try:
            if main.is_file():
                spec = importlib.util.spec_from_file_location(f"mute_plugin_{name.replace('-', '_')}", main)
                if spec is None or spec.loader is None:
                    raise ImportError(f"cannot load {main}")
                module = importlib.util.module_from_spec(spec)
                sys.modules[spec.name] = module
                spec.loader.exec_module(module)
                setup = getattr(module, "setup", None)
                if callable(setup):
                    setup(plugin)
            elif plugin.static() is None:
                raise FileNotFoundError(f"{tilde(str(path))} has neither plugin.py nor static/")
        except Exception as e:  # noqa: BLE001 - a broken plugin must not keep mute from starting
            log.error("plugin %s: not loaded from %s: %s", name, tilde(str(path)), e, exc_info=not isinstance(e, (OSError, ValueError)))
            PLUGIN_ERRORS.append(f"Plugin {name} is not loaded: {short(e, 300)}")
            continue
        PLUGINS[name] = plugin
        log.info("plugin %s loaded from %s", name, tilde(str(path)))


# ---------------------------------------------------------------- what changed

# The folder of a project or a session as git sees it: the files changed since the last commit,
# those changed since the branch left origin's default branch, and each one's diff (asked for on
# 2026-12-21, to review an agent's work from the page, on a phone too). It only reads.

CHANGES_MAX = 300           # files listed for each of the two
DIFF_MAX = 400 * 1024       # bytes of one file's diff
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git's, for a repo with no commit yet


def read_git_env() -> dict[str, str]:
    """git that takes no lock on the index (an agent's own git there would trip on it) and takes
    paths as they are written, not as patterns."""
    return {**git_env(), "GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1"}


async def git_read(path: str, *args: str, timeout: float = 30) -> tuple[int, str, str]:
    return await run("git", "-C", path, *args, timeout=timeout, env=read_git_env())


def parse_changes(out: str) -> list[dict[str, Any]]:
    """`git diff --raw --numstat -z`: each file's status, then each file's lines."""
    files: dict[str, dict[str, Any]] = {}
    parts = iter(out.split("\0"))
    for part in parts:
        if part.startswith(":"):
            status = part.rsplit(" ", 1)[-1][:1]
            path = next(parts, "")
            old = ""
            if status in "RC":
                old, path = path, next(parts, "")
            files[path] = {"path": path, "old": old, "status": status, "adds": 0, "dels": 0, "binary": False}
        elif part.count("\t") >= 2:
            adds, dels, path = part.split("\t", 2)
            if not path:  # a rename: its two names follow
                next(parts, "")
                path = next(parts, "")
            if path in files:
                files[path].update(binary=adds == "-", adds=int(adds) if adds.isdigit() else 0, dels=int(dels) if dels.isdigit() else 0)
    return list(files.values())


def new_file(top: str, path: str) -> dict[str, Any]:
    """A file git doesn't track yet, its lines counted (not past 1 MB)."""
    f = {"path": path, "old": "", "status": "?", "adds": 0, "dels": 0, "binary": False}
    full = os.path.join(top, path)
    try:
        if os.path.isfile(full) and not os.path.islink(full):
            with open(full, "rb") as fh:
                data = fh.read(1 << 20)
            f["binary"] = b"\0" in data[:8000]
            if not f["binary"]:
                f["adds"] = data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0)
    except OSError:
        pass
    return f


def changes_part(files: list[dict[str, Any]]) -> dict[str, Any]:
    files.sort(key=lambda f: f["path"])
    return {"files": files[:CHANGES_MAX], "count": len(files),
            "adds": sum(f["adds"] for f in files), "dels": sum(f["dels"] for f in files)}


async def branch_base(top: str) -> tuple[str, str]:
    """The commit the branch left origin's default branch at, and that branch's name; "" without one."""
    name = await default_base(top)
    if name == "HEAD":
        return "", ""
    code, out, _ = await git_read(top, "merge-base", "HEAD", name, timeout=15)
    return (out.strip(), name) if code == 0 and out.strip() else ("", "")


async def head_commit(top: str) -> str:
    code, out, _ = await git_read(top, "rev-parse", "--verify", "--quiet", "HEAD", timeout=10)
    return out.strip() if code == 0 and out.strip() else EMPTY_TREE


async def changes_in(folder: str) -> dict[str, Any]:
    """What changed in the repo a folder is in: {"repo": false} when it is in none."""
    if not folder or not os.path.isdir(folder):
        return {"repo": False}
    code, out, _ = await git_read(folder, "rev-parse", "--show-toplevel", timeout=10)
    if code != 0 or not out.strip():
        return {"repo": False}
    top = out.strip()
    head, (base, base_name) = await asyncio.gather(head_commit(top), branch_base(top))
    diff = ("diff", "--raw", "--numstat", "-z", "-M", "--no-ext-diff", "--ignore-submodules=dirty")
    reads = [git_read(top, *diff, head, "--"), git_read(top, "ls-files", "--others", "--exclude-standard", "-z")]
    if base and base != head:  # commits of its own: what the whole branch changes too
        reads += [git_read(top, *diff, base, "--"), git_read(top, "log", "--format=%h%x09%ct%x09%s", f"{base}..HEAD")]
    got = await asyncio.gather(*reads)
    for code, _, err in got[:3]:
        if code != 0:
            raise web.HTTPBadGateway(text=short(err.strip(), 300) or "git failed")
    others = [x for x in got[1][1].split("\0") if x and not x.endswith("/")]  # not another repo inside it
    fresh = await asyncio.to_thread(lambda: [new_file(top, x) if i < CHANGES_MAX else
                                             {"path": x, "old": "", "status": "?", "adds": 0, "dels": 0, "binary": False}
                                             for i, x in enumerate(others)])
    out: dict[str, Any] = {"repo": True, "folder": top, "head": head[:9], "work": changes_part(parse_changes(got[0][1]) + fresh), "branch": None}
    if len(got) > 2:
        commits = [dict(zip(("sha", "t", "subject"), x.split("\t", 2))) for x in got[3][1].splitlines() if x.count("\t") >= 2]
        out["branch"] = {**changes_part(parse_changes(got[2][1]) + [dict(f) for f in fresh]), "base": base_name,
                         "commits": [{**c, "t": int(c["t"]), "subject": short(c["subject"], 200)} for c in commits[:50]],
                         "commit_count": len(commits)}
    return out


async def file_diff(folder: str, path: str, old: str, scope: str) -> dict[str, Any]:
    """One changed file's diff, cut at DIFF_MAX."""
    for x in (path, old):
        if "\0" in x or os.path.isabs(x) or ".." in x.split("/"):
            raise web.HTTPBadRequest(text="A path inside the repo")
    if not path:
        raise web.HTTPBadRequest(text="Which file?")
    code, out, err = await git_read(folder, "rev-parse", "--show-toplevel", timeout=10) if os.path.isdir(folder) else (1, "", "No such folder")
    if code != 0:
        raise web.HTTPNotFound(text=short(err.strip(), 200) or "Not a git repo")
    top = out.strip()
    _, others, _ = await git_read(top, "ls-files", "--others", "--exclude-standard", "-z", "--", path)
    opts = ("--no-color", "--no-ext-diff", "--no-textconv", "-M")
    if path in others.split("\0"):
        args = ["diff", *opts, "--no-index", "--", "/dev/null", path]
    else:
        base = (await branch_base(top))[0] if scope == "branch" else ""
        args = ["diff", *opts, base or await head_commit(top), "--", *([old] if old else []), path]
    proc = await asyncio.create_subprocess_exec("git", "-C", top, *args, env=read_git_env(), stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    data = b""
    try:
        async with asyncio.timeout(30):
            while len(data) <= DIFF_MAX and (chunk := await proc.stdout.read(65536)):
                data += chunk
    except TimeoutError:
        raise web.HTTPGatewayTimeout(text="git took too long") from None
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
        await proc.wait()
    cut = len(data) > DIFF_MAX
    text = data[:DIFF_MAX].decode("utf-8", "replace")
    return {"path": path, "diff": text[:text.rfind("\n") + 1] if cut else text, "cut": cut}


# ---------------------------------------------------------------- files

# The Files view (asked for on 2026-12-22): a project's folder (or a session's) as a tree, a file
# opened to read, files found by name, and the paths a terminal shows that are files. It only
# reads. Any path the user may read is allowed, not only those in the folder: the page already
# gives a shell, and an agent talks about /tmp and ~/.config too.

TREE_MAX = 2000               # entries listed of one folder
VIEW_MAX = 2 * 1024 * 1024    # bytes of a file shown as text
RAW_MAX = 100 * 1024 * 1024   # a picture or a download from another computer: this mute holds it whole
FIND_FILES = 100_000          # names searched in one folder
FIND_SKIP = {"node_modules", "__pycache__", "venv", "target"}  # where there is no git to say what is ignored
FOUND: dict[str, tuple[float, list[str]]] = {}  # folder -> (when, its files), for a search as it is typed
IMAGES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
          ".avif": "image/avif", ".bmp": "image/bmp", ".ico": "image/x-icon", ".svg": "image/svg+xml"}


def path_in(root: str, path: str) -> str:
    """The full path of `path`: absolute, ~/…, or inside `root`."""
    if "\0" in path:
        raise web.HTTPBadRequest(text="Not a path")
    if path == "~" or path.startswith("~/"):
        path = os.path.expanduser(path)
    if not os.path.isabs(path):
        if not root:
            raise web.HTTPNotFound(text="No folder to look in")
        path = os.path.join(root, path)
    return os.path.normpath(path)


def list_folder(path: str) -> dict[str, Any]:
    """A folder's entries, folders first; .git is left out."""
    entries = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.name == ".git":
                    continue
                try:
                    is_dir = e.is_dir()  # a link to a folder counts
                except OSError:
                    is_dir = False
                # A name that isn't UTF-8 shows, but can't be asked for.
                name = e.name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")
                entries.append({"name": name, "dir": is_dir, "link": e.is_symlink()})
    except FileNotFoundError:
        return {"entries": [], "count": 0, "error": "This folder is gone"}
    except OSError as e:
        return {"entries": [], "count": 0, "error": e.strerror or str(e)}
    entries.sort(key=lambda e: (not e["dir"], e["name"].lower(), e["name"]))
    return {"entries": entries[:TREE_MAX], "count": len(entries), "error": ""}


async def git_ignored(root: str, paths: list[str]) -> set[str] | None:
    """Which of these paths (inside `root`) git ignores; None when git can't say for one of them (a
    path in a submodule fails them all)."""
    try:
        proc = await asyncio.create_subprocess_exec("git", "-C", root, "check-ignore", "-z", "--stdin", env=git_env(),
                                                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate("\0".join(paths).encode("utf-8", "replace") + b"\0"), 15)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return None
    return set(out.decode("utf-8", "replace").split("\0")) if proc.returncode in (0, 1) else None


async def files_tree(root: str, folders: list[str]) -> dict[str, Any]:
    """These folders of `root` ("" is itself), listed, what git ignores marked, and where `root` is
    in its repo (`prefix`, "sub/" or ""; None in no repo): what changed is named from the repo's top."""
    if not root:
        raise web.HTTPNotFound(text="This project has no folder")
    if not os.path.isdir(root):
        raise web.HTTPNotFound(text=f"No such folder: {tilde(root)}")
    listed = await asyncio.to_thread(lambda: {f: list_folder(path_in(root, f)) for f in folders})
    code, out, _ = await git_read(root, "rev-parse", "--show-prefix", timeout=10)
    prefix = out.rstrip("\n") if code == 0 else None
    if prefix is not None:
        paths = {f: [f"{f}/{e['name']}" if f else e["name"] for e in d["entries"]] for f, d in listed.items()}
        every = [p for ps in paths.values() for p in ps]
        ignored = await git_ignored(root, every) if every else set()
        for f, d in listed.items():
            mine = ignored if ignored is not None else (await git_ignored(root, paths[f]) if paths[f] else set()) or set()
            for e, p in zip(d["entries"], paths[f]):
                if p in mine:
                    e["ignored"] = True
    return {"folder": root, "prefix": prefix, "dirs": listed}


def regular_file(path: str) -> os.stat_result:
    """Its stat; refused when it isn't a file to read (a folder, a pipe, a device)."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        raise web.HTTPNotFound(text=f"No such file: {tilde(path)}") from None
    except OSError as e:
        raise web.HTTPForbidden(text=f"{tilde(path)}: {e.strerror or e}") from None
    if stat.S_ISDIR(st.st_mode):
        raise web.HTTPBadRequest(text=f"{tilde(path)} is a folder")
    if not stat.S_ISREG(st.st_mode):
        raise web.HTTPBadRequest(text=f"{tilde(path)} is not a regular file")
    return st


def read_text_file(path: str, known: str = "") -> dict[str, Any]:
    """A file to show: its text, cut at VIEW_MAX, unless it is binary. `known` is the version (its
    `stamp`) the page has: unchanged, only that is said."""
    st = regular_file(path)
    stamp = f"{st.st_mtime_ns}-{st.st_size}"
    if known == stamp:
        return {"same": True}
    try:
        with open(path, "rb") as fh:
            data = fh.read(VIEW_MAX + 1)
    except OSError as e:
        raise web.HTTPForbidden(text=f"{tilde(path)}: {e.strerror or e}") from None
    info = {"path": path, "stamp": stamp, "size": st.st_size, "mtime": st.st_mtime, "text": None, "cut": False,
            "image": os.path.splitext(path)[1].lower() in IMAGES}
    utf16 = data.startswith((b"\xff\xfe", b"\xfe\xff"))
    if b"\0" in data[:8000] and not utf16:
        return info
    info["cut"] = len(data) > VIEW_MAX
    if info["cut"]:
        data = data[:VIEW_MAX]
        data = data[:data.rfind(b"\n") + 1] or data
    info["text"] = data.decode("utf-16" if utf16 else "utf-8-sig", "replace")
    return info


def raw_headers(name: str, attach: bool) -> dict[str, str]:
    """For a file sent as it is. A picture shows as itself; anything else is only ever downloaded, so
    a page kept in a repo can't run as mute's own. An SVG opened by itself runs nothing either."""
    ctype = IMAGES.get(os.path.splitext(name)[1].lower(), "")
    headers = {"Content-Type": ctype or "application/octet-stream", "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache",
               "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"}
    if attach or not ctype:
        headers["Content-Disposition"] = "attachment; filename*=UTF-8''" + quote(os.path.basename(name).encode("utf-8", "replace"), safe="")
    return headers


def walk_files(root: str) -> list[str]:
    """The files under a folder in no repo, for a few seconds at most: no hidden folder, none that
    only holds what was built or installed."""
    files, end = [], time.monotonic() + 3
    for at, dirs, names in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and d not in FIND_SKIP)
        rel = os.path.relpath(at, root)
        files += [n if rel == "." else f"{rel}/{n}" for n in names]
        if len(files) >= FIND_FILES or time.monotonic() > end:
            break
    return files[:FIND_FILES]


async def files_under(root: str) -> list[str]:
    """Every file git knows or would add under a folder, kept for 15 s (a search asks at each letter)."""
    at, files = FOUND.get(root, (0.0, []))
    if time.monotonic() - at < 15:
        return files
    code, out, _ = await git_read(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard", timeout=20)
    files = list(dict.fromkeys(x for x in out.split("\0") if x))[:FIND_FILES] if code == 0 else await asyncio.to_thread(walk_files, root)
    for old in [k for k, (t, _) in FOUND.items() if time.monotonic() - t > 60]:
        del FOUND[old]
    FOUND[root] = (time.monotonic(), files)
    return files


def match_files(root: str, files: list[str], q: str, limit: int = 20) -> list[str]:
    """The files whose path has every word typed: the name itself first, then one that starts with
    it, then one that has it, then a folder on the way; the shortest path first among equals."""
    words = q.lower().split()
    if not words:
        return []
    ranked = []
    for f in files:
        low = f.lower()
        if not all(w in low for w in words):
            continue
        name = low.rsplit("/", 1)[-1]
        rank = sum(0 if name == w or low == w else 1 if name.startswith(w) else 2 if w in name else 3 for w in words)
        ranked.append((rank, len(f), f))
    ranked.sort()
    found = []
    for _, _, f in ranked:
        if os.path.isfile(os.path.join(root, f)):  # git still lists one deleted since
            found.append(f)
            if len(found) == limit:
                break
    return found


async def process_folder(pid: int) -> str:
    """The folder a process is in now; "" when it can't be told."""
    if not pid:
        return ""
    if os.path.isdir("/proc/self"):
        try:
            return os.readlink(f"/proc/{pid}/cwd")
        except OSError:
            return ""
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"  # macOS
    _, out, _ = await run(lsof, "-a", "-p", str(pid), "-d", "cwd", "-Fn", timeout=5)
    return next((x[1:] for x in out.splitlines() if x.startswith("n/")), "")


async def terminal_paths(s: "Session", names: list[str]) -> dict[str, str]:
    """Which of these words from a session's terminal are files, and their full paths. A path is
    printed from the folder its program works in, from the repo's top (git), or from the project's
    folder: the first of these that has it. git's diffs put a/ or b/ before it."""
    roots = [*await asyncio.gather(process_folder(s.fg_pid), process_folder(s.shell_pid)), s.cwd]
    for r in roots[:]:
        code, out, _ = await git_read(r, "rev-parse", "--show-toplevel", timeout=5) if r and os.path.isdir(r) else (1, "", "")
        roots.append(out.strip() if code == 0 else "")
    roots.append(project_folder(s.project) if s.project in PROJECTS else "")
    roots = list(dict.fromkeys(r for r in roots if r))

    def look() -> dict[str, str]:
        found = {}
        for name in names:
            tries = [name] + ([name[2:]] if name.startswith(("a/", "b/")) and len(name) > 2 else [])
            for full in (path_in(r, x) for x in tries for r in roots or ["/"]):
                if os.path.isfile(full):
                    found[name] = full
                    break
        return found

    return await asyncio.to_thread(look)


# ---------------------------------------------------------------- other computers
# Projects on other computers, as VS Code's Remote-SSH does it: over SSH, this mute copies
# its own remote side into a private folder there (~/<[remote] dir>: this server.py, bin/,
# static/, uv and the Claude settings files from here), starts it there with `--remote`
# (uv brings the Python and the packages; Claude is downloaded there, at the version that
# runs here), and reaches it through an SSH tunnel to its socket file. Each computer's
# projects and sessions come into this snapshot with ids ending in @<name>; what the page
# asks about them is passed on (`to_remote`), terminals included. Notes posted there come
# into the bell here, which is the one that pushes to the phone.

HOSTS: dict[str, "Remote"] = {}
HOST_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
FAR_ID = re.compile(r"^[\w.:-]{0,128}$", re.ASCII)  # the others: a conversation's, a request's
REMOTE_ID = re.compile(r"^([0-9a-z]{1,32})@([a-z0-9][a-z0-9-]{0,30})$")
SSH_TARGET = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._@%+-]{0,200}$")  # an alias or user@host; never an option
SSH_OPTS = ["-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3"]
# Logging in by password (Log in… on the page): ssh's question about a host key it does not
# know ("ED25519 key fingerprint is: SHA256:…"), and what the page sends back as checked.
HOSTKEY_QUESTION = re.compile(r"(\S+) key fingerprint is:? (SHA256:[A-Za-z0-9+/]{20,64}=*)")
FINGERPRINT = re.compile(r"^SHA256:[A-Za-z0-9+/]{20,64}=*$")
# What the Explorer says of a computer waiting for Log in (Remote.need).
NEEDS = {"hostkey": "mute has no host key for it yet: Log in to check it",
         "password": "it does not take your key: Log in with its password"}
CLAUDE_DOWNLOADS = "https://downloads.claude.ai/claude-code-releases"
UV_RELEASES = "https://github.com/astral-sh/uv/releases/download"
REMOTE_DEFAULTS: dict[str, Any] = {
    "dir": ".mute-remote",        # on each computer, in its home folder
    "ssh": "ssh",                 # the ssh program
    "claude_version": "",         # "" = the one that runs here, followed as it updates; "none" = leave Claude out
    "claude_downloads": CLAUDE_DOWNLOADS,  # where Claude is downloaded from there (tests use their own)
    "claude_files": ["*.md", "settings.json", "hooks", "commands", "agents", "skills", "output-styles", "statusline.*"],
    "claude_args": "",            # added to `claude` there, e.g. "--permission-mode bypassPermissions"
    "claude_token_file": "~/.config/mute/claude-token",  # a `claude setup-token` token, so they need no /login
    "drop_hooks": [],             # settings.json hooks whose command has one of these are left out there
    "python": "only-managed",     # uv's python-preference there: never the computer's own Python
    "computers": {},              # name = "ssh target", set in the config (the page adds others)
}


def remote_settings() -> dict[str, Any]:
    return {**REMOTE_DEFAULTS, **(CONFIG.get("remote") or {})}


def check_state(data: dict[str, Any]) -> None:
    """Another computer's state can go into the page's (snapshot): it has the shape of one, and
    nothing in it that json gives back in a form no browser reads. What an agent runs there can put
    itself in mute's place, and one bad state would stop the page for every computer."""
    def sound(v: Any, deep: int = 40) -> bool:
        if isinstance(v, dict):
            return deep > 0 and all(sound(x, deep - 1) for x in v.values())
        if isinstance(v, list):
            return deep > 0 and all(sound(x, deep - 1) for x in v)
        return not isinstance(v, float) or math.isfinite(v)

    def has(d: dict[str, Any], kind: type, *keys: str) -> bool:
        return all(isinstance(d.get(k), (kind, type(None))) for k in keys)

    ok = has(data, list, "sessions", "projects", "notes", "agents") and has(data, dict, "remote", "held") and has(data, str, "default_folder")
    ok = ok and all(isinstance(x, str) for x in data.get("agents") or []) and all(isinstance(x, dict) for x in data.get("notes") or [])
    ok = ok and has(data.get("remote") or {}, dict, "claude") and has(data.get("held") or {}, str, "unlock") and has(data.get("held") or {}, list, "names")
    if not ok or not sound(data):
        raise RuntimeError("what it says of itself makes no sense: something there may have taken mute's place")


def tag_ids(host: str, value: Any) -> Any:
    """What another computer's mute says, with its session and project ids made `id@host`. An id that
    no mute gives is dropped: what an agent runs there can put itself in mute's place."""
    if isinstance(value, list):
        return [tag_ids(host, v) for v in value]
    if not isinstance(value, dict):
        return value
    out = dict(value)
    for k in ("id", "project", "parent", "session"):
        v = out.get(k)
        if isinstance(v, str):
            out[k] = f"{v}@{host}" if ID.match(v) else v if FAR_ID.match(v) else ""
        elif isinstance(v, (dict, list)):
            out[k] = tag_ids(host, v)
    if isinstance(out.get("sessions"), list):
        out["sessions"] = [f"{x}@{host}" if isinstance(x, str) and ID.match(x) else tag_ids(host, x) if isinstance(x, dict) else "" for x in out["sessions"]]
    if isinstance(out.get("last_event"), dict):
        out["last_event"] = tag_ids(host, out["last_event"])
    return out


def split_id(value: Any) -> tuple[str, str]:
    """"abc@deb" -> ("abc", "deb"); a local id -> (id, "")."""
    m = REMOTE_ID.match(str(value or ""))
    return (m.group(1), m.group(2)) if m else (str(value or ""), "")


# -- what goes over: the bundle (this mute's remote side), uv, the Claude settings

_BUNDLE: tuple[str, bytes] | None = None


def tar_bytes(members: list[tuple[str, bytes, int]], level: int = 6) -> bytes:
    import tarfile

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", compresslevel=level) as tar:
        for name, data, mode in members:
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.mtime = len(data), mode, int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def bundle() -> tuple[str, bytes]:
    """This mute's server.py, bin/ and static/, as a tar.gz, and its version: a hash of what is
    in it, so a computer gets a new copy exactly when something changed."""
    global _BUNDLE
    if _BUNDLE is None:
        import hashlib

        files = [ROOT / "server.py", *sorted(p for p in (ROOT / "bin").rglob("*") if p.is_file() and "__pycache__" not in p.parts),
                 *sorted(p for p in STATIC.rglob("*") if p.is_file() and p.name != ".DS_Store")]
        h = hashlib.sha256()
        members = []
        for f in files:
            rel, data = str(f.relative_to(ROOT)), f.read_bytes()
            h.update(rel.encode() + b"\0" + data + b"\0")
            members.append((rel, data, 0o755 if os.access(f, os.X_OK) else 0o644))
        version = h.hexdigest()[:12]
        _BUNDLE = (version, tar_bytes(members))
    return _BUNDLE


def uv_triple(system: str, machine: str) -> str:
    system, machine = system.lower(), machine.lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "aarch64", "aarch64": "aarch64"}.get(machine, "")
    if not arch:
        return ""
    if system == "linux":
        return f"{arch}-unknown-linux-musl"  # static: it runs on glibc systems as well
    return f"{arch}-apple-darwin" if system == "darwin" else ""


# Whether the programs there are musl's (Alpine), in sh. Its loader alone doesn't say so: Debian's
# package `musl` puts one beside glibc's. ldd says whose it is; without one, a loader and no other.
MUSL_PROBE = """if command -v ldd >/dev/null 2>&1; then case "$(ldd --version 2>&1)" in *musl*) echo musl=1;; esac
elif ls /lib/ld-musl-* >/dev/null 2>&1 && ! ls /lib*/ld-linux* >/dev/null 2>&1; then echo musl=1; fi"""


async def uv_binary(system: str, machine: str, musl: bool = False) -> bytes:
    """uv for that computer: this one's own when it is the same kind, else uv's release for it
    (at this uv's version), checked against its sha256 and kept in <state>/cache. On a musl one
    (Alpine) always the release, which is static: this one's own may need glibc."""
    triple = uv_triple(system, machine)
    if not triple:
        raise RuntimeError(f"no uv for {system} on {machine}")
    local = shutil.which("uv") or find_program("uv")
    if local and not musl and triple == uv_triple(platform.system(), platform.machine()):
        return Path(local).resolve().read_bytes()
    version = await version_here("uv") or "latest"
    cached = STATE / "cache" / f"uv-{version}-{triple}" / "uv"
    if cached.exists():
        return cached.read_bytes()
    import tarfile

    base = f"{UV_RELEASES}/{version}" if version != "latest" else "https://github.com/astral-sh/uv/releases/latest/download"
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as http:
        async with http.get(f"{base}/uv-{triple}.tar.gz") as r:
            r.raise_for_status()
            data = await r.read()
        async with http.get(f"{base}/uv-{triple}.tar.gz.sha256") as r:
            r.raise_for_status()
            want = (await r.text()).split()[0]
    if hashlib.sha256(data).hexdigest() != want:
        raise RuntimeError(f"uv-{triple}.tar.gz: checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        member = next(m for m in tar.getmembers() if m.name.rsplit("/", 1)[-1] == "uv")
        binary = tar.extractfile(member).read()  # type: ignore[union-attr]
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(binary)
    return binary


# Ends the CLAUDE.md sent to another computer. CLAUDE_CONFIG_DIR keeps Claude there from reading
# that computer's own ~/.claude/CLAUDE.md (and Claude warns about it): this reads it after ours,
# where there is one (`~` is the home there; a missing import is skipped). Asked for on 2026-12-16.
OWN_CLAUDE_MD = b"\n\n<!-- Added by mute: this computer's own instructions too, where it has some. -->\n@~/.claude/CLAUDE.md\n"


def claude_settings_files(far_dir: str) -> list[tuple[str, bytes, int]]:
    """[remote] claude_files from this computer's Claude folder (links followed), for the
    other computer's CLAUDE_CONFIG_DIR, `far_dir` there. settings.json's ~/.claude paths
    become far_dir, and [remote] drop_hooks are left out of it. CLAUDE.md also imports the
    other computer's own (OWN_CLAUDE_MD)."""
    cfg = remote_settings()
    found: dict[str, Path] = {}
    for pattern in cfg["claude_files"] or []:
        for path in sorted(CLAUDE_HOME.glob(str(pattern))):
            if path.is_dir():
                for f in sorted(path.rglob("*")):
                    if f.is_file() and "__pycache__" not in f.parts and f.name != ".DS_Store":
                        found[str(f.relative_to(CLAUDE_HOME))] = f
            elif path.is_file():
                found[str(path.relative_to(CLAUDE_HOME))] = path
    members = []
    for rel, f in found.items():
        try:
            data = f.read_bytes()
        except OSError:
            continue
        if rel == "settings.json":
            data = claude_settings_json(data, [str(x) for x in cfg["drop_hooks"] or []], far_dir)
        if rel == "CLAUDE.md":
            data = data.rstrip(b"\n") + OWN_CLAUDE_MD
        members.append((f"claude/{rel}", data, 0o755 if os.access(f, os.X_OK) else 0o644))
    if "CLAUDE.md" not in found:
        members.append(("claude/CLAUDE.md", OWN_CLAUDE_MD.lstrip(b"\n"), 0o644))
    return members


def claude_settings_json(data: bytes, drop: list[str], far_dir: str) -> bytes:
    """settings.json for over there: every string's ~/.claude/ (hook commands, the status line,
    permission rules) becomes the folder there, spelled out, so it needs no shell to expand it.
    The JSON is read first and written again, so quotes in commands stay as they were."""
    try:
        settings = json.loads(data)
    except ValueError:
        return data  # Claude here would refuse it too: it is sent as it is
    olds = ("$HOME/.claude/", "${HOME}/.claude/", "~/.claude/", f"{Path.home()}/.claude/")

    def moved(value: Any) -> Any:
        if isinstance(value, str):
            for old in olds:
                value = value.replace(old, far_dir.rstrip("/") + "/")
            return value
        if isinstance(value, list):
            return [moved(v) for v in value]
        if isinstance(value, dict):
            return {k: moved(v) for k, v in value.items()}
        return value

    settings = moved(settings)
    if not isinstance(settings, dict):
        return json.dumps(settings, indent=2).encode()
    hooks = settings.get("hooks")
    if drop and isinstance(hooks, dict):
        for event, groups in list(hooks.items()):
            kept = []
            for g in groups if isinstance(groups, list) else []:
                hs = [h for h in g.get("hooks", []) if not any(d in str(h.get("command", "")) for d in drop)]
                if hs:
                    kept.append({**g, "hooks": hs})
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
    return json.dumps(settings, indent=2).encode()


# What of this side's ~/.claude.json goes over: preferences, and what was already shown and done
# (onboarding, release notes, notices), so Claude there skips its first-run wizard. Never what
# identifies this machine or account (machineID, userID, oauthAccount), nor projects or caches.
CLAUDE_STATE_KEYS = ("theme", "hasCompletedOnboarding", "lastOnboardingVersion", "lastReleaseNotesSeen", "migrationVersion",
                     "editorMode", "verbose", "preferredNotifChannel", "autoCompactEnabled", "respectGitignore",
                     "showSpinnerTree", "diffSidebarOpen", "bypassPermissionsModeAccepted", "hasAcknowledgedCostThreshold")
CLAUDE_STATE_FLAGS = re.compile(r"^has(Seen|Shown|Completed|Acknowledged)[A-Z]|(MigrationComplete|Dismissed)$")


def claude_state_file() -> Path:
    """Claude's own state file: in CLAUDE_CONFIG_DIR when it is set, else ~/.claude.json."""
    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(folder) / ".claude.json" if folder else Path.home() / ".claude.json"


def claude_state_prefs() -> dict[str, Any]:
    state = read_json(claude_state_file(), {})
    if not isinstance(state, dict):
        return {}
    return {k: v for k, v in state.items()
            if k in CLAUDE_STATE_KEYS or (isinstance(v, bool) and CLAUDE_STATE_FLAGS.search(k))}


def claude_trusts(folder: str) -> bool:
    """Whether the person has told Claude here that they trust this folder, or one it is in (as
    Claude looks it up): its "Trust this folder?"."""
    projects = (read_json(claude_state_file(), {}) or {}).get("projects") or {}
    return any(isinstance(p := projects.get(str(f)), dict) and p.get("hasTrustDialogAccepted") is True
               for f in (Path(folder), *Path(folder).parents))


async def api_claude_state(request: web.Request) -> web.Response:
    """(The remote side.) The other side's Claude preferences, merged into this Claude's state
    file, and the folders trusted there that are the same here (`trust`: a container's); the rest
    of the file (its projects, its machine id, its login) is left as it is."""
    prefs = await body_json(request)
    if not os.environ.get("CLAUDE_CONFIG_DIR"):
        raise web.HTTPConflict(text="no CLAUDE_CONFIG_DIR here")
    path = claude_state_file()
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        state = {}
    except (OSError, ValueError) as e:  # being written by a Claude: next time
        raise web.HTTPConflict(text=f"{path}: {e}") from None
    changed = sorted(k for k, v in prefs.items() if (k in CLAUDE_STATE_KEYS or CLAUDE_STATE_FLAGS.search(k)) and state.get(k) != v)
    trust = [f for f in prefs.get("trust") or [] if isinstance(f, str) and f.startswith("/")]
    projects = state.setdefault("projects", {}) if trust else {}
    for folder in trust:
        if (known := projects.setdefault(folder, {})).get("hasTrustDialogAccepted") is not True:
            known["hasTrustDialogAccepted"] = True
            changed.append(f"trust in {folder}")
    if changed:
        state.update({k: prefs[k] for k in changed if k in prefs})
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".mute")
        tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(path)
        log.info("Claude's state: %s from the other side", ", ".join(changed))
    return web.json_response({"changed": changed})


def remote_config() -> bytes:
    """The config.toml mute runs with over there: no ntfy (the bell here pushes), the same
    wait before a waiting note, and the same [claude] hooks (read when mute starts there)."""
    after = float(CONFIG["notify"].get("waiting_after_minutes") or 0)
    return (f"# Written by the mute on {HOST}; changes are lost.\n[notify]\nwaiting_after_minutes = {after}\n"
            "[ntfy]\npush_after_minutes = 0\n"
            f"[claude]\nhooks = {'true' if hooks_on() else 'false'}\n"
            f"[opencode]\nplugin = {'false' if CONFIG['opencode'].get('plugin') is False else 'true'}\n").encode()


_HERE: dict[str, tuple[tuple[str, int], str]] = {}  # program -> ((real path, mtime), version)


async def version_here(name: str) -> str:
    """The version of a program here ("2.1.351" for claude, "0.13.7" for uv), or "". It is asked
    once per binary (its real path and mtime), so an update here is noticed for the cost of a
    stat: Claude's own updater points ~/.local/bin/claude at the new version."""
    program = find_program(name)
    try:
        real = os.path.realpath(program) if program else ""
        key = (real, os.stat(real).st_mtime_ns) if real else ("", 0)
    except OSError:
        key = ("", 0)
    if not key[0]:
        return ""
    if _HERE.get(name, (None, ""))[0] != key:
        code, out, _ = await run(program, "--version", timeout=20)
        m = re.search(r"(?:^|\s)v?(\d+\.\d+\.\d+\S*)", out) if code == 0 else None
        _HERE[name] = (key, m.group(1) if m else "")
    return _HERE[name][1]


async def claude_wanted() -> str:
    """The Claude for other computers: the config's claude_version, or the one that runs here."""
    return str(remote_settings()["claude_version"] or "").strip() or await version_here("claude") or "none"


# -- the remote side: installing Claude there

def claude_platform() -> str:
    system, machine = platform.system().lower(), platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine, "")
    if system not in ("darwin", "linux") or not arch:
        return ""
    if system == "linux" and (glob.glob("/lib/libc.musl-*.so.1") or "musl" in subprocess.run(
            ["ldd", "/bin/ls"], capture_output=True, text=True, check=False).stdout + ""):
        return f"linux-{arch}-musl"
    return f"{system}-{arch}"


def tls_context() -> ssl.SSLContext:
    """The computer's CA certificates, and certifi's as well: a minimal Linux (a slim container)
    has none, and uv's Python brings none of its own."""
    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError) as e:
        log.debug("certifi: %s", e)
    return ctx


def write_rcfile() -> None:
    """What bash starts with over there: the files a login shell reads, then mute's commands
    and its Claude back in front of PATH, which /etc/profile resets on Debian and Ubuntu. In a
    container that loses its image's own PATH too (Go's and Rust's images have their tools there):
    it is put back before the user's own files, which may put theirs in front. A plain sh (Alpine)
    reads it too, through ENV, without bash's files."""
    front = ":".join(x for x in (str(BIN), claude_bin_dir()) if x)
    bash = ("if [ -r ~/.bash_profile ]; then . ~/.bash_profile\n"
            "elif [ -r ~/.bash_login ]; then . ~/.bash_login\n"
            "elif [ -r ~/.profile ]; then . ~/.profile\n"
            "fi\n") if os.path.basename(SHELL) == "bash" else "[ -r ~/.profile ] && . ~/.profile\n"
    image = f"PATH={shlex.quote(IMAGE_PATH)}:\"$PATH\"\n" if IMAGE_PATH else ""
    RCFILE.write_text("# Written by mute: its sessions' shell reads this instead of ~/.bashrc.\n"
                      "[ -r /etc/profile ] && . /etc/profile\n"
                      f"{image}{bash}PATH={shlex.quote(front)}:\"$PATH\"\n")


def claude_bin_dir() -> str:
    """(The remote side.) The folder put in front of its sessions' PATH: its `claude` is a link to
    the version installed last, so a shell started before an update runs the new one next time."""
    if not REMOTE or not CLAUDE_DIR or not CLAUDE_VERSION or CLAUDE_VERSION == "none":
        return ""
    return str(CLAUDE_DIR / "bin")


def claude_wanted_here() -> bool:
    """(The remote side.) Whether mute installs Claude here."""
    return bool(REMOTE and CLAUDE_DIR and CLAUDE_VERSION and CLAUDE_VERSION != "none")


def part_file(target: Path) -> Path:
    """What `target` is written as until it is whole. One of its own each time: a download given
    up (its container deleted) goes on in its thread, beside the next."""
    return target.with_name(f"{target.name}.{os.urandom(4).hex()}.part")


def download_claude(version: str, plat: str, target: Path, base: str, say: Callable[[int], None]) -> None:
    """Claude `version` for `plat` from Anthropic's downloads, checked against the manifest's
    sha256 (as claude.ai/install.sh does), into `target`. `say` gets the percentage. Blocking."""
    import urllib.request

    tls = tls_context()
    with urllib.request.urlopen(f"{base}/{version}/manifest.json", timeout=30, context=tls) as r:
        entry = json.load(r)["platforms"][plat]
    size, h, got, said = int(entry.get("size") or 0), hashlib.sha256(), 0, -1
    target.parent.mkdir(parents=True, exist_ok=True)
    part = part_file(target)
    try:
        with urllib.request.urlopen(f"{base}/{version}/{plat}/claude", timeout=60, context=tls) as r, part.open("wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if size and got * 100 // size != said:
                    said = got * 100 // size
                    say(said)
        if h.hexdigest() != entry["checksum"]:
            raise ValueError("the download does not match the manifest's checksum")
        part.chmod(0o755)
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def point_claude(folder: Path, version: str, name: str = "claude") -> str:
    """folder/bin/claude (or `name`) pointed to `version`, through a rename: never a moment without
    it. The version it pointed to before stays, for the ones still running from it; older ones
    are removed, as Claude's own updater does with its versions. Returns the one before."""
    link = folder / "bin" / name
    before = os.readlink(link).split("/")[1] if link.is_symlink() else ""  # ../<version>/claude
    if before != version:
        link.parent.mkdir(parents=True, exist_ok=True)
        tmp = link.with_name(f"{name}.new")
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(f"../{version}/{name}")
        tmp.replace(link)
    for old in folder.iterdir():
        if old.is_dir() and old.name not in (version, "bin", before):
            shutil.rmtree(old, ignore_errors=True)
    return before


def can_write(path: Path) -> bool:
    while not path.exists() and path != path.parent:
        path = path.parent
    return os.access(path, os.W_OK)


async def install_claude() -> None:
    """(The remote side.) The Claude asked for (CLAUDE_VERSION), in a folder of its own; then
    bin/claude points to it (asked for on 2026-12-16: Claude follows the other side's as it
    updates). A Claude already running keeps the binary it started with. In a container the
    folder is the other side's store, read-only: it is put there from outside."""
    global AVAILABLE
    version = CLAUDE_VERSION
    if not claude_wanted_here() or not CLAUDE_DIR:
        return
    target, link = CLAUDE_DIR / version / "claude", CLAUDE_DIR / "bin" / "claude"
    if can_write(CLAUDE_DIR):
        what = f"updating Claude to {version}" if link.is_symlink() else f"downloading Claude {version}"
        while not target.exists():
            plat = claude_platform()
            if not plat:
                CLAUDE_STATE.update(state="error", detail=f"no Claude build for {platform.system()} on {platform.machine()}")
                Bus.changed(save=False)
                return
            loop = asyncio.get_running_loop()

            def say(pct: int) -> None:
                CLAUDE_STATE["detail"] = f"{what}: {pct}%"
                loop.call_soon_threadsafe(Bus.changed, False)

            CLAUDE_STATE.update(state="installing", detail=what)
            Bus.changed(save=False)
            log.info("installing Claude %s (%s) in %s", version, plat, target.parent)
            try:
                await asyncio.to_thread(download_claude, version, plat, target, CLAUDE_DOWNLOADS, say)
            except Exception as e:  # noqa: BLE001 - say so, and try again later
                CLAUDE_STATE.update(state="error", detail=f"Claude {version}: {short(e, 200)}")
                log.warning("installing Claude %s failed: %s", version, e)
                Bus.changed(save=False)
                await asyncio.sleep(600)
        before = point_claude(CLAUDE_DIR, version)
        if before != version:
            log.info("claude is now Claude %s%s", version, f" (was {before})" if before else "")
    else:
        CLAUDE_STATE.update(state="installing", detail=f"waiting for Claude {version}")
        Bus.changed(save=False)
        while not target.exists() or not link.exists():
            await asyncio.sleep(1)
    AVAILABLE = agents_here()
    CLAUDE_STATE.update(state="ready", detail=f"Claude {version}")
    Bus.changed(save=False)


def start_install_claude() -> None:
    """(The remote side.) install_claude for CLAUDE_VERSION, in place of one still at another."""
    global CLAUDE_TASK
    if CLAUDE_TASK and not CLAUDE_TASK.done():
        CLAUDE_TASK.cancel()
    CLAUDE_TASK = asyncio.create_task(install_claude())


async def api_remote_claude(request: web.Request) -> web.Response:
    """(The remote side.) The Claude the other side runs now. Installed beside the one here, and
    `claude` points to it once it is: sessions running keep theirs."""
    global CLAUDE_VERSION
    version = str((await body_json(request)).get("version") or "").strip()
    if not CLAUDE_VERSION_RE.fullmatch(version):
        raise web.HTTPBadRequest(text="version must look like 2.1.351")
    if not CLAUDE_DIR:
        raise web.HTTPConflict(text="mute here installs no Claude (no --claude-dir)")
    if version != CLAUDE_VERSION:
        log.info("Claude %s asked for (was %s)", version, CLAUDE_VERSION or "none")
        CLAUDE_VERSION = version
        start_install_claude()
    return web.json_response({"version": CLAUDE_VERSION, **CLAUDE_STATE})


# -- this side: one Remote per other computer

class Stopped(RuntimeError):
    """A container that isn't running."""


class NotMade(RuntimeError):
    """A container docker did not make: its image, or its settings."""


class SshError(RuntimeError):
    """ssh failed; `said` is everything it wrote, for login_need."""

    def __init__(self, message: str, said: str = "") -> None:
        super().__init__(message)
        self.said = said


def login_need(said: str) -> str:
    """What a failed ssh needs from the user, from what it wrote: "hostkey" (no host key known
    for the computer: Log in shows it to check), "password" (every key refused, a password
    taken), or "" (nothing the page can do: a host key that changed, a refused connection)."""
    if "IDENTIFICATION HAS CHANGED" in said or "has changed and you have requested strict checking" in said:
        return ""
    if "Host key verification failed" in said:
        return "hostkey"
    m = re.search(r"Permission denied \(([^)]*)\)", said)
    return "password" if m and ("password" in m[1] or "keyboard-interactive" in m[1]) else ""


@contextlib.asynccontextmanager
async def askpass(path: Path, answer: Callable[[str], str | None]) -> AsyncIterator[dict[str, str]]:
    """While open, ssh's questions are answered by `answer` (a string, or None for none):
    bin/mute-askpass hands each one over the unix socket `path`. Yields the environment that
    has ssh ask there. What is answered goes through that socket only."""
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            question = (await asyncio.wait_for(reader.read(), 10)).decode("utf-8", "replace")
            said = answer(question)
            writer.write(b"n" if said is None else b"y" + said.encode())
            await writer.drain()
        except (OSError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()

    path.parent.mkdir(parents=True, exist_ok=True)
    path.parent.chmod(0o700)
    path.unlink(missing_ok=True)
    server = await asyncio.start_unix_server(handle, path=str(path))
    try:
        yield {**os.environ, "SSH_ASKPASS": str(BIN / "mute-askpass"), "SSH_ASKPASS_REQUIRE": "force",
               "MUTE_ASKPASS": str(path)}
    finally:
        server.close()
        await server.wait_closed()
        path.unlink(missing_ok=True)


def claude_token() -> str:
    """The `claude setup-token` token another computer or a container logs in with, or ""."""
    path = str(remote_settings()["claude_token_file"] or "")
    try:
        return Path(path).expanduser().read_text().strip() if path else ""
    except FileNotFoundError as e:
        if "claude_token_file" in (CONFIG.get("remote") or {}):  # the default one is optional
            log.warning("[remote] claude_token_file: %s", e)
    except OSError as e:
        log.warning("[remote] claude_token_file: %s", e)
    return ""


class Remote:
    def __init__(self, name: str, ssh: str, fixed: bool = False) -> None:
        self.name, self.ssh, self.fixed = name, ssh, fixed  # fixed: from the config, not the page
        self.state, self.detail, self.since = "connecting", "", now()
        self.need = ""  # "hostkey" or "password": waiting for Log in (login_need)
        self.by_password = False  # through a login by password (its ssh master)
        self.forward = ""  # the tunnel, when that master holds it
        self.logging_in = False
        self.snap: dict[str, Any] | None = None
        self.info: dict[str, str] = {}
        self.task: asyncio.Task[None] | None = None
        self.tunnel: asyncio.subprocess.Process | None = None
        self.http: aiohttp.ClientSession | None = None
        self.claude_sent = ""  # the Claude version mute there was last told to run
        self.claude_failed: tuple[str, float] = ("", 0)  # one it refused, and when to try again
        self.wake = asyncio.Event()

    @property
    def sock(self) -> Path:
        return STATE / "hosts" / f"{self.name}.sock"

    @property
    def ctl(self) -> Path:
        """The control socket of a login by password (ssh's ControlPath). ssh binds it under a
        name 17 characters longer first, and a socket's path has room for 104 bytes on macOS:
        a long state folder's goes in a private folder of /tmp instead."""
        p = STATE / "hosts" / f"{self.name}.ctl"
        if len(str(p).encode()) <= 84:
            return p
        d = Path("/tmp") / f"mute-{os.getuid()}"
        d.mkdir(mode=0o700, exist_ok=True)
        st = d.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise RuntimeError(f"{d} is not this user's own private folder")
        return d / f"{hashlib.sha256(str(p).encode()).hexdigest()[:16]}.ctl"

    def ssh_cmd(self, *args: str) -> list[str]:
        """ssh with mute's options, through the login by password while it lasts."""
        mux = ["-o", f"ControlPath={self.ctl}", "-o", "ControlMaster=no"] if is_alive(self.ctl) else []
        return [str(remote_settings()["ssh"]), *SSH_OPTS, *mux, *args]

    async def master(self, op: str, *args: str) -> tuple[int, str]:
        """`ssh -O op` on the login by password (check, forward, cancel, exit): its exit code
        and what it said."""
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                str(remote_settings()["ssh"]), "-o", f"ControlPath={self.ctl}", "-O", op, *args, self.ssh,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
            _, err = await asyncio.wait_for(proc.communicate(), 20)
        except asyncio.TimeoutError:
            if proc:
                proc.kill()
            return 255, "no answer in 20 s"
        except OSError as e:
            return 255, str(e)
        return proc.returncode or 0, err.decode("utf-8", "replace").strip()

    def login_cmd(self, *opts: str) -> list[str]:
        """ssh as for a terminal: it may ask (mute-askpass answers), and confirm a new host key."""
        return [str(remote_settings()["ssh"]), *("BatchMode=no" if o == "BatchMode=yes" else o for o in SSH_OPTS),
                "-o", "StrictHostKeyChecking=ask", *opts]

    async def host_key(self) -> dict[str, str]:
        """The host key ssh would ask about, for Log in… to show: {type, fingerprint}, or {}
        when ssh knows the computer's already. It stops at that question: no login is tried."""
        seen: dict[str, str] = {}

        def answer(question: str) -> str | None:
            if "(yes/no" not in question:
                return None
            if m := HOSTKEY_QUESTION.search(question):
                seen.update(type=m[1], fingerprint=m[2])
            return "no"

        cmd = self.login_cmd("-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no",
                             "-o", "ControlPath=none", self.ssh, "true")
        async with askpass(self.ctl.with_suffix(".ask"), answer) as env:
            proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                                        stderr=asyncio.subprocess.PIPE, env=env)
            try:
                _, err = await asyncio.wait_for(proc.communicate(), 40)
            except asyncio.TimeoutError:
                proc.kill()
                raise web.HTTPGatewayTimeout(text=f"ssh {self.ssh}: no answer in 40 s") from None
        if not seen and "Host key verification failed" in err.decode("utf-8", "replace"):
            raise web.HTTPBadGateway(text=short(err.decode("utf-8", "replace").strip().splitlines()[-1], 300))
        return seen

    async def login(self, password: str, fingerprint: str) -> None:
        """Log in by password, for the page's Log in…: an ssh master (ControlMaster) for this
        computer, which mute's ssh calls go through while it lasts, until the network drops or
        a computer sleeps. `fingerprint` is the host key the user checked, for a computer ssh
        has none for yet; no other is accepted. The password is handed to ssh through
        mute-askpass and kept nowhere. Raises the web error to show."""
        if self.logging_in:
            raise web.HTTPConflict(text=f"Already logging in to {self.name}")
        self.logging_in = True
        asked = {"hostkey": "", "passwords": 0}

        def answer(question: str) -> str | None:
            if "(yes/no" in question:  # a host key ssh does not know: only the one the user checked
                m = HOSTKEY_QUESTION.search(question)
                asked["hostkey"] = m[2] if m else "?"
                return "yes" if m and fingerprint and m[2] == fingerprint else "no"
            if password and "password" in question.lower() and int(asked["passwords"]) < 2:
                asked["passwords"] = int(asked["passwords"]) + 1  # keyboard-interactive, then password: one try each
                return password
            return None

        try:
            if not is_alive(self.ctl):
                self.ctl.unlink(missing_ok=True)
                cmd = self.login_cmd("-o", "NumberOfPasswordPrompts=1", "-o", "ControlMaster=yes",
                                     "-o", f"ControlPath={self.ctl}", "-o", "ControlPersist=yes",
                                     "-o", "StreamLocalBindUnlink=yes",
                                     *(() if password else ("-o", "PasswordAuthentication=no", "-o", "KbdInteractiveAuthentication=no")),
                                     "-f", "-N", self.ssh)
                async with askpass(self.ctl.with_suffix(".ask"), answer) as env:
                    # -f: ssh goes on by itself once logged in (its own session, so it outlives
                    # a restart of mute, as the sessions do), and this one returns.
                    proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                                                stderr=asyncio.subprocess.PIPE, env=env, start_new_session=True)
                    try:
                        _, err = await asyncio.wait_for(proc.communicate(), 90)
                    except asyncio.TimeoutError:
                        proc.kill()
                        raise web.HTTPGatewayTimeout(text=f"ssh {self.ssh}: no answer in 90 s") from None
                said = err.decode("utf-8", "replace").strip()
                if proc.returncode != 0 or not is_alive(self.ctl):
                    if asked["hostkey"] and asked["hostkey"] != fingerprint:
                        raise web.HTTPConflict(text=f"Its host key is {asked['hostkey']}, not the one you checked" if fingerprint
                                               else f"Check its host key first: {asked['hostkey']}")
                    if "Permission denied" in said:
                        raise web.HTTPBadRequest(text="The password was refused" if password else "It wants a password")
                    lines = [line for line in said.splitlines() if line.strip()]
                    raise web.HTTPBadGateway(text=short(" / ".join(lines[-2:]), 300) or f"ssh failed ({proc.returncode})")
        finally:
            self.logging_in = False
        self.need, self.by_password = "", True
        self.wake.set()

    async def logout(self) -> None:
        """End the login by password: the master exits, and the tunnel with it."""
        if is_alive(self.ctl):
            await self.master("exit")
        self.by_password = False

    @property
    def dir(self) -> str:
        """The private folder there, as the remote shell spells it."""
        return f'"$HOME"/{shlex.quote(str(remote_settings()["dir"]).strip("/"))}'

    def set(self, state: str, detail: str = "") -> None:
        if (state, detail) != (self.state, self.detail):
            if state != self.state:
                log.info("computer %s: %s%s", self.name, state, f" ({detail})" if detail else "")
                self.since = now()
            self.state, self.detail = state, detail
            Bus.changed(save=False)

    def view(self) -> dict[str, Any]:
        snap = self.snap or {}
        return {"name": self.name, "ssh": self.ssh, "fixed": self.fixed, "state": self.state,
                "detail": self.detail, "since": self.since, "home": self.info.get("home", ""),
                "system": " ".join(x for x in (self.info.get("os", ""), self.info.get("arch", "")) if x),
                "agents": snap.get("agents") or [] if self.state == "online" else [],
                "default_folder": snap.get("default_folder") or "",
                "claude": (snap.get("remote") or {}).get("claude") or {},
                "need": self.need, "by_password": self.by_password,
                "held": tag_held(self.name, snap.get("held")) if self.state == "online" else None}

    def start(self) -> None:
        self.task = asyncio.create_task(self.run())

    @property
    def how(self) -> str:
        """How it is reached, as the page and the log say it."""
        return f"ssh {self.ssh}"

    async def run(self) -> None:
        backoff = 5
        while True:
            try:
                await self.connect()
                backoff = 5
                self.set("offline", "the connection dropped; reconnecting")
            except asyncio.CancelledError:
                raise
            except Stopped as e:  # a container: somebody's to start again; looked at now and then
                self.need, backoff = "", 10
                self.set("stopped", str(e))
            except Exception as e:  # noqa: BLE001 - shown in the Explorer, tried again
                self.need = login_need(e.said) if isinstance(e, SshError) else "make" if isinstance(e, NotMade) else ""
                self.set("offline", "ubw, which has your key, is locked: tried again once it is unlocked" if UBW_LOCKED and self.need == "password"
                         else NEEDS.get(self.need) or short(e, 300))
                log.warning("computer %s: %s", self.name, e)
            await self.close_link()
            if self.need:
                # Not again by itself: it waits for Log in (or Try again now). A password is
                # the user's to give, and a computer may ban an address whose logins keep failing;
                # an image that did not build or download would not the next time either.
                await self.wake.wait()
                self.wake.clear()
                backoff = 5
                continue
            try:
                await asyncio.wait_for(self.wake.wait(), backoff)
            except asyncio.TimeoutError:
                pass
            self.wake.clear()
            backoff = min(backoff * 2, 300)

    async def far_run(self, script: str, data: bytes = b"", timeout: float = 120) -> str:
        """`sh -c script` there, `data` on its stdin; its stdout, or an error with what it said."""
        cmd = self.ssh_cmd(self.ssh, "sh -c " + shlex.quote(script))
        try:
            proc = await asyncio.create_subprocess_exec(*cmd, stdin=asyncio.subprocess.PIPE,
                                                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            out, err = await asyncio.wait_for(proc.communicate(data), timeout)
        except asyncio.TimeoutError:
            raise RuntimeError(f"ssh {self.ssh}: no answer in {int(timeout)} s") from None
        except OSError as e:
            raise RuntimeError(f"{cmd[0]}: {e}") from None
        if proc.returncode != 0:
            text = (err or out).decode("utf-8", "replace")
            said = [line for line in text.splitlines() if line.strip()]
            raise SshError(" / ".join(said[-3:]) or f"ssh {self.ssh} failed ({proc.returncode})", text)
        return out.decode("utf-8", "replace")

    async def connect(self) -> None:
        cfg = remote_settings()
        version, data = bundle()
        self.need, self.by_password = "", is_alive(self.ctl)
        self.set("connecting", self.how + (" (logged in with a password)" if self.by_password else ""))
        out = await self.far_run(f'D={self.dir}; V={version}\n'
                                 'echo "home=$HOME"; echo "os=$(uname -s)"; echo "arch=$(uname -m)"\n'
                                 '[ -f "$D/bin/$V/server.py" ] && [ ! -L "$D/bin/$V" ] && echo bundle=1\n[ -x "$D/tools/uv" ] && echo "uv=$("$D/tools/uv" --version 2>/dev/null || echo ?)"\n'
                                 f'{MUSL_PROBE}\nexit 0', timeout=60)
        self.info = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        if not self.info.get("home"):
            raise RuntimeError(f"{self.how}: no answer from its shell")
        if self.info.get("bundle") != "1":
            self.set("deploying", f"copying mute ({len(data) // 1024} KB)")
            # Each older version gives way to a link to this one: the sessions started from it
            # keep its path for good (MUTE_BIN, PATH, the hooks a running Claude loaded), and
            # with the folder just deleted, every tool call there said "mute-hook: not found".
            await self.far_run(f'D={self.dir}; V={version}; mkdir -p "$D/bin" && chmod 700 "$D" && cd "$D/bin" && '
                               'rm -rf "$V.tmp" && mkdir "$V.tmp" && tar -xzf - -C "$V.tmp" && rm -rf "$V" && mv "$V.tmp" "$V" && '
                               'for old in *; do [ "$old" = "$V" ] || { rm -rf "$old" && ln -s "$V" "$old"; } || exit 1; done', data, timeout=300)
        # uv: copied when missing, and again when this one's version changed (asked for on
        # 2026-12-16). A new file in place of the old: the uv running mute there keeps its own,
        # and mute there runs on the new one from its next start.
        there, here = self.info.get("uv", ""), await version_here("uv")
        old = there.split()[1] if len(there.split()) > 1 else ""
        if not there or (here and old != here):
            self.set("deploying", "copying uv" if not there else f"updating uv to {here}")
            uv = await uv_binary(self.info.get("os", ""), self.info.get("arch", ""), "musl" in self.info)
            await self.far_run(f'D={self.dir}; mkdir -p "$D/tools" && chmod 700 "$D" && rm -rf "$D/tools/new" && mkdir "$D/tools/new" && '
                               'tar -xzf - -C "$D/tools/new" && mv -f "$D/tools/new/uv" "$D/tools/uv" && rmdir "$D/tools/new"',
                               await asyncio.to_thread(tar_bytes, [("uv", uv, 0o755)], self.PACK), timeout=300)  # 50 MB: seconds
            if there:
                log.info("computer %s: uv %s there now (was %s), from mute's next start there", self.name, here, old or there)
        # Every time: the Claude settings files and the config (small), then start it unless it runs.
        self.set("starting", "starting mute there (the first time, uv downloads Python)")
        await self.far_run(f'D={self.dir}; mkdir -p "$D/claude" && chmod 700 "$D" && tar -xzf - -C "$D"',
                           tar_bytes([("config.toml", self.config(), 0o644),
                                      *claude_settings_files(f'{self.info["home"]}/{str(cfg["dir"]).strip("/")}/claude')]))
        claude = await claude_wanted()
        token = claude_token()
        args = ["--remote", "--state", '"$D/state"', "--config", '"$D/config.toml"',
                "--claude-dir", self.claude_dir(), "--claude-version", shlex.quote(claude),
                "--claude-downloads", shlex.quote(str(cfg["claude_downloads"])), *self.more_args()]
        if self.claude_args():
            # With "=": what follows starts with dashes of its own, which argparse would take for options.
            args.append(f"--claude-args={shlex.quote(self.claude_args())}")
        start = f'''D={self.dir}; V={version}
mkdir -p "$D/state" && chmod 700 "$D" "$D/state" || exit 1
IFS= read -r token || true
umask 077
if [ -n "$token" ]; then printf '%s\\n' "$token" > "$D/state/claude-token"; else rm -f "$D/state/claude-token"; fi
pid=$(cat "$D/state/server.pid" 2>/dev/null)
# Whether that is mute: once the computer restarts (a container most of all, whose numbers start
# again from 1), it may be anybody's.
is_mute() {{
  if [ -r "/proc/$1/cmdline" ]; then a=$(tr "\\000" " " < "/proc/$1/cmdline"); else a=$(ps -o args= -p "$1" 2>/dev/null); fi
  case "$a" in *"/server.py --remote "*) return 0;; esac
  return 1
}}
if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && is_mute "$pid"; then
  if [ "$(cat "$D/state/version" 2>/dev/null)" = "$V" ] && [ -S "$D/state/mute.sock" ]; then echo running; exit 0; fi
  kill "$pid"; i=0; while kill -0 "$pid" 2>/dev/null && [ $i -lt 50 ]; do sleep 0.2; i=$((i+1)); done
fi
rm -f "$D/state/mute.sock"
export UV_CACHE_DIR="$D/cache/uv" UV_PYTHON_INSTALL_DIR="$D/python" UV_PYTHON_PREFERENCE={shlex.quote(str(cfg["python"]))}
export UV_NO_CONFIG=1 UV_NO_PROGRESS=1 CLAUDE_CONFIG_DIR="$D/claude" DISABLE_AUTOUPDATER=1
{self.exports()}
echo "$V" > "$D/state/version"
cd "$D" || exit 1
nohup "$D/tools/uv" run --quiet --script "$D/bin/$V/server.py" {" ".join(args)} </dev/null >"$D/state/server.out" 2>&1 &
pid=$!
echo "$pid" > "$D/state/server.pid"
i=0
while [ $i -lt 900 ]; do
  [ -S "$D/state/mute.sock" ] && {{ echo started; exit 0; }}
  kill -0 "$pid" 2>/dev/null || break
  sleep 0.2; i=$((i+1))
done
echo "mute did not start there:" >&2; tail -n 5 "$D/state/server.out" >&2; exit 1
'''
        said = await self.far_run(start, (token + "\n").encode(), timeout=240)
        log.info("computer %s: mute %s there (%s)", self.name, said.strip() or "started", version)
        # The tunnel: a socket file here, to mute's there.
        self.sock.parent.mkdir(parents=True, exist_ok=True)
        self.sock.unlink(missing_ok=True)
        folder = f'{self.info["home"]}/{str(cfg["dir"]).strip("/")}'
        await self.open_tunnel(f"{folder}/state/mute.sock", f"{folder}/bin/{version}/bin/mute-relay")
        self.http = aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=str(self.sock), keepalive_timeout=self.KEEPALIVE),
                                          timeout=aiohttp.ClientTimeout(total=None, sock_connect=10))
        self.claude_sent, self.claude_failed = "", ("", 0)
        await self.push_claude()  # mute there may have been started for an older one
        if claude != "none" and (prefs := {**await asyncio.to_thread(claude_state_prefs), **await asyncio.to_thread(self.trusted)}):
            try:  # this side's Claude preferences, so Claude there starts as it does here
                async with self.http.post("http://localhost/api/remote/claude-state", json=prefs,
                                          timeout=aiohttp.ClientTimeout(total=20)) as r:
                    if r.status != 200:
                        log.warning("computer %s: Claude's preferences: %s", self.name, short(await r.text(), 200))
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                log.warning("computer %s: Claude's preferences: %s", self.name, e)
        async with self.http.ws_connect("http://localhost/ws/events", heartbeat=None, max_msg_size=64 << 20) as ws:
            pinger = asyncio.create_task(self._ping(ws))
            told: asyncio.Task[None] | None = None
            try:
                while True:
                    msg = await ws.receive(timeout=45)
                    if msg.type != WSMsgType.TEXT:
                        break
                    data = json.loads(msg.data)
                    if data.get("type") == "state":
                        check_state(data)
                        self.snap = data
                        self.set("online", "")
                        told = told or asyncio.create_task(self.ready())
                        take_notes(self, data.get("notes") or [])
                        Bus.changed(save=False)
            except asyncio.TimeoutError:
                log.warning("computer %s: silent for 45 s; reconnecting", self.name)
            finally:
                pinger.cancel()
                if told:
                    told.cancel()

    # -- what a container has its own of (Container)

    KEEPALIVE = 15.0  # how long an idle connection through the tunnel is kept
    PACK = 6  # gzip's level for what is copied there

    def config(self) -> bytes:
        return remote_config()

    def claude_dir(self) -> str:
        """Where the Claude there is, as the remote shell spells it."""
        return '"$D/claude-bin"'

    def exports(self) -> str:
        """More of the environment of mute there, and so of its sessions, as sh."""
        return ""

    def claude_args(self) -> str:
        return str(remote_settings()["claude_args"] or "").strip()

    def more_args(self) -> list[str]:
        return []

    def trusted(self) -> dict[str, list[str]]:
        """Folders there the person already trusts, for Claude not to ask again: none can be known
        to be the same ones as here."""
        return {}

    async def ready(self) -> None:
        """Called at each connection, once its first state is here."""

    async def open_tunnel(self, far: str, relay: str) -> None:
        """self.sock here, joined to the socket file `far` there."""
        fwd = f"{self.sock}:{far}"
        if is_alive(self.ctl):
            # Through the login by password, whose master holds the forward: a client's -N -L
            # would hand it over and exit. One left from before a restart of mute goes first,
            # as the master takes the same one again as done without binding it.
            await self.master("cancel", "-L", fwd)
            self.sock.unlink(missing_ok=True)
            rc, err = await self.master("forward", "-L", fwd)
            if rc:
                raise RuntimeError(f"the SSH tunnel did not open: {short(err, 200) or rc}")
            self.forward = fwd
        else:
            self.tunnel = await asyncio.create_subprocess_exec(
                *self.ssh_cmd("-N", "-o", "ExitOnForwardFailure=yes", "-o", "StreamLocalBindUnlink=yes", "-L", fwd, self.ssh),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        for _ in range(150):
            if is_alive(self.sock):
                break
            if self.tunnel and self.tunnel.returncode is not None:
                err = (await self.tunnel.stderr.read()).decode("utf-8", "replace").strip() if self.tunnel.stderr else ""
                raise RuntimeError(f"the SSH tunnel stopped: {short(err, 200) or self.tunnel.returncode}")
            await asyncio.sleep(0.1)
        else:
            raise RuntimeError("the SSH tunnel did not open")

    async def _ping(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        while True:
            await asyncio.sleep(15)
            await ws.send_str("ping")
            try:
                await self.push_claude()  # Claude updated here: there too
            except Exception as e:  # noqa: BLE001 - the pings go on
                log.warning("computer %s: Claude's version: %s", self.name, e)

    async def push_claude(self) -> None:
        """Tells mute there which Claude to run: the one here (or the config's). It installs it
        beside the one it has and points `claude` there to it; the Claudes running keep theirs,
        and the next one started gets it (asked for on 2026-12-16). Costs a stat when nothing
        changed (version_here)."""
        want = await claude_wanted()
        if want == "none" or want == self.claude_sent or not self.http or not CLAUDE_VERSION_RE.fullmatch(want):
            return
        if self.claude_failed[0] == want and now() < self.claude_failed[1]:
            return  # refused a moment ago: not again every 15 s
        self.claude_failed = (want, now() + 600)
        try:
            async with self.http.post("http://localhost/api/remote/claude", json={"version": want},
                                      timeout=aiohttp.ClientTimeout(total=20)) as r:
                if r.status == 200:
                    if self.claude_sent:
                        log.info("computer %s: Claude %s there for the next ones (was %s)", self.name, want, self.claude_sent)
                    self.claude_sent, self.claude_failed = want, ("", 0)
                else:
                    log.warning("computer %s: Claude %s: %s", self.name, want, short(await r.text(), 200))
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            log.warning("computer %s: Claude %s: %s", self.name, want, e)

    async def close_link(self) -> None:
        self.snap = None
        if self.http:
            await self.http.close()
            self.http = None
        if self.tunnel and self.tunnel.returncode is None:
            self.tunnel.terminate()
            try:
                await asyncio.wait_for(self.tunnel.wait(), 5)
            except asyncio.TimeoutError:
                self.tunnel.kill()
        self.tunnel = None
        if self.forward:
            fwd, self.forward = self.forward, ""
            await self.master("cancel", "-L", fwd)
        self.sock.unlink(missing_ok=True)
        Bus.changed(save=False)

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        await self.close_link()

    async def request(self, method: str, path: str, query: Any = None, body: Any = None, data: bytes | None = None) -> web.Response:
        if self.state != "online" or not self.http:
            raise web.HTTPServiceUnavailable(text=f"{self.name} is not connected" + (f": {self.detail}" if self.detail else ""))
        try:
            async with self.http.request(method, f"http://localhost{path}", params=query, timeout=aiohttp.ClientTimeout(total=120),
                                         **({"json": body} if data is None else {"data": data})) as r:
                data, ctype = await r.read(), r.content_type
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise web.HTTPBadGateway(text=f"{self.name}: {short(e, 200) or type(e).__name__}") from None
        if ctype == "application/json":
            try:
                obj = tag_ids(self.name, json.loads(data))
            except (ValueError, RecursionError):
                raise web.HTTPBadGateway(text=f"{self.name}: its answer makes no sense") from None
            if isinstance(obj, dict) and REMOTE_ID.match(str(obj.get("id", ""))):
                obj["host"] = self.name  # a session or project: the page files it under its computer
            return web.json_response(obj, status=r.status)
        # Text, whatever it says it is: a page from there would run here as mute's own, which opens
        # shells. (A file's bytes get their own headers, raw_headers, in to_remote.)
        return web.Response(body=data, status=r.status, headers={"Content-Type": "text/plain; charset=utf-8", "X-Content-Type-Options": "nosniff",
                                                                 "Content-Security-Policy": "default-src 'none'; sandbox"})

    async def remove(self) -> str:
        """Stop it there: its sessions closed, mute stopped, its folder deleted. What went wrong, if anything."""
        if self.state == "online" and self.snap:
            for s in self.snap.get("sessions") or []:
                try:
                    await self.request("DELETE", f"/api/sessions/{s['id']}")
                except web.HTTPException:
                    pass
        await self.stop()
        try:
            await self.far_run(f'D={self.dir}; [ -d "$D" ] || exit 0\n'
                               'procs() { if command -v ps >/dev/null 2>&1; then ps -eo pid=,args=; else for p in /proc/[0-9]*; do '
                               'printf "%s %s\\n" "${p#/proc/}" "$(tr "\\000" " " < "$p/cmdline" 2>/dev/null)"; done; fi; }\n'
                               'procs | while read -r pid args; do case "$args" in *"$D/"*) kill "$pid" 2>/dev/null;; esac; done\n'
                               'sleep 1; rm -rf "$D"', timeout=60)
        except RuntimeError as e:
            return str(e)
        finally:
            await self.logout()
        return ""


def take_notes(r: Remote, notes: list[dict[str, Any]]) -> None:
    """Another computer's new notes join the bell here (which pushes them to the phone), and
    follow when they are marked read there (their session closed, the question answered)."""
    have = {n["remote"]: n for n in NOTES if n.get("remote")}
    for rn in reversed(notes):  # oldest first
        key = f"{r.name}:{rn.get('id')}"
        n = have.get(key)
        if n:
            if rn.get("read") and not n["read"]:
                n["read"] = True
                Bus.changed()
            continue
        if rn.get("read") or rn.get("source") == "ntfy":
            continue
        n = add_note(str(rn.get("title") or ""), str(rn.get("body") or ""), url=str(rn.get("url") or ""),
                     source=str(rn.get("source") or "mute"), session=tag_ids(r.name, {"session": rn.get("session") or ""})["session"],
                     project=tag_ids(r.name, {"project": rn.get("project") or ""})["project"],
                     push=bool(rn.get("push", True)), kind=str(rn.get("kind") or ""))
        n["remote"], n["host"] = key, r.name


def tag_held(name: str, held: dict[str, Any] | None) -> dict[str, Any] | None:
    return {**held, "unlock": f"{held['unlock']}@{name}" if ID.match(held.get("unlock") or "") else ""} if held else None


def remote_parts() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    sessions: list[dict[str, Any]] = []
    projects: list[dict[str, Any]] = []
    for r in HOSTS.values():
        if r.state == "online" and r.snap:
            for out, kind in ((sessions, "sessions"), (projects, "projects")):
                out += [{**tag_ids(r.name, x), "host": r.name} for x in r.snap.get(kind) or [] if isinstance(x, dict) and ID.match(str(x.get("id")))]
    return sessions, projects


def ssh_aliases() -> list[str]:
    """The Host names in ~/.ssh/config (and the files it includes), without wildcards."""
    names: list[str] = []
    seen: set[Path] = set()

    def read(path: Path) -> None:
        if path in seen or not path.is_file():
            return
        seen.add(path)
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            return
        for line in lines:
            words = line.strip().split()
            if len(words) < 2 or words[0].startswith("#"):
                continue
            key = words[0].lower()
            if key == "host":
                names.extend(w for w in words[1:] if not any(c in w for c in "*?!") and SSH_TARGET.match(w))
            elif key == "include":
                for pattern in words[1:]:
                    p = os.path.expanduser(pattern)
                    for f in sorted(glob.glob(p if os.path.isabs(p) else str(Path.home() / ".ssh" / p))):
                        read(Path(f))

    read(Path.home() / ".ssh" / "config")
    return list(dict.fromkeys(names))


def host_name_for(ssh: str) -> str:
    name = re.sub(r"[^a-z0-9-]+", "-", ssh.split("@")[-1].split(".")[0].lower()).strip("-")[:31]
    return name or "computer"


def save_hosts() -> None:
    write_json(STATE / "hosts.json", {n: {"container": r.spec} if isinstance(r, Container) else {"ssh": r.ssh}
                                      for n, r in HOSTS.items() if not r.fixed})


def load_hosts() -> None:
    computers = remote_settings().get("computers") or {}
    for name, ssh in computers.items() if isinstance(computers, dict) else []:
        if HOST_NAME.match(str(name)) and SSH_TARGET.match(str(ssh)) and str(name) != HOST.lower():
            HOSTS[str(name)] = Remote(str(name), str(ssh), fixed=True)
        else:
            log.warning("[remote.computers] %s = %r: needs a name of a-z, 0-9 and - and an ssh host", name, ssh)
    for name, entry in read_json(STATE / "hosts.json", {}).items():
        spec = entry.get("container")
        if name not in HOSTS and HOST_NAME.match(name) and isinstance(spec, dict) and CONTAINER_ID.match(str(spec.get("id", ""))):
            HOSTS[name] = Container(name, spec)
        elif name not in HOSTS and HOST_NAME.match(name) and SSH_TARGET.match(str(entry.get("ssh", ""))):
            HOSTS[name] = Remote(name, str(entry["ssh"]))


# ---------------------------------------------------------------- containers
# (asked for on 2026-12-30: "create a new docker container and code from within a container")
#
# A container is one more other computer (`Remote`), reached with `docker exec` instead of SSH:
# the same private folder with mute, uv and Claude in it, the same projects and sessions with
# ids ending in @<name>. One made here (New container…) works on a clone of its own of the
# project's repo, at the path the folder has here. Nothing of this computer is mounted in it but
# Claude's program, read-only: no home folder, no ssh agent, no docker socket. What is committed
# there comes here when the person asks for it (`Container.bring`), onto branches, and is not
# checked out. One that already runs can be attached to: only mute's folder is put in it, and it
# is never stopped or deleted.
#
# The repo isn't shared, on purpose (the user's choice, the same day). The first version mounted
# the folder, with .git's config and hooks read-only, and a review found six ways around that: git
# runs programs that a repo's config names, so a repo an agent can write to is a way out of its
# container as soon as somebody, or this mute, runs git in it here. Git here only ever speaks git's
# protocol with the clone, whose side of it runs in the container.

CONTAINER_DEFAULTS: dict[str, Any] = {
    "docker": "docker",  # the program
    "image": "mcr.microsoft.com/devcontainers/base:debian",  # what New container… offers first: git, curl, sudo
    "claude_args": None,  # added to `claude` in them; None = [remote] claude_args
    "run_args": [],       # more options for `docker run`, e.g. ["--memory=8g"]
}
DOCKERFILES = ("Dockerfile", "Containerfile", ".devcontainer/Dockerfile")
IMAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,254}$")  # never an option
CONTAINER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
CONTAINER_TOOLS = "/opt/mute"  # <state>/claude and <state>/opencode in each of them, read-only
# What keeps a container up: nothing of the image's own runs, and `docker stop` ends it at once.
CONTAINER_IDLE = "while :; do sleep 86400 & wait $!; done"
# Before its clone, as root: git, which many images lack, and a folder for the clone.
CONTAINER_GIT = r'''if ! command -v git >/dev/null 2>&1; then
  { if command -v apk; then apk add --no-cache git
    elif command -v apt-get; then apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends git ca-certificates
    elif command -v dnf; then dnf install -y git
    elif command -v microdnf; then microdnf install -y git
    elif command -v yum; then yum install -y git
    elif command -v zypper; then zypper -n install git
    elif command -v pacman; then pacman -Sy --noconfirm git
    fi; } >/tmp/mute-git.log 2>&1
  command -v git >/dev/null 2>&1 || { tail -n 5 /tmp/mute-git.log >&2; echo "the image has no git, and it could not be installed" >&2; exit 1; }
  rm -f /tmp/mute-git.log
fi
[ -z "$(ls -A "$1" 2>/dev/null)" ] || { echo "the image already has something in $1" >&2; exit 1; }
top=$1  # the first folder that isn't there: all that is made is the user's, as worktrees go beside the clone
while [ "${top%/*}" ] && [ ! -e "${top%/*}" ]; do top=${top%/*}; done
mkdir -p "$1" && chown -R "$2" "$top"'''
# Its shell: the one /etc/passwd gives it, unless that is none.
CONTAINER_SHELL = r'''best=/bin/sh
for s in /bin/bash /usr/bin/bash; do [ -x "$s" ] && { best=$s; break; }; done
case "$shell" in ""|/bin/sh|*/nologin|*/false) shell=$best;; esac
[ -x "$shell" ] || shell=$best
'''
# As root, at each connection: the user it works as (this one's ids) is in /etc/passwd with a home
# folder, which bash, git and Claude need, and git has a name to commit with.
CONTAINER_SETUP = r'''U=$1 G=$2 N=$3 home= shell= have=
while IFS=: read -r n x u g c h s; do
  [ "$u" = "$U" ] && { have=$n home=$h shell=$s; break; }
done < /etc/passwd
''' + CONTAINER_SHELL + r'''if [ -z "$have" ]; then
  while IFS=: read -r n x; do [ "$n" = "$N" ] && { N=mute-$N; break; }; done < /etc/passwd
  have=$N home=/home/$N
  [ -n "$(tail -c 1 /etc/passwd)" ] && echo >> /etc/passwd
  echo "$N:x:$U:$G:$N:$home:$shell" >> /etc/passwd || exit 1
fi
case "$home" in ""|/|/nonexistent|/dev/null) home=/home/$have;; esac
mkdir -p "$home" && chown "$U:$G" "$home" || exit 1
[ -n "$4" ] && git config --system user.name "$4"
[ -n "$5" ] && git config --system user.email "$5"
''' + MUSL_PROBE + r'''
echo "home=$home"; echo "shell=$shell"'''
# In one attached to: who its own user is.
CONTAINER_LOOK = r'''u=$(id -u) shell=
while IFS=: read -r n x i g c h s; do [ "$i" = "$u" ] && { shell=$s; break; }; done < /etc/passwd
''' + CONTAINER_SHELL + MUSL_PROBE + r'''
echo "home=$HOME"; echo "shell=$shell"'''
# What its clone ($1) has beside its branches, a line each: `head N SHA FOLDER`, a HEAD on no branch
# (N: which worktree, 1 the clone itself; agents make others there); `changes N`, files changed in one,
# or `unknown FOLDER` where git won't say (a worktree made as root); `stash SHA`; `tag SHA NAME`.
# Without git's optional locks: an agent's own git command would fail on ours.
CONTAINER_LOOSE = r'''cd "$1" && git rev-parse --git-dir >/dev/null || exit 1
export GIT_OPTIONAL_LOCKS=0
trees=$(git worktree list --porcelain) && stashes=$(git stash list --format="stash %H") && tags=$(git for-each-ref --format="tag %(objectname) %(refname:strip=2)" refs/tags) || exit 1
printf "%s\n%s\n" "$stashes" "$tags"
i=0
printf "%s\n" "$trees" | while read -r k v; do
  case "$k" in
    worktree) i=$((i+1)) tree=$v
      [ -d "$tree" ] || continue
      if said=$(git -C "$tree" status --porcelain 2>/dev/null); then
        [ -z "$said" ] || echo "changes $(printf "%s\n" "$said" | wc -l)"
      else echo "unknown $tree"; fi;;
    HEAD) head=$v;;
    detached) echo "head $i $head $tree";;
  esac
done'''
# Asked in a container, of the addresses this computer may have from there: whether this mute
# answers. On a Mac it does without a token (host.docker.internal comes in as from the Mac itself),
# and through a reverse proxy, whose address it is then.
CONTAINER_REACH = r'''import http.client, json, ssl, sys, threading
from urllib.parse import urlsplit
found = set()
def ask(url):
    u = urlsplit(url)
    try:
        c = (http.client.HTTPSConnection(u.hostname, u.port, timeout=3, context=ssl._create_unverified_context())
             if u.scheme == "https" else http.client.HTTPConnection(u.hostname, u.port, timeout=3))
        c.request("GET", u.path.rstrip("/") + "/api/folders?prefix=", headers={"Host": "localhost" if u.hostname == "host.docker.internal" else u.netloc})
        r = c.getresponse()
        if r.status == 200 and isinstance(json.loads(r.read(1 << 20)), list):
            found.add(url)
    except (OSError, ValueError, http.client.HTTPException):
        pass
asks = [threading.Thread(target=ask, args=(x,), daemon=True) for x in sys.argv[1:]]
for t in asks: t.start()
for t in asks: t.join(6)
print(next((x for x in sys.argv[1:] if x in found), ""))
'''


def container_settings() -> dict[str, Any]:
    return {**CONTAINER_DEFAULTS, **(CONFIG.get("containers") or {})}


def docker_program() -> str:
    return find_program(str(container_settings()["docker"]))


def need_docker() -> str:
    program = docker_program()
    if not program:
        raise RuntimeError("docker is not installed on this computer")
    return program


async def docker(*args: str, data: bytes | IO[bytes] | None = None, timeout: float = 60) -> tuple[int, str, str]:
    """docker's exit code, stdout and stderr; `data` (bytes, or a file) on its stdin. Whatever ends
    the wait ends docker too."""
    piped = isinstance(data, bytes)
    proc = await asyncio.create_subprocess_exec(
        need_docker(), *args, stdin=asyncio.subprocess.PIPE if piped else data or asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(data if piped else None), timeout)  # type: ignore[arg-type]
    except asyncio.TimeoutError:
        raise RuntimeError(f"docker {args[0]}: no answer in {int(timeout)} s") from None
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
    return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")


async def follow(*args: str, say: Callable[[str], None], env: dict[str, str], timeout: float = 3600) -> tuple[int, str]:
    """A long command's exit code and the end of what it wrote; `say` gets each line as it comes
    (progress that a \\r writes over included)."""
    proc = await asyncio.create_subprocess_exec(*args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                                                stderr=asyncio.subprocess.STDOUT, env=env)

    async def read() -> str:
        kept: list[str] = []
        rest = ""
        while chunk := await proc.stdout.read(65536):  # type: ignore[union-attr]
            *lines, rest = re.split(r"[\r\n]+", rest + chunk.decode("utf-8", "replace"))
            for line in filter(None, map(str.strip, lines)):
                kept.append(line)
                say(line)
            del kept[:-200]
        await proc.wait()
        return "\n".join([*kept, rest.strip()]).strip()

    try:
        out = await asyncio.wait_for(read(), timeout)
    except asyncio.TimeoutError:
        raise RuntimeError(f"{' '.join(args[:2])}: not done in {int(timeout / 60)} minutes") from None
    finally:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
    return proc.returncode or 0, out


def docker_said(text: str, limit: int = 300) -> str:
    """What docker's error comes down to, without its way of saying it is an error."""
    lines = [x.strip() for x in text.splitlines() if x.strip() and not x.startswith(("See 'docker", "Run 'docker"))]
    said = re.sub(r"^(docker: |Error response from daemon: |ERROR: )+", "", lines[-1] if lines else "")
    return short(said, limit)


def git_said(text: str) -> str:
    """Why git failed: the first line that says so, as the last ones only say that it did."""
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    return short(next((x for x in lines if x.startswith(("! [", "error: ", "Error response", "fatal: "))), lines[-1] if lines else ""), 300)


def state_label() -> str:
    """This mute, on the containers it makes: another one's are never touched."""
    return hashlib.sha256(str(STATE).encode()).hexdigest()[:16]


# -- Claude and opencode for containers: one copy on this computer, for all of them

STORE_LOCKS: dict[str, asyncio.Lock] = {}  # by program and platform: one at a time


def program_store(name: str, plat: str) -> Path:
    return STATE / name / plat


def stored(name: str, plat: str) -> str:
    """The version of claude or opencode the store has for `plat`, or ""."""
    link = program_store(name, plat) / "bin" / name
    return os.readlink(link).split("/")[1] if link.is_symlink() and link.exists() else ""


async def store_own(name: str, plat: str, version: str) -> bool:
    """This computer's own claude or opencode into the store, if it is that version and runs on
    `plat`: a hard link, which takes no more disk, or a copy when the store is on another."""
    target = program_store(name, plat) / version / name
    target.parent.mkdir(parents=True, exist_ok=True)
    for d in (STATE / name, program_store(name, plat), target.parent):
        d.chmod(0o755)  # docker without root is another user to them
    own = os.path.realpath(find_program(name) or "/nonexistent")
    if plat != claude_platform() or await version_here(name) != version or not is_program(own):
        return False
    part = part_file(target)
    try:
        os.link(own, part)
    except OSError:  # another disk
        try:
            await asyncio.to_thread(shutil.copyfile, own, part)
            part.chmod(0o755)
        except OSError:
            part.unlink(missing_ok=True)
            raise
    part.replace(target)
    return True


async def store_claude(plat: str, version: str, say: Callable[[str], None]) -> None:
    """Claude `version` for `plat` in the store, and its bin/claude pointing to it: this
    computer's own when it is the same, else Anthropic's download. The version before stays for
    the Claudes still running from it."""
    async with STORE_LOCKS.setdefault(f"claude {plat}", asyncio.Lock()):
        if stored("claude", plat) == version:
            return
        store = program_store("claude", plat)
        target = store / version / "claude"
        if not target.exists() and not await store_own("claude", plat, version):
            say(f"downloading Claude {version}")
            loop = asyncio.get_running_loop()
            await asyncio.to_thread(download_claude, version, plat, target, str(remote_settings()["claude_downloads"]).rstrip("/"),
                                    lambda pct: loop.call_soon_threadsafe(say, f"downloading Claude {version}: {pct}%"))
        point_claude(store, version)
        log.info("containers: Claude %s (%s) ready", version, plat)


async def store_opencode(plat: str) -> None:
    """opencode in the store, as it is here: this computer's own, where that runs (the same kind of
    system and libc, and opencode's own program rather than npm's script). Not downloaded."""
    version = await version_here("opencode")
    if not CLAUDE_VERSION_RE.fullmatch(version) or stored("opencode", plat) == version:
        return
    async with STORE_LOCKS.setdefault(f"opencode {plat}", asyncio.Lock()):
        try:
            if stored("opencode", plat) != version and await store_own("opencode", plat, version):
                point_claude(program_store("opencode", plat), version, "opencode")
                log.info("containers: opencode %s (%s) ready", version, plat)
        except OSError as e:
            log.warning("containers: opencode %s (%s): %s", version, plat, e)


def opencode_logins() -> dict[str, Any]:
    """opencode's logins here that are API keys. Not a browser's: those renew themselves, and two
    computers with the same one would log each other out."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "opencode" / "auth.json"
    got = read_json(data, {})
    return {k: v for k, v in got.items() if isinstance(v, dict) and v.get("type") == "api"} if isinstance(got, dict) else {}


def is_program(path: str) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


class Container(Remote):
    """A container, as another computer. `spec` is what hosts.json keeps of it: `id`, docker's name
    for it, and `ips`, its addresses. For one made here also `made`, `uid` (on its label), `image` or
    `dockerfile`, `project` (the one it was made from), `folder` (that project's), `top` (the repo
    or worktree it is in, and the clone's path in the container), `main` (the main clone), `branch`
    and the commit `at` which it starts, `ports`, `bypass`; `make` until it is made and has its
    clone, `todo`, what is left to do once it is up, and `brought`, by branch there, what `bring`
    put here: {to, sha, new}."""

    KEEPALIVE = 60.0  # each connection is a `docker exec`: about 100 ms to open
    PACK = 0  # it stays on this computer

    def __init__(self, name: str, spec: dict[str, Any]) -> None:
        super().__init__(name, "")
        self.spec = spec
        self.home, self.shell, self.plat = "", "", ""
        self.gateways: list[str] = []
        self.reach = ""                  # where this mute answers from inside it, if it does
        self.halting = False
        self.fetching = asyncio.Lock()   # refs/mute/<name>/ is one place
        self.server: asyncio.AbstractServer | None = None
        self.links: set[asyncio.Task[None]] = set()
        self.storing: asyncio.Task[None] | None = None
        self.store_note: dict[str, str] = {}
        self.store_failed: tuple[str, float] = ("", 0)

    @property
    def id(self) -> str:
        return str(self.spec["id"])

    @property
    def made(self) -> bool:
        return bool(self.spec.get("made"))

    @property
    def ips(self) -> list[str]:
        """Its addresses: they may not ask this mute anything (guard)."""
        return self.spec.get("ips") or []

    @property
    def how(self) -> str:
        return f"docker exec {self.id}"

    def view(self) -> dict[str, Any]:
        v = super().view()
        if self.store_note and self.state == "online":
            v["claude"] = self.store_note
        v["container"] = {"id": self.id, "made": self.made, "reach": self.reach,
                          **{k: self.spec.get(k) or "" for k in ("image", "dockerfile", "folder", "top", "project", "branch")},
                          "root": shlex.join([docker_program() or "docker", "exec", "-it", "-u", "0", self.id, "sh", "-c",
                                              f"cd {shlex.quote(str(self.spec.get('folder') or self.home or '/'))} 2>/dev/null; "
                                              "command -v bash >/dev/null 2>&1 && exec bash || exec sh"])}
        return v

    # -- docker

    async def inspect(self) -> dict[str, Any] | None:
        code, out, err = await docker("container", "inspect", self.id, timeout=30)
        if code == 0:
            return json.loads(out)[0]
        if "no such container" in err.lower():
            return None
        raise RuntimeError(docker_said(err) or "docker does not answer")

    def ours(self, info: dict[str, Any]) -> bool:
        labels = (info.get("Config") or {}).get("Labels") or {}
        return labels.get("mute.state") == state_label() and labels.get("mute.id") == self.spec.get("uid")

    def note_ips(self, info: dict[str, Any] | None) -> list[dict[str, Any]]:
        """Its networks, as docker says; its addresses are kept, or forgotten once it doesn't run:
        docker gives them to the next container."""
        running = info is not None and (info.get("State") or {}).get("Running")
        nets = [n for n in (((info or {}).get("NetworkSettings") or {}).get("Networks") or {}).values() if n] if running else []
        ips = sorted({ip for n in nets for ip in (n.get("IPAddress"), n.get("GlobalIPv6Address")) if ip})
        if ips != self.ips:
            self.spec["ips"] = ips
            save_hosts()
        return nets

    def as_user(self) -> list[str]:
        """Who mute and its sessions are there: this user, or for one attached to, its own."""
        env = [x for k, v in (("HOME", self.home), ("SHELL", self.shell)) if v for x in ("-e", f"{k}={v}")]
        return [*(["-u", f"{os.getuid()}:{os.getgid()}"] if self.made else []), *env]

    async def far_run(self, script: str, data: bytes = b"", timeout: float = 120) -> str:
        code, out, err = await docker("exec", "-i", *self.as_user(), self.id, "sh", "-c", script, data=data, timeout=timeout)
        if code != 0:
            said = [line for line in (err or out).splitlines() if line.strip()]
            raise RuntimeError(short(" / ".join(said[-3:]), 300) or f"{self.how} failed ({code})")
        return out

    async def connect(self) -> None:
        self.need = self.reach = ""
        await self.ensure()
        await super().connect()

    async def ensure(self) -> None:
        """It exists and runs, with its user set up; Stopped when it doesn't run."""
        if self.halting:
            raise Stopped("stopping")
        info = await self.inspect()
        if info is not None and self.made and not self.ours(info):
            raise NotMade(f"docker already has a container called {self.id}, which is not this one")
        if self.spec.get("make"):
            info = await self.make()
        nets = self.note_ips(info)
        if info is None:
            raise RuntimeError("the container is gone: it was removed outside mute")
        state = info.get("State") or {}
        if not state.get("Running"):
            raise Stopped("it ran out of memory" if state.get("OOMKilled") else "")
        self.gateways = [n["Gateway"] for n in nets if n.get("Gateway")]
        if self.made:
            user = re.sub(r"[^a-z0-9_-]", "", pwd.getpwuid(os.getuid()).pw_name.lower()) or "me"
            who = [(await git(self.repo() or "/", "config", key, timeout=10))[1].strip() for key in ("user.name", "user.email")]
            out = await self.root(CONTAINER_SETUP, str(os.getuid()), str(os.getgid()), user, *who)
        else:
            code, out, err = await docker("exec", self.id, "sh", "-c", CONTAINER_LOOK, timeout=30)
            if code != 0:
                raise RuntimeError(docker_said(err or out) or "the container has no working shell")
        got = dict(x.split("=", 1) for x in out.split("\n") if "=" in x)
        self.home, self.shell = got.get("home", ""), got.get("shell", "")
        # What runs there can write these, and the home goes into a command typed here (`root`):
        # a control character in it would be a key pressed in this computer's shell.
        if not all(x.startswith("/") and x.isprintable() for x in (self.home, self.shell)):
            self.home = self.shell = ""
            raise RuntimeError("its user's home folder or shell, in its /etc/passwd, is not a path")
        arch = {"amd64": "x64", "arm64": "arm64"}.get(await self.arch(info), "x64")
        self.plat = f"linux-{arch}{'-musl' if got.get('musl') else ''}"
        if self.made:
            await store_opencode(self.plat)  # before mute there looks for it

    async def arch(self, info: dict[str, Any]) -> str:
        return (await docker("image", "inspect", "-f", "{{.Architecture}}", str(info.get("Image") or ""), timeout=30))[1].strip()

    async def root(self, script: str, *args: str, timeout: float = 30) -> str:
        """`script` there as root, in one made here."""
        code, out, err = await docker("exec", "-u", "0", self.id, "sh", "-c", script, "mute", *args, timeout=timeout)
        if code != 0:
            if len(err) > 300:
                log.warning("container %s:\n%s", self.name, err[-3000:])
            raise RuntimeError(docker_said(err or out) or "the container has no working shell")
        return out

    async def make(self) -> dict[str, Any]:
        """The container and its clone, whole or not at all: one that mute was stopped in the middle
        of is made again. What went wrong is the user's to see to: it is not tried again by itself."""
        try:
            await self.discard()
            await self.create()
            if self.spec.get("top"):
                await self.clone()
            info = await self.inspect()
            if info is None or not (info.get("State") or {}).get("Running"):
                raise RuntimeError("it stopped as soon as it had started")
        except (RuntimeError, OSError) as e:
            with contextlib.suppress(RuntimeError, OSError):
                await self.discard()  # one that did not start is left behind too, "Created"
                self.note_ips(None)  # docker gives its address to the next
            raise e if isinstance(e, NotMade) else NotMade(str(e)) from None
        self.spec.pop("make", None)
        save_hosts()
        return info

    async def create(self) -> None:
        """Its image (built from the project's Dockerfile, pulled, or here already), then the container."""
        spec, cfg = self.spec, container_settings()
        image = str(spec.get("image") or "")
        if spec.get("dockerfile"):
            file, image = os.path.join(str(spec["folder"]), spec["dockerfile"]), self.id
            self.set("creating", "building its image")
            code, out = await self.watch("build", "-t", image, "--label", f"mute.state={state_label()}", "-f", file, os.path.dirname(file),
                                         say=lambda x: self.set("creating", f"building its image: {short(x, 120)}"))
            if code != 0:
                log.warning("container %s: its image was not built:\n%s", self.name, out[-3000:])
                raise NotMade(f"{spec['dockerfile']} did not build: {docker_said(out)}")
        elif (await docker("image", "inspect", image, timeout=30))[0] != 0:
            await self.pull(image)
        self.set("creating", "starting it")
        code, out, _ = await docker("image", "inspect", "-f", "{{json .Config.Env}}", image, timeout=30)
        env = json.loads(out) or [] if code == 0 else []
        for name in ("claude", "opencode"):
            (STATE / name).mkdir(parents=True, exist_ok=True)
        args = ["run", "-d", "--init", "--name", self.id, "--hostname", self.name, "--restart", "unless-stopped",
                "--label", f"mute.state={state_label()}", "--label", f"mute.id={spec['uid']}", "--label", f"mute.name={self.name}",
                "--user", f"{os.getuid()}:{os.getgid()}",
                *(x for n in ("claude", "opencode") for x in ("--mount", f"type=bind,src={STATE / n},dst={CONTAINER_TOOLS}/{n},readonly")),
                *(x for p in spec.get("ports") or [] for x in ("-p", f"127.0.0.1:{p}")),
                *([] if any(e.startswith(("LANG=", "LC_ALL=")) for e in env) else ["-e", "LANG=C.UTF-8"]),
                *map(str, cfg["run_args"] or []), "--entrypoint", "/bin/sh", image, "-c", CONTAINER_IDLE]
        code, out, err = await docker(*args, timeout=120)
        if code != 0:
            raise NotMade(docker_said(err or out) or "docker did not start it")
        self.note_ips(await self.inspect())  # before anything of the repo's runs there
        log.info("container %s made from %s for %s", self.name, spec.get("dockerfile") or image, spec.get("folder") or "itself")

    async def watch(self, *args: str, say: Callable[[str], None]) -> tuple[int, str]:
        return await follow(need_docker(), *args, say=say, env={**os.environ, "BUILDKIT_PROGRESS": "plain"})

    async def pull(self, image: str) -> None:
        layers: dict[str, bool] = {}

        def line(x: str) -> None:
            layer, _, what = x.partition(": ")
            if re.fullmatch(r"[0-9a-f]{12}", layer):
                layers[layer] = what.startswith(("Pull complete", "Already exists"))
                self.set("creating", f"downloading {image}: {sum(layers.values())} of {len(layers)} layers")

        self.set("creating", f"downloading {image}")
        code, out = await self.watch("pull", image, say=line)
        if code != 0:
            raise NotMade(f"{image} was not downloaded: {docker_said(out)}")

    async def discard(self) -> str:
        """Delete it. If the one of that name is not this mute's, it is left alone, and that is
        returned; an error means that it may be there still."""
        info = await self.inspect()
        if info is None:
            return ""
        if not self.ours(info):
            return f"{self.id} is not this mute's container"
        code, _, err = await docker("rm", "-f", "-v", self.id, timeout=60)
        if code != 0 and await self.inspect() is not None:
            raise RuntimeError(docker_said(err) or "docker did not delete it")
        return ""

    async def power(self, on: bool) -> None:
        """Start it, or stop it: mute there first, so it keeps what its terminals showed. Its
        sessions end, and come back when it is started."""
        if on:
            code, _, err = await docker("start", self.id, timeout=60)
        else:
            self.halting = True
            try:
                if self.state == "online":
                    with contextlib.suppress(RuntimeError):
                        await self.far_run(f'D={self.dir}; pid=$(cat "$D/state/server.pid") && kill "$pid" && i=0 && '
                                           'while kill -0 "$pid" 2>/dev/null && [ $i -lt 40 ]; do sleep 0.1; i=$((i+1)); done', timeout=10)
                code, _, err = await docker("stop", "-t", "3", self.id, timeout=60)
            finally:
                self.halting = False
        if code != 0:
            raise web.HTTPBadGateway(text=docker_said(err) or "docker refused")
        self.wake.set()

    async def remove(self) -> str:
        if not self.made:
            return await super().remove()
        await self.stop()
        if not docker_program():
            return "docker is not installed on this computer any more"
        try:
            problem = await self.discard()
        except (RuntimeError, OSError) as e:
            # It stays in mute, tried again as before: forgotten, one that still runs could not be
            # deleted from the page, and could use this mute (guard).
            self.start()
            raise web.HTTPBadGateway(text=f"{self.name} was not deleted: {short(e, 300)}") from None
        if self.spec.get("dockerfile") and not problem:
            with contextlib.suppress(RuntimeError, OSError):
                await docker("rmi", self.id, timeout=60)  # the image built for it; its layers stay in docker's cache
        return problem

    # -- the code in one made here

    def repo(self) -> str:
        """The repo here that its clone came from: where the project is, or the main clone once
        that is gone (a worktree removed)."""
        return next((x for x in (str(self.spec.get("top") or ""), str(self.spec.get("main") or "")) if x and os.path.isdir(x)), "")

    def git_url(self) -> str:
        """Its clone, for git here: the other side of the exchange is git in the container, so git
        here reads nothing of that repo but the objects it is sent."""
        words = [need_docker(), "exec", "-i", *self.as_user(), self.id, "git", "-c", "uploadpack.allowAnySHA1InWant=true", "%s", str(self.spec["top"])]
        return "ext::" + " ".join(w if w == "%s" else w.replace("%", "%%").replace(" ", "% ") for w in words)

    async def clone(self) -> None:
        """A clone of the project's repo there, at the same path: the branch, what is known here of
        origin's, and the tags, pushed from here into an empty repo, so it needs no key. What isn't
        committed stays here, but for what .worktreeinclude lists (as for a new worktree)."""
        top, branch, at = str(self.spec["top"]), str(self.spec["branch"]), str(self.spec["at"])
        there = f"cd {shlex.quote(top)} && "
        self.set("creating", "copying the repo")
        await self.root(CONTAINER_GIT, top, f"{os.getuid()}:{os.getgid()}", timeout=600)
        await self.far_run(there + "git init -q && git config receive.shallowUpdate true && git symbolic-ref HEAD refs/heads/mute-clone")

        def say(line: str) -> None:
            if m := re.match(r"Writing objects: +(\d+%)", line):
                self.set("creating", f"copying the repo: {m[1]}")

        head = (await git(top, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", timeout=10))[1].strip()
        pushes = [[f"{at}:refs/heads/{branch}", "+refs/remotes/origin/*:refs/remotes/origin/*", "refs/tags/*:refs/tags/*"]]
        if (await git(top, "rev-parse", "--is-shallow-repository", timeout=10))[1].strip() == "true":
            # git takes one ref a push where they share an edge of the history: the ones that matter.
            pushes = [pushes[0][:1]]
            for ref in dict.fromkeys(filter(None, (head, f"refs/remotes/origin/{branch}"))):
                if (await git(top, "rev-parse", "--verify", "--quiet", ref, timeout=10))[0] == 0:
                    pushes.append([f"+{ref}:{ref}"])
        for refs in pushes:
            code, out = await follow("git", "-C", top, "-c", "protocol.ext.allow=always", "push", "--progress", "--no-verify", "--no-signed",
                                     "--recurse-submodules=no", self.git_url(), *refs, say=say, env=git_env())
            if code != 0:
                log.warning("container %s: its repo was not copied:\n%s", self.name, out[-3000:])
                raise NotMade(f"the repo was not copied: {git_said(out) or code}")
        url = re.sub(r"^(https?://)[^/@]*@", r"\1", (await git(top, "config", "--get", "remote.origin.url", timeout=10))[1].strip())  # no login in it
        await self.far_run("; ".join([
            there + "git config --unset receive.shallowUpdate",
            *([f"git remote add origin {shlex.quote(url)}"] if url else []),
            *([f"git symbolic-ref refs/remotes/origin/HEAD {shlex.quote(head)}"] if head else []),
            f"GIT_LFS_SKIP_SMUDGE=1 git checkout -q {shlex.quote(branch)} -- && mkdir -p {shlex.quote(str(self.spec['folder']))}"]), timeout=600)
        copied: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        try:
            copied, skipped = await self.copy_includes(top, at)
        except Exception as e:  # noqa: BLE001 - it has its clone: it is made all the same
            log.exception("container %s: copying what .worktreeinclude lists failed", self.name)
            skipped = [{"path": ".worktreeinclude", "why": short(e, 150)}]
        log.info("container %s: %s cloned, on %s", self.name, top, branch)
        if p := PROJECTS.get(str(self.spec.get("project"))):
            project_log(p, "you", " · ".join(x for x in (f"Container {self.name} has a clone of its own, on {branch}", copies_text(copied, skipped)) if x))

    async def copy_includes(self, top: str, at: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        """What .worktreeinclude lists, into the clone: up to WORKTREE_COPY_MAX each."""
        copied: list[dict[str, str]] = []
        skipped: list[dict[str, str]] = []
        for rel in await worktree_includes(top):
            name = rel.rstrip("/")
            if (await git(top, "--literal-pathspecs", "ls-tree", at, "--", name, timeout=20))[1].strip():
                skipped.append({"path": rel, "why": "already there"})
            elif await asyncio.to_thread(tree_bytes, os.path.join(top, name), WORKTREE_COPY_MAX) > WORKTREE_COPY_MAX:
                skipped.append({"path": rel, "why": f"over {WORKTREE_COPY_MAX >> 20} MB"})
            else:
                copied.append({"path": rel, "how": "copied"})
        if copied:
            import tarfile

            def pack(f: IO[bytes]) -> None:
                with tarfile.open(fileobj=f, mode="w") as tar:
                    for c in copied:
                        tar.add(os.path.join(top, c["path"].rstrip("/")), arcname=c["path"].rstrip("/"))
                f.seek(0)

            with tempfile.TemporaryFile(dir=STATE) as f:  # it has no name: nobody else reads it
                await asyncio.to_thread(pack, f)
                code, _, err = await docker("exec", "-i", *self.as_user(), self.id, "tar", "-xf", "-", "-C", top, data=f, timeout=600)
            if code != 0:
                raise RuntimeError(docker_said(err) or "tar failed there")
        return copied, skipped

    @contextlib.asynccontextmanager
    async def fetched(self) -> AsyncIterator[tuple[str, dict[str, tuple[str, int]], int, list[str]]]:
        """Its clone's branches, fetched into refs/mute/<name>/ here, out of everybody's way, until
        the `with` ends: the repo here; by branch (`""`: the clone's HEAD on none), for those with
        commits that are on no branch here, their ref and how many; how many files are changed there
        and not committed; and, in words, what else only it has, which `bring` doesn't take."""
        repo = self.repo()
        if not self.spec.get("top"):
            raise web.HTTPConflict(text=f"{self.name} has no clone of a repo of this computer")
        if not repo:
            raise web.HTTPConflict(text=f"{tilde(str(self.spec.get('top')))} is gone from this computer: there is no repo to bring its commits to")
        if self.state != "online":
            raise web.HTTPConflict(text=f"{self.name} is {self.state}: mute can't look into it")
        space = f"refs/mute/{self.name}"

        async def refs_in(where: str, form: str = "%(refname)") -> list[str]:
            code, out, err = await git(repo, "for-each-ref", f"--format={form}", where, timeout=20)
            if code != 0:
                raise RuntimeError(git_said(err) or f"git for-each-ref failed ({code})")  # never "nothing": see ahead
            return out.split()

        async with self.fetching:
            try:
                said = await self.far_run(CONTAINER_LOOSE.replace('"$1"', shlex.quote(str(self.spec["top"]))), timeout=120)
                changes = sum(int(n) for n in re.findall(r"^changes +(\d+)$", said, re.M))
                other = [f"files changed in {tree}, or not: git there won't say" for tree in re.findall(r"^unknown (.+)$", said, re.M)]
                if n := len(re.findall(r"^stash ", said, re.M)):
                    other.append(f"{n} stash{'es' if n > 1 else ''}")
                heads = re.findall(r"^head (\d+) ([0-9a-f]{40,64}) (.+)$", said, re.M)
                known = set(await refs_in("refs/tags", "%(objectname)"))
                tags = [(sha, tag) for sha, tag in re.findall(r"^tag ([0-9a-f]{40,64}) (.+)$", said, re.M) if sha not in known]
                loose = {f"{space}/trees/{i}": sha for i, sha, _ in heads if i != "1"} | {f"{space}/tags/{i}": sha for i, (sha, _) in enumerate(tags)}
                at = [f"{space}/head"] if any(i == "1" for i, *_ in heads) else []
                specs = [f"+refs/heads/*:{space}/heads/*", *(f"+HEAD:{ref}" for ref in at),
                         *(f"+{sha}:{ref}" for ref, sha in loose.items())]
                code, _, err = await git(repo, "-c", "protocol.ext.allow=always", "-c", "fetch.fsckObjects=true", "fetch", "--no-tags", "--no-recurse-submodules",
                                         "--no-write-fetch-head", "--prune", self.git_url(), *specs, timeout=900)
                if code != 0:
                    raise RuntimeError(git_said(err) or f"git fetch failed ({code})")
                refs, on_branch = {}, [f"--glob={space}/heads"]
                for ref in await refs_in(f"{space}/heads") + at:
                    main = ref == f"{space}/head"
                    if n := await self.ahead(repo, [ref], on_branch if main else []):
                        refs["" if main else ref.removeprefix(f"{space}/heads/")] = (ref, n)
                on_branch += at
                for i, _, tree in heads:
                    if i != "1" and (n := await self.ahead(repo, [f"{space}/trees/{i}"], on_branch)):
                        other.append(f"{n} commit{'s' if n > 1 else ''} on no branch in {tree}")
                trees = [ref for ref in loose if ref.startswith(f"{space}/trees/")]
                if tags and (n := await self.ahead(repo, [ref for ref in loose if ref not in trees], [*on_branch, *trees])):
                    other.append(f"{n} commit{'s' if n > 1 else ''} only under a tag ({short(', '.join(tag for _, tag in tags), 100)})")
                yield repo, refs, changes, other
            except (RuntimeError, OSError) as e:
                raise web.HTTPBadGateway(text=f"{self.name}: {short(e, 300)}") from None
            finally:
                _, out, _ = await git(repo, "for-each-ref", "--format=delete %(refname)", space, timeout=20)
                await git(repo, "update-ref", "--stdin", data=out.encode(), timeout=60)

    async def ahead(self, repo: str, refs: list[str], known: list[str]) -> int:
        """How many commits they have that no branch or tag here has, nor was brought before."""
        brought = [b["sha"] for b in (self.spec.get("brought") or {}).values()]
        code, out, err = await git(repo, "rev-list", "--count", "--ignore-missing", *refs, "--not", "--branches", "--remotes", "--tags", *known, *brought, timeout=60)
        if code != 0:
            raise RuntimeError(err.strip() or f"git rev-list failed ({code})")  # never "nothing": a delete goes by it
        return int(out)

    async def left(self) -> dict[str, Any]:
        """What only it has: commits, on which branches, and changes in no commit."""
        async with self.fetched() as (repo, refs, changes, other):
            return {"commits": await self.ahead(repo, [ref for ref, _ in refs.values()], []) if refs else 0,
                    "branches": sorted(b or "no branch" for b in refs), "changes": changes, "other": other}

    async def bring(self) -> dict[str, Any]:
        """Its commits, onto branches of the repo here. Nothing is checked out: that is the person's
        to do, once they have looked. A branch that git won't take is told, and the others come."""
        brought, failed = [], []
        async with self.fetched() as (repo, refs, changes, other):
            for branch, (ref, n) in sorted(refs.items()):
                try:
                    brought.append({"from": branch, "to": await self.land(repo, branch, ref), "commits": n})
                except (RuntimeError, OSError) as e:
                    failed.append({"from": branch, "why": short(e, 200)})
                finally:
                    save_hosts()
        if brought and (p := PROJECTS.get(str(self.spec.get("project")))):
            project_log(p, "you", f"Brought from {self.name}: " + ", ".join(f"{b['to']} ({b['commits']} commit{'s' if b['commits'] != 1 else ''})" for b in brought))
        log.info("container %s: brought %s", self.name, ", ".join(f"{b['to']} ({b['commits']})" for b in brought) or "nothing new")
        if failed:
            log.warning("container %s: not brought: %s", self.name, "; ".join(f"{f['from'] or 'its HEAD'}: {f['why']}" for f in failed))
        return {"brought": brought, "failed": failed, "changes": changes, "other": other}

    async def land(self, repo: str, branch: str, ref: str) -> str:
        """The branch here that gets `ref`: the one of the same name when it is new here, or this
        container's own and git can move it on; else <branch>-<name>, with - for its / where a branch
        here is in the way of a name with one. git itself refuses to move one that is checked out,
        or to leave commits behind; the latter is done all the same to a branch mute made, still
        where mute left it (rebased there)."""
        done = self.spec.setdefault("brought", {})
        before = done.get(branch) or {}
        base = branch if branch and (await git(repo, "check-ref-format", "--branch", branch, timeout=10))[0] == 0 else self.name
        own = before.get("to") or (base if base == self.spec["branch"] else "")
        beside = f"{base}-{self.name}"
        flat = beside.replace("/", "-")  # fix/a can't be beside a branch called fix
        why = ""
        for to in dict.fromkeys([*([own] if own else []), base, beside, flat, *(f"{x}-{i}" for i in range(2, 30) for x in (beside, flat))]):
            here = (await git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{to}", timeout=10))[1].strip()
            if here and to != own:
                continue
            force = "+" if here and before.get("new") and here == before.get("sha") else ""
            code, _, why = await git(repo, "fetch", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", ".", f"{force}{ref}:refs/heads/{to}", timeout=60)
            if code == 0:
                sha = (await git(repo, "rev-parse", ref, timeout=10))[1].strip()
                done[branch] = {"to": to, "sha": sha, "new": not here or bool(before.get("new") and to == before["to"])}
                return to
        raise RuntimeError(git_said(why) or f"no branch here could take {branch}")

    # -- the tunnel: a socket file here, each connection to it a `docker exec` of bin/mute-relay

    async def open_tunnel(self, far: str, relay: str) -> None:
        program = docker_program()

        async def join(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            task = asyncio.current_task()
            if task:
                self.links.add(task)
            proc = None
            try:
                proc = await asyncio.create_subprocess_exec(program, "exec", "-i", *self.as_user(), self.id, relay, far, stdin=asyncio.subprocess.PIPE,
                                                            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
                ends = [asyncio.create_task(copy_stream(reader, proc.stdin)), asyncio.create_task(copy_stream(proc.stdout, writer))]  # type: ignore[arg-type]
                try:
                    await asyncio.wait(ends, return_when=asyncio.FIRST_COMPLETED)
                    await asyncio.wait(ends, timeout=5)  # the other way: what is still on its way
                finally:
                    for t in ends:
                        t.cancel()
            except OSError as e:
                log.warning("container %s: %s", self.name, e)
            finally:
                writer.close()
                if proc and proc.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
                if task:
                    self.links.discard(task)

        self.server = await asyncio.start_unix_server(join, path=str(self.sock))
        self.sock.chmod(0o600)

    async def close_link(self) -> None:
        await super().close_link()
        if self.server:
            self.server.close()
            self.server = None
        for t in list(self.links):
            t.cancel()
        if self.links:
            await asyncio.wait(list(self.links), timeout=5)

    async def stop(self) -> None:
        if self.storing:
            self.storing.cancel()
        await super().stop()

    # -- mute there

    def config(self) -> bytes:
        folder = str(self.spec.get("folder") or "")
        return remote_config() + (f"[projects]\ndefault_folder = {json.dumps(folder, ensure_ascii=False)}\n".encode() if folder else b"")

    def claude_dir(self) -> str:
        return f"{CONTAINER_TOOLS}/claude/{self.plat}" if self.made else super().claude_dir()

    def exports(self) -> str:
        """opencode at the end of PATH, so one installed there comes first; it is updated from here."""
        return f'export PATH="$PATH:{CONTAINER_TOOLS}/opencode/{self.plat}/bin" OPENCODE_DISABLE_AUTOUPDATE=1' if self.made else ""

    def claude_args(self) -> str:
        own = container_settings()["claude_args"]
        args = super().claude_args() if own is None else str(own).strip()
        if self.spec.get("bypass") and "--permission-mode" not in args:
            args = f"{args} --permission-mode bypassPermissions".strip()
        return args

    def more_args(self) -> list[str]:
        return ['--image-path "$PATH"']

    async def push_claude(self) -> None:
        """One made here has the Claudes of this computer's store, read-only: a new version goes
        there first, then mute in it is told."""
        if self.made:
            await store_opencode(self.plat)
        want = await claude_wanted()
        if self.made and CLAUDE_VERSION_RE.fullmatch(want) and stored("claude", self.plat) != want:
            if not (self.storing and not self.storing.done()) and not (self.store_failed[0] == want and now() < self.store_failed[1]):
                self.storing = asyncio.create_task(self.store(want))
            return
        await super().push_claude()

    async def store(self, version: str) -> None:
        def say(text: str) -> None:
            self.store_note = {"state": "installing", "detail": text}
            Bus.changed(save=False)

        try:
            await store_claude(self.plat, version, say)
            self.store_note = {}
            await super().push_claude()
        except Exception as e:  # noqa: BLE001 - shown in the Explorer, tried again
            self.store_failed = (version, now() + 600)
            self.store_note = {"state": "error", "detail": f"Claude {version}: {short(e, 200)}"}
            log.warning("containers: Claude %s (%s): %s", version, self.plat, e)
        Bus.changed(save=False)

    def trusted(self) -> dict[str, list[str]]:
        folder = str(self.spec.get("folder") or "")  # the same code, at the same place
        return {"trust": [folder]} if self.made and folder and claude_trusts(folder) else {}

    async def ready(self) -> None:
        """Once it is up: whether it can reach this mute, its project, and Claude started in it.
        Side by side: looking up a name there can take a DNS server's time to say no."""
        async def tried(what: Awaitable[None]) -> None:
            try:
                await what
            except Exception as e:  # noqa: BLE001 - it works without
                log.warning("container %s: %s", self.name, (e.text if isinstance(e, web.HTTPException) else e) or type(e).__name__)
        await asyncio.gather(tried(self.look_back()), tried(self.settle()))

    async def look_back(self) -> None:
        hosts = dict.fromkeys(["127.0.0.1", *self.gateways, "host.docker.internal", *([BIND] if BIND not in ("0.0.0.0", "::", "127.0.0.1", "::1", "localhost") else [])])
        urls = dict.fromkeys(x for x in (*(f"http://{f'[{h}]' if ':' in h else h}:{PORT}" for h in hosts), str(CONFIG["ntfy"].get("public_url") or ""),
                                         *(f"{scheme}://{h}" for h in sorted(EXTRA_HOSTS) for scheme in ("https", "http"))) if x)
        relay = f'"$D/bin/{bundle()[0]}/bin/mute-relay"'  # its first line is mute's Python there
        out = await self.far_run(f'D={self.dir}; "$(head -n 1 {relay} | cut -c 3-)" - {shlex.join(urls)}', CONTAINER_REACH.encode(), timeout=20)
        self.reach = out.strip()
        if self.reach:
            log.warning("container %s can use this mute at %s: with --token-file it could not", self.name, self.reach)
        Bus.changed(save=False)

    async def settle(self) -> None:
        todo = self.spec.get("todo")
        if not todo:
            return
        if todo.get("logins") and (keys := opencode_logins()):
            await self.far_run('umask 077; d="${XDG_DATA_HOME:-$HOME/.local/share}/opencode"; mkdir -p "$d" && { [ -e "$d/auth.json" ] || cat > "$d/auth.json"; }',
                               json.dumps(keys).encode())
            log.info("container %s: given opencode's keys for %s", self.name, ", ".join(sorted(keys)))
        todo.pop("logins", None)
        if self.spec.get("folder") and not todo.get("made"):
            r = await self.request("POST", "/api/projects", body={"name": todo["name"], "repo": self.spec["folder"], "color": todo.get("color", "")})
            if r.status != 200:
                raise RuntimeError(f"its project was not made: {short(str(r.text), 200)}")
            todo["made"] = split_id(json.loads(r.body)["id"])[0]
            save_hosts()
        start = todo.get("start") or ""
        if start == "opencode" and not stored("opencode", self.plat) and "opencode" not in ((self.snap or {}).get("agents") or []):
            add_note(f"{self.name}: opencode was not started", "The opencode of this computer does not run in this container (another system or libc). Install it there: Shell as root.")
            start = ""
        if start == "claude" and await claude_wanted() == "none":
            start = ""
        if start:
            while start != "shell" and start not in ((self.snap or {}).get("agents") or []):  # still on its way, or tried again
                await asyncio.sleep(1)
            r = await self.request("POST", "/api/sessions", body={"name": todo.get("name", ""), "project": todo.get("made", ""), **({} if start == "shell" else {"agent": start})})
            if r.status != 200:
                raise RuntimeError(f"{start} was not started: {short(str(r.text), 200)}")
        self.spec.pop("todo", None)
        save_hosts()


async def copy_stream(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """One way of a connection, to its end."""
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError, RuntimeError):
            writer.close()


def made_containers() -> list[Container]:
    return [r for r in HOSTS.values() if isinstance(r, Container) and r.made]


async def note_addresses() -> None:
    """The containers' addresses, before mute listens: docker starts them by itself after a reboot,
    maybe at others than hosts.json has, which stay when docker doesn't answer in time."""
    boxes = made_containers()
    if not boxes or not docker_program():
        return
    try:
        code, out, err = await docker("container", "inspect", *(r.id for r in boxes), timeout=5)
        if code == 0 or "no such container" in err.lower():
            found = {str(x.get("Name")).lstrip("/"): x for x in json.loads(out or "[]")}
            for r in boxes:
                r.note_ips(found.get(r.id))
    except (RuntimeError, OSError, ValueError) as e:
        log.warning("containers: their addresses were not read: %s", e)


def new_host_name(name: str) -> str:
    """A computer's or a container's name, checked; the web error otherwise."""
    if not HOST_NAME.match(name):
        raise web.HTTPBadRequest(text="A computer's name takes a-z, 0-9 and -, up to 31 characters")
    if name in (HOST.lower(), my_name().lower()):
        raise web.HTTPBadRequest(text=f"{name} is this computer's own name: pick another")
    if name in HOSTS:
        raise web.HTTPConflict(text=f"There is already a computer called {name}")
    return name


def add_container(name: str, spec: dict[str, Any], request: web.Request) -> web.Response:
    r = HOSTS[new_host_name(name)] = Container(name, spec)  # again: another may have come while git was asked
    save_hosts()
    r.start()
    log.info("container %s %s (%s) from %s", name, "asked for" if r.made else "attached to", spec.get("dockerfile") or spec.get("image") or spec["id"], client(request))
    Bus.changed(save=False)
    return web.json_response(r.view())


async def container_source(pid: str) -> tuple[dict[str, Any], str, str]:
    """The project to make a container for, its folder, and the repo or worktree that is in; the web
    error when there can't be one."""
    p = PROJECTS.get(pid)
    if not p:
        raise web.HTTPNotFound(text="No such project here: a container is made for a project of this computer")
    folder = project_folder(p["id"])
    if not folder or not os.path.isdir(folder):
        raise web.HTTPConflict(text=f"{p['name']} has no folder: a container works on a clone of its repo (Project settings)")
    folder = os.path.realpath(folder)
    code, out, err = await git_read(folder, "rev-parse", "--show-toplevel", timeout=10)
    if code != 0:
        raise web.HTTPConflict(text=f"{tilde(folder)} is not in a git repo: a container works on a clone of one. git init and a first commit make it one"
                               if "not a git repository" in err else short(err.strip() or "git does not answer", 300))
    if (await git_read(folder, "rev-parse", "--verify", "--quiet", "HEAD^{commit}", timeout=10))[0] != 0:
        raise web.HTTPConflict(text=f"{tilde(folder)} has no commit yet: a container works on a clone of it")
    return p, folder, os.path.realpath(out.rstrip("\n"))


async def container_branch(top: str, wanted: str, name: str) -> tuple[str, str]:
    """The branch its clone is on, and the commit that starts at: the one asked for (here, else
    origin's, else a new one from origin's default branch, as New worktree does), or this folder's."""
    if not wanted:
        _, out, _ = await git_read(top, "symbolic-ref", "--quiet", "--short", "HEAD", timeout=10)
        refs, branch = ["HEAD"], out.strip() or name
    else:
        code, out, _ = await git_read(top, "check-ref-format", "--branch", wanted, timeout=10)
        if code != 0 or wanted.startswith("-"):
            raise web.HTTPBadRequest(text=f"git does not take {wanted!r} as a branch name")
        branch = out.strip()
        refs = [f"refs/heads/{branch}", f"refs/remotes/origin/{branch}", await default_base(top)]
    for ref in refs:
        code, out, _ = await git_read(top, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", timeout=10)
        if code == 0:
            return branch, out.strip()
    raise web.HTTPConflict(text=f"There is nothing to start {branch} from")


async def api_container_info(request: web.Request) -> web.Response:
    """For New container…: whether docker answers, the images here, and which logins it could have;
    of the `project` whose repo it gets a clone of, if any, the folder and branch, what isn't
    committed there and what goes along all the same, and the Dockerfiles in it."""
    pid = request.query.get("project", "")
    _, folder, top = await container_source(pid) if pid else ({}, "", "")
    try:
        code, out, err = await docker("image", "ls", "--format", "{{.Repository}}:{{.Tag}}", timeout=15)
    except RuntimeError as e:
        code, out, err = 1, "", str(e)
    if code != 0:
        raise web.HTTPBadGateway(text=docker_said(err) or "docker does not answer")
    default = str(container_settings()["image"])
    images = [x for x in dict.fromkeys(out.split()) if "<none>" not in x and not x.startswith("mute-")
              and not re.search(r":[0-9a-f]{12,}$", x)]  # what builds leave behind
    plain = {"image": default, "images": images[:200], "login": bool(await asyncio.to_thread(claude_token)),
             "opencode": {"here": is_program(os.path.realpath(find_program("opencode") or "/nonexistent")), "logins": sorted(opencode_logins())}}
    if not top:
        return web.json_response(plain)
    (_, branch, _), (code, changed, _), include = await asyncio.gather(
        git_read(top, "symbolic-ref", "--quiet", "--short", "HEAD", timeout=10), git_read(top, "status", "--porcelain", timeout=30), worktree_includes(top))
    return web.json_response({**plain, "folder": folder, "branch": branch.strip(), "changes": len(changed.splitlines()) if code == 0 else None, "include": include,
                              "dockerfiles": [f for f in DOCKERFILES if os.path.isfile(os.path.join(folder, f))]})


def parse_ports(value: Any) -> list[str]:
    """"3000, 8080:80" -> ["3000:3000", "8080:80"]: this computer's port, then the container's."""
    ports = []
    for word in re.split(r"[\s,]+", str(value or "").strip()):
        if not word:
            continue
        m = re.fullmatch(r"(\d{1,5})(?::(\d{1,5}))?", word)
        pair = (int(m[1]), int(m[2] or m[1])) if m else (0, 0)
        if not all(0 < n < 65536 for n in pair):
            raise web.HTTPBadRequest(text=f"{word} is not a port: write 3000, or 8080:80 for port 80 there on 8080 here")
        ports.append(f"{pair[0]}:{pair[1]}")
    return list(dict.fromkeys(ports))


async def api_containers(request: web.Request) -> web.Response:
    """The running containers mute could attach to: not its own, nor one it is in already."""
    try:
        code, out, err = await docker("ps", "--format", "{{.Names}}\t{{.Image}}\t{{.Label \"mute.name\"}}", timeout=15)
    except RuntimeError as e:
        code, out, err = 1, "", str(e)
    if code != 0:
        raise web.HTTPBadGateway(text=docker_said(err) or "docker does not answer")
    taken = {r.id for r in HOSTS.values() if isinstance(r, Container)}
    rows = [(x.split("\t") + ["", ""])[:3] for x in out.splitlines() if x]
    return web.json_response([{"id": n.split(",")[0], "image": i} for n, i, ours in rows if not ours and n.split(",")[0] not in taken])


async def api_container_add(request: web.Request) -> web.Response:
    """Make a container ({name, image, ports, start: shell|claude|opencode, bypass, logins}), with a
    clone of a project's repo in it if that is asked for ({project, branch, dockerfile}); or attach
    to one that runs ({attach, name}). It comes up by itself: `hosts` in the state says how far it is."""
    body = await body_json(request)
    if not docker_program():
        raise web.HTTPConflict(text="docker is not installed on this computer")
    if attach := str(body.get("attach") or "").strip():
        if not CONTAINER_ID.match(attach):
            raise web.HTTPBadRequest(text="Which container?")
        name = new_host_name(str(body.get("name") or "").strip().lower() or host_name_for(attach.replace("_", "-")))
        code, out, err = await docker("container", "inspect", "-f", "{{.State.Running}} {{.Name}}", attach, timeout=30)
        if code != 0 or not out.startswith("true "):
            raise web.HTTPConflict(text=docker_said(err) if code != 0 else f"{attach} is not running")
        real = out.split()[1].lstrip("/")
        if any(isinstance(r, Container) and r.id == real for r in HOSTS.values()):
            raise web.HTTPConflict(text=f"mute is in {real} already")
        return add_container(name, {"id": real}, request)
    pid = str(body.get("project") or "")
    p, folder, top = await container_source(pid) if pid else ({}, "", "")
    name = new_host_name(str(body.get("name") or "").strip().lower() or free_host_name(p.get("name") or "box"))
    start = body.get("start") or ""
    if start not in ("", "shell", "claude", "opencode"):
        raise web.HTTPBadRequest(text="start: shell, claude or opencode")
    dockerfile, image = str(body.get("dockerfile") or "").strip(), str(body.get("image") or "").strip()
    if dockerfile:
        file = os.path.realpath(os.path.join(folder, dockerfile))
        if not folder or not file.startswith(folder + os.sep) or not os.path.isfile(file):
            raise web.HTTPBadRequest(text=f"There is no {dockerfile} in {tilde(folder) or 'a project'}")
        dockerfile, image = os.path.relpath(file, folder), ""
    elif not IMAGE.match(image := image or str(container_settings()["image"])):
        raise web.HTTPBadRequest(text=f"{image} is not an image's name")
    spec: dict[str, Any] = {"id": f"mute-{name}", "uid": os.urandom(16).hex(), "made": True, "make": True, "image": image, "dockerfile": dockerfile,
                            "ports": parse_ports(body.get("ports")), "bypass": body.get("bypass") is True,
                            "todo": {"start": start, "logins": body.get("logins") is True}}
    if p:
        branch, at = await container_branch(top, str(body.get("branch") or "").strip(), name)
        spec.update(project=p["id"], folder=folder, top=top, main=await main_worktree(top) or top, branch=branch, at=at)
        spec["todo"].update(name=p["name"], color=p.get("color", ""))
    made = add_container(name, spec, request)
    if p:
        project_log(p, "you", f"New container {name}, from {dockerfile or image}, on {spec['branch']}")
    return made


def free_host_name(text: str) -> str:
    base = re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-")[:27].strip("-") or "box"
    taken = {*HOSTS, HOST.lower(), my_name().lower()}
    return next(n for n in (base, *(f"{base}-{i}" for i in range(2, 1000))) if n not in taken)


async def api_container_power(request: web.Request) -> web.Response:
    r = get_host(request)
    on = (await body_json(request)).get("on")
    if not isinstance(r, Container) or not r.made:
        raise web.HTTPConflict(text=f"mute did not make {r.name}: it does not start or stop it")
    if not isinstance(on, bool):
        raise web.HTTPBadRequest(text="on: true or false")
    log.info("container %s: %s, asked from %s", r.name, "start" if on else "stop", client(request))
    try:
        await r.power(on)
    except RuntimeError as e:
        raise web.HTTPBadGateway(text=str(e)) from None
    return web.json_response(r.view())


async def api_container_commits(request: web.Request) -> web.Response:
    """What a container's clone has that isn't here (GET); those commits, brought here (POST)."""
    r = get_host(request)
    if not isinstance(r, Container):
        raise web.HTTPConflict(text=f"{r.name} is not a container")
    return web.json_response(await (r.bring() if request.method == "POST" else r.left()))


# The Explorer's folds (asked for on 2026-12-19: kept in the browser, they went with its site
# data): SETTINGS["folded"], the projects folded away (another computer's as id@name), and
# SETTINGS["folded_hosts"], the computers' headings ('' is this one's), the same for every browser.
FOLDS = (("projects", "folded"), ("hosts", "folded_hosts"))


def live_folds(field: str, ids: Any) -> list[str]:
    """Without projects gone, here or with their computer, and computers no longer added."""
    if field == "folded":
        return sorted(i for i in ids if (split_id(i)[1] in HOSTS if split_id(i)[1] else i in PROJECTS))
    return sorted(n for n in ids if not n or n in HOSTS)


def folds_view() -> dict[str, list[str]]:
    return {key: live_folds(field, SETTINGS.get(field) or []) for key, field in FOLDS}


async def api_folds(request: web.Request) -> web.Response:
    """PATCH {"projects": {id: true|false}, "hosts": {name: true|false}}: true folds, false
    unfolds; what isn't named stays as it is, so two browsers don't undo each other's."""
    body = await body_json(request)
    asked = {}
    for key, field in FOLDS:
        got = body.get(key) or {}
        if not isinstance(got, dict) or len(got) > 2000 or not all(
                isinstance(k, str) and len(k) <= 200 and isinstance(v, bool) for k, v in got.items()):
            raise web.HTTPBadRequest(text=f"{key} must map ids to true (fold) or false (unfold)")
        asked[field] = got
    for field, got in asked.items():
        have = set(SETTINGS.get(field) or [])
        have |= {k for k, v in got.items() if v}
        have -= {k for k, v in got.items() if not v}
        if have := live_folds(field, have):
            SETTINGS[field] = have
        else:
            SETTINGS.pop(field, None)
    write_json(STATE / "settings.json", SETTINGS)
    log.debug("folds: %s from %s", json.dumps(asked), client(request))
    Bus.changed(save=False)
    return web.json_response(folds_view())


# What the page remembers, the same for every browser (asked for on 2026-12-19: the page keeps
# nothing in the browser's storage, which clearing its data loses): SETTINGS["page"], each key's
# JSON value, the snapshot's `prefs`, set by PATCH /api/prefs. The page's own (side, sideHidden,
# sideWidth, fontSize) and its plugins' (slack.seen, slack.pingsOnly, vms.rowHeight, vms.sort,
# vms.columns).
PREF_KEY = re.compile(r"[A-Za-z][\w.-]{0,63}")
PREFS_MAX = 256 * 1024  # bytes of JSON, all keys together


def prefs_view() -> dict[str, Any]:
    return dict(SETTINGS.get("page") or {})


async def api_prefs(request: web.Request) -> web.Response:
    """PATCH {key: value}: sets each key named (null forgets it); the others stay as they are."""
    body = await body_json(request)
    page = prefs_view()
    for key, value in body.items():
        if not PREF_KEY.fullmatch(key):
            raise web.HTTPBadRequest(text=f"{short(key, 80)!r}: a name of letters, digits, _ . and - (64 at most)")
        if value is None:
            page.pop(key, None)
        else:
            page[key] = value
    if len(json.dumps(page)) > PREFS_MAX:
        raise web.HTTPBadRequest(text=f"Too much to keep: {PREFS_MAX // 1024} KB at most, all together")
    if page:
        SETTINGS["page"] = page
    else:
        SETTINGS.pop("page", None)
    write_json(STATE / "settings.json", SETTINGS)
    log.debug("prefs: %s set from %s", ", ".join(body), client(request))
    Bus.changed(save=False)
    return web.json_response(page)


async def api_here(request: web.Request) -> web.Response:
    """PATCH {name}: what the page calls this computer (the top bar, the tab's title, "Projects @
    name"); empty gives back its hostname. Only shown: the hostname stays what mute checks the
    Host header against, and the other computers keep the names they were added with."""
    body = await body_json(request)
    name = body.get("name")
    if not isinstance(name, str):
        raise web.HTTPBadRequest(text="name must be text")
    name = " ".join(name.split())
    if len(name) > 40 or any(not c.isprintable() for c in name):
        raise web.HTTPBadRequest(text="A name of 40 characters at most, letters and signs only")
    if name.lower() in HOSTS:
        raise web.HTTPConflict(text=f"There is already a computer called {name.lower()}")
    was = my_name()
    if name and name != HOST:
        SETTINGS["name"] = name
    else:
        SETTINGS.pop("name", None)
    write_json(STATE / "settings.json", SETTINGS)
    log.info("this computer is called %s now (was %s), from %s", my_name(), was, client(request))
    Bus.changed(save=False)
    return web.json_response({"host": HOST, "name": my_name()})


async def api_ssh_hosts(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(ssh_aliases))


async def api_host_add(request: web.Request) -> web.Response:
    body = await body_json(request)
    ssh = str(body.get("ssh") or "").strip()
    if not SSH_TARGET.match(ssh):
        raise web.HTTPBadRequest(text="Give an SSH host: a name from ~/.ssh/config, or user@host")
    name = new_host_name(str(body.get("name") or "").strip().lower() or host_name_for(ssh))
    r = HOSTS[name] = Remote(name, ssh)
    save_hosts()
    r.start()
    log.info("computer %s added (ssh %s) from %s", name, ssh, client(request))
    Bus.changed(save=False)
    return web.json_response(r.view())


def get_host(request: web.Request) -> Remote:
    r = HOSTS.get(request.match_info["name"])
    if not r:
        raise web.HTTPNotFound(text="No such computer")
    return r


async def api_host_remove(request: web.Request) -> web.Response:
    r = get_host(request)
    if r.fixed:
        raise web.HTTPConflict(text=f"{r.name} is set in the config ([remote.computers]): remove it there")
    forget = request.query.get("forget") == "1"
    if forget and isinstance(r, Container) and r.made:
        raise web.HTTPConflict(text=f"mute made {r.name}: delete it instead")  # guard goes by HOSTS
    log.info("computer %s: removing it%s, from %s", r.name, " (forgetting it only)" if forget else "", client(request))
    problem = (await r.stop()) if forget else await r.remove()
    HOSTS.pop(r.name, None)
    save_hosts()
    for n in NOTES:
        if n.get("host") == r.name:
            n["read"] = True
    Bus.changed()
    return web.json_response({"name": r.name, "problem": problem or ""})


def get_ssh_host(request: web.Request) -> Remote:
    r = get_host(request)
    if isinstance(r, Container):
        raise web.HTTPConflict(text=f"{r.name} is a container: there is nothing to log in to")
    return r


async def api_host_key(request: web.Request) -> web.Response:
    return web.json_response(await get_ssh_host(request).host_key())


async def api_host_login(request: web.Request) -> web.Response:
    r = get_ssh_host(request)
    body = await body_json(request)
    password, fingerprint = body.get("password") or "", str(body.get("fingerprint") or "")
    if not isinstance(password, str) or len(password) > 4096:
        raise web.HTTPBadRequest(text="A password is text")
    if fingerprint and not FINGERPRINT.match(fingerprint):
        raise web.HTTPBadRequest(text="A host key's fingerprint reads SHA256:…")
    try:
        await r.login(password, fingerprint)
    except web.HTTPException as e:
        log.warning("computer %s: login refused (%s), asked from %s", r.name, e.text, client(request))
        raise
    log.info("computer %s: logged in%s, from %s", r.name, " with a password" if password else "", client(request))
    Bus.changed(save=False)
    return web.json_response(r.view())


async def api_host_logout(request: web.Request) -> web.Response:
    r = get_ssh_host(request)
    await r.logout()
    log.info("computer %s: logged out, from %s", r.name, client(request))
    Bus.changed(save=False)
    return web.json_response(r.view())


async def api_host_reconnect(request: web.Request) -> web.Response:
    r = get_host(request)
    log.info("computer %s: reconnecting, asked from %s", r.name, client(request))
    if r.state == "online":
        await r.close_link()  # the task notices, and connects again at once
    r.wake.set()
    return web.json_response(r.view())


# -- passing the page's requests on

def same_host(body: dict[str, Any], host: str) -> dict[str, Any]:
    """A request body for `host`: its project/parent ids without @host. One on another
    computer (or this one) is refused: nothing moves between computers."""
    out = {k: v for k, v in body.items() if k != "host"}
    for key in ("project", "parent"):
        if key in out and out[key]:
            pid, at = split_id(out[key])
            if at != host:
                raise web.HTTPBadRequest(text="Sessions and projects stay on their own computer: they can't move to another one")
            out[key] = pid
    return out


@web.middleware
async def to_remote(request: web.Request, handler):
    """What the page asks about another computer's sessions and projects goes there."""
    if REMOTE:
        return await handler(request)
    parts = request.path.strip("/").split("/")
    host, rest = "", ""
    if len(parts) >= 3 and parts[0] == "api" and parts[1] in ("sessions", "projects"):
        lid, host = split_id(parts[2])
        rest = "/".join(["", "api", parts[1], lid, *parts[3:]])
    elif len(parts) == 3 and parts[:2] == ["ws", "term"]:
        sid, host = split_id(parts[2])
        if host:
            return await ws_term_remote(request, host, sid)
    elif request.method == "POST" and request.path in ("/api/sessions", "/api/projects", "/api/held") and request.content_type == "application/json":
        body = await request.json()
        if isinstance(body, dict):
            ref = body.get("parent") if request.path == "/api/projects" else body.get("project")
            host = str(body.get("host") or "") or split_id(ref)[1]
            if host:
                r = HOSTS.get(host)
                if not r:
                    raise web.HTTPNotFound(text=f"No computer called {host}")
                return await r.request("POST", request.path, body=same_host(body, host))
    elif request.method == "GET" and request.path in ("/api/folders", "/api/claude/conversations") and request.query.get("host"):
        r = HOSTS.get(request.query["host"])
        if not r:
            raise web.HTTPNotFound(text="No such computer")
        return await r.request("GET", request.path, query={k: v for k, v in request.query.items() if k != "host"})
    if not host:
        if request.method == "PATCH" and request.content_type == "application/json" and len(parts) == 3:
            body = await request.json()  # a local one, moving to a project on another computer?
            if isinstance(body, dict) and any(split_id(body.get(k))[1] for k in ("project", "parent")):
                raise web.HTTPBadRequest(text="Sessions and projects stay on their own computer: they can't move to another one")
        return await handler(request)
    r = HOSTS.get(host)
    if not r:
        raise web.HTTPNotFound(text=f"No computer called {host}")
    body = data = None
    if request.method == "POST" and rest.endswith("/files"):  # a file for a session there
        data = await file_body(request)
    elif request.can_read_body and request.content_type == "application/json":
        body = same_host(await body_json(request), host)
    draft = body.pop("draft", "") if body and rest.endswith("/stop") else ""  # the page's prefs are here
    response = await r.request(request.method, rest, query=dict(request.query), body=body, data=data)
    if draft and response.status == 200:
        keep_draft(draft, f"{lid}@{host}", json.loads(response.body))
    if rest.endswith("/file/raw") and response.status == 200:  # its headers don't come along
        for k, v in raw_headers(request.query.get("path", ""), request.query.get("download") == "1").items():
            response.headers[k] = v
    return response


async def ws_term_remote(request: web.Request, host: str, sid: str) -> web.WebSocketResponse:
    r = HOSTS.get(host)
    if not r or r.state != "online" or not r.http:
        raise web.HTTPServiceUnavailable(text=f"{host} is not connected")
    try:
        up = await r.http.ws_connect(f"http://localhost/ws/term/{sid}", params={"sizes": request.query.get("sizes", "")}, heartbeat=30, max_msg_size=64 << 20)
    except aiohttp.WSServerHandshakeError as e:
        raise web.HTTPGone() if e.status == 410 else web.HTTPNotFound(text="No such session") if e.status == 404 \
            else web.HTTPBadGateway(text=f"{host}: {e.status}") from None
    except (aiohttp.ClientError, OSError) as e:
        raise web.HTTPBadGateway(text=f"{host}: {short(e, 200)}") from None
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    t0, who = time.monotonic(), client(request)
    log.info("session %s@%s: terminal opened from %s, %s", sid, host, who, browser(request))

    async def down() -> None:
        async for msg in up:
            if msg.type == WSMsgType.BINARY:
                await ws.send_bytes(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await ws.send_str(msg.data)
            else:
                break
        await ws.close(code=up.close_code or 4000, message=b"session ended" if up.close_code == 4000 else b"")

    pump = asyncio.create_task(down())
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                await up.send_bytes(msg.data)
            elif msg.type == WSMsgType.TEXT:
                await up.send_str(msg.data)
    finally:
        pump.cancel()
        await up.close()
        log.info("session %s@%s: terminal from %s closed after %s", sid, host, who, span(time.monotonic() - t0))
    return ws


# ---------------------------------------------------------------- HTTP API

async def body_json(request: web.Request) -> dict[str, Any]:
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType(text="Send JSON")
    try:
        body = await request.json()
    except ValueError:
        raise web.HTTPBadRequest(text="Bad JSON")
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text="Send a JSON object")
    return body


def get_session(request: web.Request) -> Session:
    s = Session.all.get(request.match_info["id"])
    if not s:
        raise web.HTTPNotFound(text="No such session")
    return s


def get_project(request: web.Request) -> dict[str, Any]:
    p = PROJECTS.get(request.match_info["id"])
    if not p:
        raise web.HTTPNotFound(text="No such project")
    return p


def hooks_on() -> bool:
    """[claude] hooks in the config: whether Claude started in a session loads mute's hooks."""
    return CONFIG.get("claude", {}).get("hooks", True) is not False


def read_jsonc(text: str) -> Any:
    """JSON with comments and trailing commas, as opencode's settings may have."""
    keep = r'("(?:\\.|[^"\\])*")'
    text = re.sub(keep + r"|//[^\n]*|/\*.*?\*/", lambda m: m[1] or "", text, flags=re.S)
    return json.loads(re.sub(keep + r"|,(?=\s*[}\]])", lambda m: m[1] or "", text))


def opencode_env(env: dict[str, str]) -> dict[str, str]:
    """What has opencode, in a session, load mute's plugin (bin/opencode-mute): settings given in
    the environment, over the user's own cli.json. A list there replaces theirs, so it starts with
    the plugins they have, their relative paths spelled out. opencode 1.x knows nothing of it, and
    is read from the terminal."""
    if CONFIG.get("opencode", {}).get("plugin", True) is False:
        return {}
    name, home = "OPENCODE_CLI_CONFIG_CONTENT", Path(env.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opencode"
    given: dict[str, Any] = {}
    theirs: list[Any] = []
    try:
        if env.get(name):
            given = read_jsonc(env[name])
        theirs = given.get("plugins") or read_jsonc((home / "cli.json").read_text(encoding="utf-8")).get("plugins") or []
    except (OSError, ValueError, AttributeError):
        pass

    def whole(p: Any) -> Any:
        if isinstance(p, dict):
            return {**p, "package": whole(p.get("package"))}
        return os.path.normpath(home / p) if isinstance(p, str) and p.startswith(("./", "../")) else p

    mine = str(BIN / "opencode-mute")
    return {name: json.dumps({**(given if isinstance(given, dict) else {}), "plugins": [whole(p) for p in theirs if os.path.basename(str(p)) != "opencode-mute"] + [mine]})}


# An opencode conversation's id.
OPENCODE_ID = re.compile(r"ses_[A-Za-z0-9]{8,64}")


def with_hooks(command: str) -> str:
    """`claude …` as mute types it: with the hook settings, so the session reports what it is
    doing (unless [claude] hooks = false), and with this computer's claude_args."""
    try:
        words = shlex.split(command)
    except ValueError:
        return command
    if words and words[0] == "claude" and "--settings" not in words:
        settings = f" --settings {shlex.quote(str(HOOKS_FILE))}" if hooks_on() else ""
        extra = f" {CLAUDE_ARGS}" if CLAUDE_ARGS else ""
        return f"claude{settings}{extra}" + command[len("claude"):]
    return command


def agent_command(agent: str, prompt: str) -> str:
    q = shlex.quote(prompt) if prompt else ""
    match agent:
        case "claude":
            return with_hooks(f"claude {q}".strip())
        case "codex":
            return f"codex {q}".strip()
        case "opencode":
            return f"opencode --prompt {q}" if q else "opencode"
    return ""


async def api_state(request: web.Request) -> web.Response:
    return web.json_response(snapshot())


def tilde(path: str) -> str:
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


def default_folder() -> str:
    """[projects] default_folder: where a session with no folder of its own starts, and what a
    new project's Folder field starts with. Empty when it is not set or is not a folder (the
    home folder then, as before)."""
    entry = str(CONFIG["projects"].get("default_folder") or "").strip()
    path = os.path.normpath(os.path.expanduser(entry)) if entry else ""
    return path if path and os.path.isdir(path) else ""


def complete_folder(text: str, limit: int = 50) -> list[str]:
    """What a Folder field offers as it is typed, the way the shell's Tab does: the folders
    whose path starts with the text, in the form it was typed (~/… or /…; anything else is
    taken as under the home folder), each ending in / to go on into it. Case does not count;
    names starting with a dot show once a dot is typed."""
    text = text.strip()
    if not text.startswith(("/", "~")):
        text = "~/" + text
    elif text == "~":
        text = "~/"
    head, _, tail = text.rpartition("/")

    def is_dir(e: os.DirEntry) -> bool:
        try:
            return e.is_dir()  # a link to a folder counts
        except OSError:
            return False

    try:
        with os.scandir(os.path.expanduser(head or "/")) as it:
            names = [e.name for e in it if e.name.lower().startswith(tail.lower())
                     and (tail.startswith(".") or not e.name.startswith(".")) and is_dir(e)]
    except OSError:
        return []
    names.sort(key=lambda n: (n.lower(), n))
    return [f"{head}/{n}/" for n in names[:limit]]


async def api_folders(request: web.Request) -> web.Response:
    """The folders that complete ?prefix=; without one, those in the home folder. (There is
    no list in the config any more: the user asked for the disk instead, 2026-12-16.)"""
    prefix = request.query.get("prefix", "").strip() or "~/"
    return web.json_response(await asyncio.to_thread(complete_folder, prefix))


# ---------------------------------------------------------------- Claude conversations
# Claude Code keeps each conversation in <claude home>/projects/<folder>/<id>.jsonl, and a
# file per running process in <claude home>/sessions/<pid>.json. Mute lists the recent
# conversations so one can be resumed in a mute session (`claude --resume <id>`).

CLAUDE_HOME = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
CONVO_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
CONVO_HEAD, CONVO_TAIL = 64 * 1024, 256 * 1024
CONVOS: dict[str, tuple[tuple[float, int], dict[str, Any] | None]] = {}  # transcript -> ((mtime, size), what it says)


def read_conversation(path: Path, size: int) -> dict[str, Any] | None:
    """What Claude's own /resume picker shows, from the two ends of a transcript: Claude keeps
    rewriting its title, last prompt and PR link at the end as the conversation goes. The
    folder is the one it started in, from the start: `claude --resume` must run there."""
    info: dict[str, Any] = {}
    with open(path, "rb") as fh:
        head = fh.read(CONVO_HEAD)
        fh.seek(max(0, size - CONVO_TAIL))
        tail = fh.read(CONVO_TAIL)
    for line in head.split(b"\n"):
        if b'"cwd"' not in line:
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("cwd"):
            info["cwd"] = str(d["cwd"])
            break
    lines = tail.split(b"\n")
    if size > CONVO_TAIL:
        lines = lines[1:]  # the first one is cut
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if not isinstance(d, dict):
            continue
        match d.get("type"):
            case "custom-title":
                info.setdefault("custom", d.get("customTitle"))
            case "ai-title":
                info.setdefault("ai", d.get("aiTitle"))
            case "last-prompt":
                info.setdefault("prompt", d.get("lastPrompt"))
            case "pr-link" if d.get("prUrl"):
                info.setdefault("pr", {"number": d.get("prNumber"), "url": d.get("prUrl"), "repo": d.get("prRepository")})
            case "user" if not d.get("isSidechain") and not d.get("isMeta"):
                content = (d.get("message") or {}).get("content")
                if isinstance(content, str) and content.strip() and not content.lstrip().startswith("<"):
                    info.setdefault("said", content)
        if d.get("gitBranch"):
            info.setdefault("branch", str(d["gitBranch"]))
        if d.get("cwd"):
            info.setdefault("cwd", str(d["cwd"]))
    title = str(info.get("custom") or info.get("ai") or "")
    prompt = str(info.get("prompt") or info.get("said") or "")
    if not info.get("cwd") or not (title or prompt):
        return None  # nothing was said in it
    return {"title": short(title, 120), "prompt": short(prompt, 300), "cwd": info["cwd"],
            "branch": info.get("branch", ""), "pr": info.get("pr")}


def running_claudes() -> dict[str, int]:
    """Conversation id -> pid, for each Claude running now. A file whose process is gone
    (Claude crashed, or the pid was reused) is left over: only live `claude` processes count."""
    found: dict[str, int] = {}
    for f in (CLAUDE_HOME / "sessions").glob("*.json"):
        try:
            d = json.loads(f.read_text())
            found[str(d["sessionId"])] = int(d["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
    if not found:
        return {}
    if PS:
        ps = subprocess.run([PS, "-o", "pid=,command=", "-p", ",".join(str(p) for p in set(found.values()))],
                            capture_output=True, text=True, timeout=10)
        alive = {int(line.split(None, 1)[0]) for line in ps.stdout.splitlines() if "claude" in line}
    else:
        alive = {pid for pid, (*_, args) in proc_table_linux().items() if pid in found.values() and "claude" in args}
    return {cid: pid for cid, pid in found.items() if pid in alive}


def conversation(path: Path, running: dict[str, int], in_mute: dict[str, tuple[str, str, bool]]) -> dict[str, Any] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    key = (st.st_mtime, st.st_size)
    hit = CONVOS.get(str(path))
    if hit and hit[0] == key:
        info = hit[1]
    else:
        try:
            info = read_conversation(path, st.st_size)
        except OSError:
            info = None
        CONVOS[str(path)] = (key, info)
    if not info:
        return None
    cid = path.stem
    sid, label, soon = in_mute.get(cid, ("", "", False))
    is_open = "mute" if sid and (soon or cid in running) else "elsewhere" if cid in running else ""
    return {**info, "id": cid, "folder": tilde(info["cwd"]), "time": st.st_mtime,
            "missing": not os.path.isdir(info["cwd"]), "open": is_open,
            "open_sid": sid if is_open == "mute" else "", "open_label": label if is_open == "mute" else ""}


def list_conversations(in_mute: dict[str, tuple[str, str, bool]], limit: int = 80, days: int = 30) -> list[dict[str, Any]]:
    """The most recent conversations, newest first."""
    since, files = now() - days * 86400, []
    for p in (CLAUDE_HOME / "projects").glob("*/*.jsonl"):
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if mtime >= since and CONVO_ID.fullmatch(p.stem):
            files.append((mtime, p))
    files.sort(reverse=True)
    running, out = running_claudes(), []
    for _, p in files:
        if (c := conversation(p, running, in_mute)):
            out.append(c)
            if len(out) >= limit:
                break
    return out


def find_conversation(cid: str, in_mute: dict[str, tuple[str, str, bool]]) -> dict[str, Any] | None:
    for p in (CLAUDE_HOME / "projects").glob(f"*/{cid}.jsonl"):
        return conversation(p, running_claudes(), in_mute)
    return None


def claude_ids() -> dict[str, tuple[str, str, bool]]:
    """Claude conversation id -> (session id, label, whether Claude is about to start there), for
    mute's sessions that ran Claude or will once their shell is ready."""
    ids = {s.claude_id: (s.id, s.label(), False) for s in Session.all.values() if s.claude_id}
    return ids | {s.resume: (s.id, s.label(), True) for s in Session.all.values() if s.resume and s.command}


async def api_conversations(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(list_conversations, claude_ids()))


async def api_session_create(request: web.Request) -> web.Response:
    body = await body_json(request)
    project = str(body.get("project") or "")
    if project and project not in PROJECTS:
        raise web.HTTPBadRequest(text="No such project")
    name = str(body.get("name") or "").strip()[:80]
    prompt = str(body.get("prompt") or "")
    command = str(body.get("command") or "").strip()
    resume = str(body.get("resume") or "").strip()
    if resume:
        # An earlier Claude conversation, carried on here: in the folder it started in, where
        # Claude looks for it, and never while another Claude still has it open.
        if not CONVO_ID.fullmatch(resume):
            raise web.HTTPBadRequest(text="resume takes a Claude conversation id")
        convo = await asyncio.to_thread(find_conversation, resume, claude_ids())
        if not convo:
            raise web.HTTPNotFound(text="No such Claude conversation")
        if convo["open"] == "mute":
            raise web.HTTPConflict(text=f"This conversation is already open in mute, in {convo['open_label']}")
        if convo["open"]:
            raise web.HTTPConflict(text="This conversation is still open in another terminal: quit Claude there first")
        cwd = convo["cwd"]
        name = name or convo["title"][:80]
        command = command or f"claude --resume {resume} {shlex.quote(prompt) if prompt else ''}".strip()
    else:
        cwd = typed_folder(body.get("cwd")) or (project_folder(project) if project else "") or default_folder() or str(Path.home())
    need_folder(cwd, body.get("mkdir") is True and not resume)
    s = await Session.spawn(name, project, cwd)
    command = with_hooks(command) if command else agent_command(str(body.get("agent") or ""), prompt)
    if resume or body.get("agent") or body.get("command"):
        log.info("session %s: runs %s%s%s", s.id, "a command" if body.get("command") else str(body.get("agent") or "claude"),
                 f", resuming Claude conversation {resume}" if resume else "", ", with a first prompt" if prompt else "")
    if command and s.term:
        s.prompted = bool(body.get("prompt"))
        s.command, s.command_since, s.resume = command, now(), resume
        s.add_log("you", f"Started: {short(command, 200)}")
    if project:
        project_log(PROJECTS[project], "you", f"Started session {s.label()}")
    Bus.changed()
    return web.json_response(s.view())


async def ubw_locked() -> bool:
    """Whether a shell would stop at ubw's password here. The user's profile runs `ubw auth` (their
    Bitwarden client, which is also their ssh agent), so mute asks the same command, without a
    terminal: it fails at once instead of asking. False without ubw, or with one never set up,
    which asks nothing: mute then starts as it always did."""
    program = find_program("ubw")
    if not program:
        return False
    with tempfile.TemporaryFile() as err:  # not a pipe: the agent it may start would keep it open
        try:
            proc = await asyncio.create_subprocess_exec(program, "auth", stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                                                        stderr=err, start_new_session=True)
        except OSError as e:
            log.warning("ubw: %s", e)
            return False
        try:
            code = await asyncio.wait_for(proc.wait(), 15)
        except asyncio.TimeoutError:
            proc.kill()
            return True
        err.seek(0)
        said = err.read()
    return code != 0 and b"missing email" not in said and b"missing server url" not in said


async def unlock_loop() -> None:
    """Hold the sessions to bring back for as long as ubw is locked, as it is after a restart of
    the computer (asked for on 2026-12-27): each shell would ask its password, and Claude would
    not start. Then the other computers its key opens are tried again."""
    global UBW_LOCKED
    try:
        while await ubw_locked():
            if not UBW_LOCKED:
                UBW_LOCKED = True
                log.info("ubw is locked: %d sessions wait for it", len(HELD))
                Bus.changed()
            await asyncio.sleep(2)
    except Exception:  # noqa: BLE001 - never hold them for something nobody can unlock
        log.warning("ubw: could not tell whether it is locked", exc_info=True)
    if UBW_LOCKED:
        UBW_LOCKED = False
        log.info("ubw is unlocked")
        for r in HOSTS.values():
            if r.state != "online":
                r.wake.set()
        Bus.changed()
    BRING.set()


def held_view() -> dict[str, Any] | None:
    """For the page: the sessions waiting for ubw, and the one whose shell asks its password."""
    if not UBW_LOCKED or not HELD or BRING.is_set():
        return None
    return {"count": len(HELD), "names": [str(m.get("name") or os.path.basename(str(m.get("cwd") or "").rstrip("/"))) for m in HELD.values()][:40],
            "unlock": UNLOCK_SID if UNLOCK_SID in Session.all else ""}


async def api_held(request: web.Request) -> web.Response:
    """The page's two buttons while sessions wait for ubw. "unlock": one is brought back now, the
    last one used, for its shell to ask the password; the same one when asked again. "now": all
    of them, each asking for itself."""
    global UNLOCK_SID
    action = str((await body_json(request)).get("action") or "")
    if action not in ("unlock", "now"):
        raise web.HTTPBadRequest(text="action must be unlock or now")
    if action == "now":
        log.info("bringing the sessions back without waiting for ubw, asked from %s", client(request))
        BRING.set()
        Bus.changed()
        return web.json_response({"ok": True})
    async with RESTORING:
        if UNLOCK_SID not in Session.all:
            if not HELD:
                raise web.HTTPConflict(text="No session is waiting any more")
            sid = max(HELD, key=lambda k: float(HELD[k].get("since") or 0))
            await restore_session(sid, HELD[sid])
            HELD.pop(sid, None)
            UNLOCK_SID = sid
            Bus.changed()
    return web.json_response(Session.all[UNLOCK_SID].view())


RESTORING = asyncio.Lock()  # one at a time: the page's Unlock, and restore_sessions


async def restore_sessions() -> None:
    """Sessions that ended while mute was not running (HELD), which is what restarting the computer
    does, brought back (asked for on 2026-12-16), oldest first, once ubw is unlocked. See
    restore_session."""
    await BRING.wait()
    log.info("bringing back %d sessions that ended while mute was not running", len(HELD))
    for sid in sorted(HELD, key=lambda k: HELD[k].get("created") or 0):
        async with RESTORING:
            if sid not in HELD:
                continue
            try:
                await restore_session(sid, HELD[sid])
            except Exception:  # noqa: BLE001 - one session must not keep the others away
                log.warning("session %s: could not bring it back", sid, exc_info=True)
            HELD.pop(sid, None)
    Bus.changed()


async def restore_session(sid: str, meta: dict[str, Any]) -> None:
    """One session, under its old id, with its name, project, log and last words: a shell in its
    folder, and Claude resumed in its conversation if Claude was running there (`claude --resume`,
    in the folder the conversation started in). Its scrollback and what ran in it are gone; a
    conversation open in another Claude is left alone. A turn cut off shows as to review."""
    project = str(meta.get("project") or "")
    if project not in PROJECTS:
        project = ""
    # Claude was running there: its hooks said so, or (without hooks) the terminal showed it. Or it
    # was about to, when the computer (or mute) stopped again.
    claude = meta.get("agent") == "claude" or meta.get("fg_agent") == "claude"
    cid = str((meta.get("claude_id") if claude else "") or meta.get("resume") or "")
    cwd, command, why = str(meta.get("cwd") or ""), "", ""
    who = "Claude"
    if not claude and OPENCODE_ID.fullmatch(cid or (str(meta.get("claude_id") or "") if meta.get("agent") == "opencode" else "")):
        cid, who = cid or str(meta["claude_id"]), "opencode"
        command = f"opencode --session {cid}"
    elif cid and CONVO_ID.fullmatch(cid):
        convo = await asyncio.to_thread(find_conversation, cid, claude_ids())
        if not convo:
            why = "its Claude conversation was not found"
        elif convo["open"] == "mute":
            why = f"its Claude conversation is open in {convo['open_label']}"
        elif convo["open"]:
            why = "its Claude conversation is open in another terminal"
        else:
            cwd, command = convo["cwd"], with_hooks(f"claude --resume {cid}")
    if not cwd or not os.path.isdir(cwd):
        if command:
            command, why = "", f"the folder its {who} conversation started in is gone ({tilde(cwd)})"
        cwd = (project_folder(project) if project else "") or default_folder() or str(Path.home())
        if not os.path.isdir(cwd):
            cwd = str(Path.home())
    if command and who == "Claude" and claude_wanted_here():
        for _ in range(300):  # on another computer, Claude may still be downloading
            if (Path(claude_bin_dir()) / "claude").exists():
                break
            await asyncio.sleep(1)
    cut = bool(command) and meta.get("state") in ("working", "needs")
    keep = {k: meta[k] for k in ("created", "order", "color", "full", "log", "last_message", "last_prompt", "todos", "size") if k in meta}
    keep["seen"] = False if cut else bool(meta.get("seen", True))
    if not is_alive(sock_path(sid)):
        sock_path(sid).unlink(missing_ok=True)
    s = await Session.spawn(str(meta.get("name") or ""), project, cwd, sid=sid, meta=keep)
    if command and s.term:
        s.command, s.command_since, s.resume = command, now(), cid
        s.add_log("mute", f"Brought back after a restart: {who} carries on its conversation"
                  + (" (its turn was cut off: tell it to carry on)" if cut else ""))
    else:
        s.add_log("mute", f"Brought back after a restart, as a shell in {tilde(cwd)}" + (f" ({why})" if why else ""))
    log.info("session %s (%s): brought back after a restart, %s%s", sid, s.label(),
             f"to resume {who} conversation {cid}" if command else "as a shell", f" ({why})" if why else "")
    Bus.changed()


def body_color(body: dict[str, Any]) -> str:
    """A project's or session's colour from a request: #rrggbb, or "" for none. The page puts it
    in a style attribute, so nothing else gets through."""
    color = str(body["color"] or "").strip().lower()
    if color and not re.fullmatch(r"#[0-9a-f]{6}", color):
        raise web.HTTPBadRequest(text="color must look like #rrggbb")
    return color


async def api_session_update(request: web.Request) -> web.Response:
    s = get_session(request)
    body = await body_json(request)
    if "name" in body:
        s.name = str(body["name"] or "").strip()[:80]
    if "project" in body:
        project = str(body["project"] or "")
        if project and project not in PROJECTS:
            raise web.HTTPBadRequest(text="No such project")
        if project != s.project and "order" not in body:  # last in its new project, as a dropped project goes
            s.order = max([now()] + [x.order + 1 for x in project_sessions(project)])
        s.project = project
    if "order" in body:  # dropped before or after another session: the page sends the midpoint
        try:
            order = float(body["order"])
        except (TypeError, ValueError):
            raise web.HTTPBadRequest(text="order must be a number")
        if not math.isfinite(order):
            raise web.HTTPBadRequest(text="order must be a number")
        s.order = order
    if "color" in body:  # its row and terminal bar, tinted (asked for on 2026-12-16)
        s.color = body_color(body)
    if "full" in body:  # kept here rather than per browser (asked for on 2026-12-16)
        if not isinstance(body["full"], bool):
            raise web.HTTPBadRequest(text="full must be true or false")
        s.full = body["full"]
    if "pin" in body:
        pin = body["pin"]
        by = "agent" if body.get("by") == "agent" else "you"
        if pin is None or pin == "":
            if s.pin:
                s.add_log(by, "Back from " + s.pin["bucket"])
            s.pin = None
        else:
            bucket = pin.get("bucket") if isinstance(pin, dict) else str(pin)
            if bucket not in ("waiting", "parked"):
                raise web.HTTPBadRequest(text="pin must be waiting or parked")
            reason = short(pin.get("reason") if isinstance(pin, dict) else "", 200)
            s.pin = {"bucket": bucket, "reason": reason or ("Moved here by you" if by == "you" else ""),
                     "by": by, "since": now()}
            s.add_log(by, f"{'Declared' if by == 'agent' else 'Moved to'} {bucket}" + (f": {reason}" if reason else ""))
    if "seen" in body:
        s.seen = bool(body["seen"])
    if "snooze" in body:
        minutes = float(body["snooze"] or 0)
        s.snooze = now() + minutes * 60 if minutes > 0 else 0
        if minutes > 0:
            s.add_log("you", f"Snoozed for {int(minutes)} min")
    if "queued" in body and isinstance(body["queued"], list):
        s.queued = [short(x, 4000) for x in body["queued"]][:20]
    if "unqueue" in body:  # one taken back, by its text: the list may have moved on since the page drew it
        text = str(body["unqueue"])
        if text not in s.queued:
            raise web.HTTPConflict(text="It was already sent")
        s.queued.remove(text)
        s.add_log("you", f"Took back: {short(text, 200)}")
    log.info("session %s (%s): changed %s", s.id, s.label(), ", ".join(
        f"{k}={json.dumps(body[k])[:80]}" if k in ("name", "project", "color", "full", "pin", "seen", "snooze") else k for k in body))
    Bus.changed()
    return web.json_response(s.view())


async def api_session_delete(request: web.Request) -> web.Response:
    s = get_session(request)
    await s.kill()
    return web.json_response({"id": s.id})


async def api_session_screen(request: web.Request) -> web.Response:
    s = get_session(request)
    lines = s.term.lines() if s.term else []
    return web.json_response({"lines": lines, "size": list(s.term.size) if s.term else []})


async def api_session_log(request: web.Request) -> web.Response:
    s = get_session(request)
    return web.json_response(s.log)


async def api_session_answer(request: web.Request) -> web.Response:
    s = get_session(request)
    body = await body_json(request)
    index = body.get("index")
    action = str(body.get("action") or "")
    step, indices = body.get("step"), body.get("indices")
    if indices is not None and not (isinstance(indices, list) and all(isinstance(i, int) for i in indices)):
        raise web.HTTPBadRequest(text="indices: a list of option numbers")
    try:
        said = await s.answer(action, int(index) if index is not None else None, str(body.get("text") or ""),
                              step=int(step) if step is not None else None, indices=indices, request=str(body.get("request") or ""))
    except web.HTTPException as e:
        log.warning("session %s (%s): answer %s%s refused: %s", s.id, s.label(), action,
                    f" {index}" if index is not None else "", e.text)
        raise
    log.info("session %s (%s): answered %s%s: %s", s.id, s.label(), action, f" {index}" if index is not None else "", short(said, 80))
    # done: the prompt is over (false between Claude's questions: the page stays on it)
    return web.json_response({"ok": True, "said": said, "done": bool(not s.need or s.need.get("answered"))})


async def api_session_send(request: web.Request) -> web.Response:
    """Type a message into the session, or queue it until the agent's turn ends."""
    s = get_session(request)
    body = await body_json(request)
    text = str(body.get("text") or "").strip()
    if not text or not s.term:
        raise web.HTTPBadRequest(text="Nothing to send")
    if s.state == "working" and (s.hooks or body.get("queue")):
        s.queued.append(text)
        log.info("session %s (%s): queued a %d-character message", s.id, s.label(), len(text))
        s.add_log("you", f"Queued: {short(text, 200)}")
        Bus.changed()
        return web.json_response({"ok": True, "queued": True})
    if s.state == "needs" and s.need and s.need["kind"] not in ("attention", "error"):
        raise web.HTTPConflict(text="It is waiting on an answer; answer that first.")
    s.armed = True
    await s.type_message(text)
    log.info("session %s (%s): typed a %d-character message", s.id, s.label(), len(text))
    s.seen = True
    Bus.changed()
    return web.json_response({"ok": True, "queued": False})


async def api_session_stop(request: web.Request) -> web.Response:
    """Interrupt the agent's turn, as Esc does in its terminal: a phone has no such key (asked for
    on 2026-12-23). Claude's Interrupt hook then ends the turn; another agent is read off its
    terminal. What was queued for the turn's end is sent then. `prompt` and `files`: the message
    itself, when Claude had said nothing yet and gave it back (take_back), for the page's own line;
    the body's `draft` is that line's pref, so it is there even if this answer never arrives."""
    s = get_session(request)
    draft = (await body_json(request)).get("draft") if request.can_read_body else ""
    if s.stopping:
        raise web.HTTPConflict(text="It is being stopped already.")
    if s.state != "working" or not s.term or not (s.agent or s.fg_agent):
        raise web.HTTPConflict(text="It isn't working on anything now.")
    s.stopping, back = True, {}
    try:
        if s.has_plugin():
            await s.ask_plugin("interrupt")
        else:
            await s.term.write(b"\x1b")
            if "opencode" in (s.agent, s.fg_agent):  # it asks for a second one
                await asyncio.sleep(0.3)
                await s.term.write(b"\x1b")
        if s.hooks:
            for _ in range(30):
                await asyncio.sleep(0.1)
                if s.state != "working":
                    back = await s.take_back()
                    break
    finally:
        s.stopping = False
    stopped = s.state != "working"
    if s.hooks and stopped and s.queued:
        asyncio.ensure_future(s.deliver_queued())
    log.info("session %s (%s): stopped from the page (%s now%s)", s.id, s.label(), s.state, ", its message given back" if back.get("prompt") else "")
    keep_draft(draft, s.id, back)
    return web.json_response({"ok": True, "stopped": stopped, "prompt": "", "files": [], **back})


def keep_draft(key: Any, sid: str, back: dict[str, Any]) -> None:
    """The message a Stop gave back, as the draft of the line it came from, before what it has."""
    if not isinstance(key, str) or not key.startswith("draft.") or not PREF_KEY.fullmatch(key) or not (back.get("prompt") or back.get("files")):
        return
    page = prefs_view()
    was = page.get(key) if isinstance(page.get(key), dict) else {}
    page[key] = {"text": "\n".join(x for x in (back.get("prompt"), was.get("text")) if x), "t": round(now()), "sid": sid,
                 "files": [*(back.get("files") or []), *(was.get("files") or [])]}
    if len(json.dumps(page)) > PREFS_MAX:
        return  # the page's answer has it still
    SETTINGS["page"] = page
    write_json(STATE / "settings.json", SETTINGS)
    Bus.changed(save=False)


# A file given to a session from the page: a screenshot pasted or dropped on its terminal, or a
# phone's photo (asked for on 2026-12-21). A browser's clipboard is not this computer's, so Claude's
# own Ctrl+V finds nothing. It is kept in state/files/<session>/ and its path typed, which Claude
# Code takes as an image; kept two weeks, since a resumed conversation may look at it again.

FILE_MAX = 25 * 1024 * 1024
FILES_KEEP = 14 * 86400


async def file_body(request: web.Request) -> bytes:
    """The request's body, up to FILE_MAX (aiohttp's own limit, 1 MB, is for the JSON ones)."""
    data = bytearray()
    if (request.content_length or 0) <= FILE_MAX:
        async for chunk in request.content.iter_chunked(1 << 16):
            data += chunk
            if len(data) > FILE_MAX:
                break
        else:
            return bytes(data)
    raise web.HTTPRequestEntityTooLarge(max_size=FILE_MAX, actual_size=request.content_length or len(data),
                                        text=f"Too big: {FILE_MAX >> 20} MB at most")


def prune_files() -> None:
    for f in (STATE / "files").glob("*/*"):
        try:
            if f.stat().st_mtime < time.time() - FILES_KEEP:
                f.unlink()
                f.parent.rmdir()  # once empty
        except OSError:
            pass


def keep_file(sid: str, name: str, data: bytes) -> Path:
    prune_files()
    folder = STATE / "files" / sid
    folder.mkdir(parents=True, exist_ok=True)
    for d in (folder.parent, folder):
        d.chmod(0o700)
    # Only letters, digits, dots and dashes: the path is typed into a shell or an agent.
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(name)).strip("-.")[-60:] or "file"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(1000):
        path = folder / f"{stamp}{f'-{n}' if n else ''}-{name}"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        return path
    raise OSError("too many files at once")


async def api_session_file(request: web.Request) -> web.Response:
    """Keep a file (?name=, the body its bytes) for a session; with ?type=1, type its path there."""
    s = get_session(request)
    typed = request.query.get("type") == "1"
    if not s.term:
        raise web.HTTPConflict(text="This session has ended")
    if typed and s.state == "needs" and s.need and s.need["kind"] not in ("attention", "error"):
        raise web.HTTPConflict(text="It is waiting on an answer; answer that first.")
    data = await file_body(request)
    if not data:
        raise web.HTTPBadRequest(text="The file is empty")
    try:
        path = await asyncio.to_thread(keep_file, s.id, request.query.get("name", ""), data)
    except OSError as e:
        raise web.HTTPInternalServerError(text=f"Could not keep the file: {e}") from None
    if typed:
        await s.term.type_text(shlex.quote(str(path)) + " ", enter=False)
        s.seen = True
        Bus.changed()
    log.info("session %s (%s): given a file, %d bytes%s", s.id, s.label(), len(data), ", its path typed" if typed else "")
    return web.json_response({"path": str(path), "name": path.name, "size": len(data)})


def changes_folder(request: web.Request) -> str:
    return get_session(request).cwd if request.path.startswith("/api/sessions/") else project_folder(get_project(request)["id"])


async def api_changes(request: web.Request) -> web.Response:
    return web.json_response(await changes_in(changes_folder(request)))


async def api_changes_diff(request: web.Request) -> web.Response:
    q = request.query
    return web.json_response(await file_diff(changes_folder(request), q.get("path", ""), q.get("old", ""), q.get("scope", "work")))


def query_list(request: web.Request, key: str, most: int) -> list[str]:
    """A list of texts in the query, as JSON: a repeated key would not reach another computer."""
    try:
        got = json.loads(request.query.get(key, "[]"))
    except ValueError:
        got = None
    if not isinstance(got, list) or len(got) > most or not all(isinstance(x, str) for x in got):
        raise web.HTTPBadRequest(text=f"{key}: a JSON list of at most {most} texts")
    return got


async def api_tree(request: web.Request) -> web.Response:
    """?folders=["", "src"]: these folders of the project's (or the session's), listed."""
    return web.json_response(await files_tree(changes_folder(request), query_list(request, "folders", 200)))


async def api_file(request: web.Request) -> web.Response:
    """?path=, and ?known= the version the page has: a file to show."""
    path = path_in(changes_folder(request), request.query.get("path", ""))
    return web.json_response(await asyncio.to_thread(read_text_file, path, request.query.get("known", "")))


async def api_file_raw(request: web.Request) -> web.StreamResponse:
    """?path=: a picture as itself, or (?download=1, and always for what isn't one) the file to keep."""
    path = path_in(changes_folder(request), request.query.get("path", ""))
    st = await asyncio.to_thread(regular_file, path)
    if REMOTE and st.st_size > RAW_MAX:
        raise web.HTTPRequestEntityTooLarge(max_size=RAW_MAX, actual_size=st.st_size, text=f"Too big: {RAW_MAX >> 20} MB at most from another computer")
    if not os.access(path, os.R_OK):
        raise web.HTTPForbidden(text=f"{tilde(path)}: Permission denied")
    return web.FileResponse(path, headers=raw_headers(path, request.query.get("download") == "1"))


async def api_find(request: web.Request) -> web.Response:
    """?q=: files of the project's folder by name."""
    root = changes_folder(request)
    if not root or not os.path.isdir(root):
        return web.json_response({"files": []})
    files = await files_under(root)
    return web.json_response({"files": await asyncio.to_thread(match_files, root, files, request.query.get("q", "")[:200])})


async def api_paths(request: web.Request) -> web.Response:
    """?names=["server.py", …]: which words of a session's terminal are files."""
    s = get_session(request)
    names = [n for n in query_list(request, "names", 60) if n and len(n) < 1024 and "\0" not in n]
    return web.json_response({"files": await terminal_paths(s, names)})


async def api_notify(request: web.Request) -> web.Response:
    """Post to the bell: {"message", "title"?, "url"?, "session"?} (mute-notify sends these)."""
    body = await body_json(request)
    message = str(body.get("message") or "").strip()
    title = str(body.get("title") or "").strip()
    if not message and not title:
        raise web.HTTPBadRequest(text="Give a message")
    s = Session.all.get(str(body.get("session") or ""))
    note = add_note(title or (s.label() if s else "Notification"), message if title else (message if s else ""),
                    url=str(body.get("url") or ""), source="agent" if s else "api",
                    session=s.id if s else "", project=s.project if s else str(body.get("project") or ""))
    if not title and not s:
        note["title"] = short(message, 200)
    if s:
        s.add_log("agent", f"Notified you: {short(message or title, 200)}")
    return web.json_response(note)


async def api_notes_update(request: web.Request) -> web.Response:
    """{"read": true, "ids": [...] or "all"}; {"clear": true} drops the read ones; {"push": false}
    stops pushing unread notes to the phone, true starts again (from now on: see push_on)."""
    body = await body_json(request)
    if "push" in body:
        if not isinstance(body["push"], bool):
            raise web.HTTPBadRequest(text="push must be true or false")
        if body["push"] != push_on():
            if body["push"]:
                SETTINGS.pop("push", None)
                SETTINGS["push_since"] = now()
            else:
                SETTINGS["push"] = False
            write_json(STATE / "settings.json", SETTINGS)
            log.info("notes: pushing to the phone turned %s by %s, %s", "on" if body["push"] else "off",
                     client(request), browser(request))
    ids = body.get("ids")
    hit = []
    if "read" in body:
        for n in NOTES:
            if ids == "all" or (isinstance(ids, list) and n["id"] in ids):
                n["read"] = bool(body["read"])
                hit.append(n["id"])
    dropped = 0
    if body.get("clear"):
        dropped = sum(1 for n in NOTES if n["read"])
        NOTES[:] = [n for n in NOTES if not n["read"]]
    unread = sum(1 for n in NOTES if not n["read"])
    if "read" in body:
        which = f"all {len(hit)}" if ids == "all" else ", ".join(map(str, ids or [])) + (f" ({len(hit)} of {len(ids)} found)" if len(hit) != len(ids or []) else "")
        log.info("notes: %s marked %s from %s, %s; %d unread", which, "read" if body["read"] else "unread", client(request), browser(request), unread)
    if body.get("clear"):
        log.info("notes: %d read ones cleared by %s", dropped, client(request))
    Bus.changed()
    return web.json_response({"unread": unread, "push": push_view()})


async def api_hook(request: web.Request) -> web.Response:
    s = Session.all.get(request.match_info["id"])
    if s:
        try:
            ev = await request.json()
        except ValueError:
            raise web.HTTPBadRequest()
        if isinstance(ev, dict):
            s.on_hook(ev)
    return web.json_response({})


async def api_hook_commands(request: web.Request) -> web.Response:
    """What mute's plugin in opencode is asked to do: held until there is something (Session.commands)."""
    s = Session.all.get(request.match_info["id"])
    if not s:
        raise web.HTTPNotFound()
    return web.json_response(await s.commands())


async def api_project_create(request: web.Request) -> web.Response:
    p = new_project(await body_json(request))
    log.info("project %s (%s) created%s%s", p["id"], p["name"], f" in {p['repo']}" if p.get("repo") else "",
             f", inside {p['parent']}" if p.get("parent") else "")
    project_log(p, "you", "Created the project")
    asyncio.ensure_future(refresh(p))
    Bus.changed()
    return web.json_response(project_view(p))


async def refresh(p: dict[str, Any]) -> None:
    try:
        await poll_project(p)
    except Exception as e:  # noqa: BLE001
        p["gh_error"] = short(e, 200)
        log.warning("project %s (%s): GitHub check crashed", p["id"], p["name"], exc_info=True)
    Bus.changed()


async def api_project_update(request: web.Request) -> web.Response:
    p = get_project(request)
    body = await body_json(request)
    update_project(p, body)
    log.info("project %s (%s): changed %s", p["id"], p["name"], ", ".join(
        f"{k}={json.dumps(body[k])[:80]}" if k in ("name", "repo", "github", "pr", "parent", "order", "color", "wake") else k for k in body))
    if {"repo", "github", "pr"} & body.keys():
        asyncio.ensure_future(refresh(p))
    Bus.changed()
    return web.json_response(project_view(p))


async def api_project_delete(request: web.Request) -> web.Response:
    p = get_project(request)
    q = request.query
    result = await remove_worktree(p, q.get("close") == "1", q.get("discard") == "1") if q.get("worktree") == "1" else None
    removed = result["folder"] if result else ""
    # Its sessions and sub-projects move up a level, into its own parent if it has one.
    up = p.get("parent", "") if p.get("parent", "") in PROJECTS else ""
    for s in project_sessions(p["id"]):
        s.project = up
    for meta in HELD.values():
        if meta.get("project") == p["id"]:
            meta["project"] = up
    for child in PROJECTS.values():
        if child.get("parent") == p["id"]:
            child["parent"] = up
            if p.get("repo") and not child.get("repo") and not removed:  # it worked in this one's folder: it still does
                child["repo"] = p["repo"]
    settle_notes(project=p["id"])
    del PROJECTS[p["id"]]
    log.info("project %s (%s) deleted; its sessions and sub-projects moved up to %s", p["id"], p["name"], up or "the top")
    if removed and p.get("worktree_of"):
        await recount_worktrees(p["worktree_of"])
    Bus.changed()
    return web.json_response({"id": p["id"], **({"worktree": result} if result else {})})


async def api_project_refresh(request: web.Request) -> web.Response:
    p = get_project(request)
    await refresh(p)
    return web.json_response(project_view(p))


async def api_project_log(request: web.Request) -> web.Response:
    p = get_project(request)
    entries = list(p.get("log") or [])
    for s in project_sessions(p["id"]):
        entries += [{**e, "label": s.label()} for e in s.log]
    entries.sort(key=lambda e: e["t"], reverse=True)
    return web.json_response(entries[:300])


async def api_check_log(request: web.Request) -> web.Response:
    """The failed steps' log of a GitHub Actions job, from its details URL."""
    p = get_project(request)
    url = request.query.get("url", "")
    m = re.search(r"github\.com/([\w.-]+/[\w.-]+)/actions/runs/(\d+)(?:/job/(\d+))?", url)
    if not m or not GH:
        raise web.HTTPBadRequest(text="Only GitHub Actions runs have a log here; open the link instead.")
    args = [GH, "run", "view", m.group(2), "-R", m.group(1), "--log-failed"]
    if m.group(3):
        args += ["--job", m.group(3)]
    code, out, err = await run(*args, timeout=60)
    if code != 0:
        raise web.HTTPBadGateway(text=short(err, 400) or "gh failed")
    lines = out.splitlines()
    return web.Response(text="\n".join(lines[-400:]) or "(the log is empty)",
                        content_type="text/plain", charset="utf-8")


async def ws_events(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    Bus.clients.add(ws)
    t0, who = time.monotonic(), client(request)
    who = f"{who}, {browser(request)}"
    log.info("page connected from %s (%d open)", who, len(Bus.clients))
    await ws.send_str(json.dumps(snapshot()))
    try:
        # The page pings: our heartbeat's pings never reach its script, so it could not
        # otherwise tell a live socket from one a proxy or a sleep left dead.
        async for msg in ws:
            if msg.type == WSMsgType.TEXT and msg.data == "ping":
                await ws.send_str('{"type":"pong"}')
    finally:
        Bus.clients.discard(ws)
        log.info("page from %s disconnected after %s (%d open; %s)", who, span(time.monotonic() - t0), len(Bus.clients),
                 f"close code {ws.close_code}" if ws.close_code is not None else "no close code")
    return ws


async def ws_term(request: web.Request) -> web.WebSocketResponse:
    s = get_session(request)
    if not s.term:
        raise web.HTTPGone()
    ws = web.WebSocketResponse(heartbeat=30)
    await ws.prepare(request)
    term, sized = s.term, request.query.get("sizes") == "1"
    queue = term.join(ws, sized)
    t0, who = time.monotonic(), client(request)
    log.info("session %s (%s): terminal opened from %s, %s", s.id, s.label(), who, browser(request))

    async def pump_output() -> None:
        while (data := await queue.get()) is not None:
            if isinstance(data, bytes):
                await ws.send_bytes(data)
            elif sized:
                await ws.send_str(json.dumps(data))
        await ws.close(code=4000, message=b"session ended")

    pump = asyncio.create_task(pump_output())
    try:
        async for msg in ws:
            if msg.type == WSMsgType.BINARY:
                s.on_input(msg.data)
                await term.write(msg.data)
            elif msg.type == WSMsgType.TEXT:
                ctl = json.loads(msg.data)
                if ctl.get("type") == "resize":
                    term.resize(int(ctl["cols"]), int(ctl["rows"]), ws)
    finally:
        pump.cancel()
        term.leave(ws)
        log.info("session %s (%s): terminal from %s closed after %s", s.id, s.label(), who, span(time.monotonic() - t0))
    return ws


async def index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


# ---------------------------------------------------------------- access

def allowed_host(host: str) -> bool:
    """Refuse names we don't know, so a web page can't reach us by DNS rebinding."""
    host = host.lower()
    if host.startswith("["):
        name = host[1:host.find("]")] if "]" in host else host
    else:
        name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name in ("localhost", HOST.lower()) or name.startswith(HOST.lower() + ".") or name in EXTRA_HOSTS


@web.middleware
async def guard(request: web.Request, handler):
    if any(request.remote and request.remote.removeprefix("::ffff:") in r.ips for r in made_containers()):
        # What runs in a container may not drive mute, which has shells on this computer.
        raise web.HTTPForbidden(text="Not from one of mute's containers")
    if not allowed_host(request.host):
        raise web.HTTPForbidden(text="Unknown host name; add it with --hosts")
    # Another site's page must not drive us: no foreign Origin on anything that acts.
    origin = request.headers.get("Origin")
    if origin and (request.method not in ("GET", "HEAD") or request.headers.get("Upgrade")):
        if urlparse(origin).netloc.lower() != request.host.lower():
            raise web.HTTPForbidden(text="Cross-origin request refused")
    if TOKEN:
        given = request.headers.get("X-Mute-Token") or request.cookies.get("mute_token") or \
            request.query.get("token") or ""
        if not hmac.compare_digest(given, TOKEN):
            raise web.HTTPUnauthorized(text="Open the page once as /?token=… to sign in")
        response = await handler(request)
        if request.query.get("token") and isinstance(response, web.StreamResponse) and not response.prepared:
            response.set_cookie("mute_token", TOKEN, httponly=True, samesite="Strict", max_age=90 * 86400)
        return response
    return await handler(request)


@web.middleware
async def fresh_static(request: web.Request, handler):
    """The page's files are checked with the server on every load (a 304 when unchanged),
    so a browser never runs an old app.js it kept from before an update."""
    response = await handler(request)
    if request.path.startswith(("/static/", "/plugins/")):
        response.headers.setdefault("Cache-Control", "no-cache")
    return response


def allow_only(spec: str):
    """Middleware refusing clients outside `spec`, a comma-separated list of IPs/CIDRs."""
    try:
        nets = [ipaddress.ip_network(part.strip()) for part in spec.split(",") if part.strip()]
    except ValueError as e:
        sys.exit(f"--allow: {e}")

    @web.middleware
    async def check(request: web.Request, handler):
        try:
            ip = ipaddress.ip_address(request.remote or "")
        except ValueError:
            raise web.HTTPForbidden(text="Unknown client address")
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_loopback and not any(ip in net for net in nets):
            raise web.HTTPForbidden(text="Not allowed by --allow")
        return await handler(request)

    return check


# ---------------------------------------------------------------- logging

def client(request: web.Request) -> str:
    """Who sent it: behind a proxy, the address it forwarded for, then the proxy's own."""
    fwd = request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
    return f"{fwd} via {request.remote}" if fwd else str(request.remote or "?")


def browser(request: web.Request) -> str:
    """"Chrome on macOS": enough to tell one computer or phone from another in the log."""
    ua = request.headers.get("User-Agent", "")
    os_name = next((name for key, name in (("iPhone", "iOS"), ("iPad", "iPadOS"), ("Android", "Android"), ("CrOS", "ChromeOS"),
                                           ("Mac OS X", "macOS"), ("Windows", "Windows"), ("Linux", "Linux")) if key in ua), "")
    app = next((name for key, name in (("Edg/", "Edge"), ("Firefox/", "Firefox"), ("CriOS/", "Chrome"), ("HeadlessChrome/", "headless Chrome"),
                                       ("Chrome/", "Chrome"), ("Safari/", "Safari")) if key in ua), "")
    return f"{app or 'a browser'} on {os_name}" if os_name else app or short(ua, 60) or "no browser"


QUIET_PATHS = ("/static/", "/plugins/", "/api/state", "/api/folders", "/api/claude/conversations", "/api/plugins/")


@web.middleware
async def request_log(request: web.Request, handler):
    """One line per request: anything that changes something, every refusal and failure, and
    (with --debug) the rest. Paths only: a ?token= never reaches the log."""
    t0 = time.monotonic()
    status, why = 500, ""
    try:
        response = await handler(request)
        status = response.status
        return response
    except web.HTTPException as e:
        status, why = e.status, short(e.text, 200) if e.status >= 400 else ""
        raise
    finally:
        ms = (time.monotonic() - t0) * 1000
        if request.path.startswith("/ws/") and status < 400:
            pass  # the socket handlers log their own opening and closing
        elif request.path.startswith("/api/hook/") and status < 400:
            pass  # Session.on_hook logs the event (with --debug)
        else:
            quiet = request.method in ("GET", "HEAD") and status < 400 and (
                request.path == "/" or request.path.startswith(QUIET_PATHS) or request.path.endswith(("/screen", "/log", "/checklog", "/tree", "/file", "/file/raw", "/find", "/paths")))
            level = logging.WARNING if status >= 400 else logging.DEBUG if quiet else logging.INFO
            log.log(level, "%s %s %s %.0fms from %s%s", request.method, request.path, status, ms, client(request),
                    f": {why}" if why else "")


def setup_logging(path: Path | None, debug: bool) -> None:
    """Log to `path` (rotated at 5 MB, 3 old files kept) and to stderr, in local time."""
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=3, encoding="utf-8"))
    for h in handlers:
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)  # request_log says it better
    logging.getLogger("asyncio").setLevel(logging.INFO)


# ---------------------------------------------------------------- startup

def write_hook_settings() -> None:
    """The settings file `claude --settings` loads in mute sessions: every event to mute-hook."""
    hook = {"type": "command", "command": str(BIN / "mute-hook"), "timeout": 5}
    events = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PermissionRequest", "PostToolUse",
              "PostToolUseFailure", "Notification", "Stop", "StopFailure", "Interrupt",
              "SubagentStart", "SubagentStop", "Elicitation", "SessionEnd"]
    write_json(HOOKS_FILE, {"hooks": {e: [{"hooks": [hook]}] for e in events}})


async def on_startup(app: web.Application) -> None:
    metas = read_json(STATE / "sessions.json", {})
    PROJECTS.update(read_json(STATE / "projects.json", {}))
    saved = read_json(STATE / "settings.json", {})
    SETTINGS.update(saved if isinstance(saved, dict) else {})
    for p in PROJECTS.values():  # saved before projects could nest
        p.setdefault("parent", "")
        p.setdefault("order", p.get("created", 0))
        p.setdefault("color", "")
    NOTES.extend(read_json(STATE / "notifications.json", []))
    # Re-attach to sessions that outlived a restart; forget the ones that died meanwhile.
    for sock in sorted(SOCKS.glob("*.sock")):
        sid = sock.stem
        if not ID.match(sid):
            continue
        if not is_alive(sock):
            sock.unlink(missing_ok=True)
            pid_path(sid).unlink(missing_ok=True)
            continue
        s = Session(sid, metas.get(sid, {}))
        Session.all[sid] = s
        # Its screen as mute left it, then the program drawn again, so a terminal opened now
        # isn't blank until something is typed.
        s.attach(*take_replay(sid, s.size), redraw=True)
    for f in replay_dir().glob("*.bin"):  # sessions gone meanwhile
        f.unlink(missing_ok=True)
    # The ones that died meanwhile (the computer restarted, most often) are brought back below.
    dead = {sid: meta for sid, meta in metas.items() if sid not in Session.all and ID.match(sid) and isinstance(meta, dict)}
    # Notes about sessions that ended while mute was not running.
    for n in NOTES:
        if n.get("session") and n["session"] not in Session.all:
            n["read"] = True
    log.info("started: %d sessions re-attached, %d projects, %d notes (%d unread)", len(Session.all), len(PROJECTS),
             len(NOTES), sum(1 for n in NOTES if not n["read"]))
    if QUIET:
        log.info("quiet hours: no push to ntfy from %s to %s (%s)", hhmm(QUIET[0]), hhmm(QUIET[1]), time.strftime("%Z"))
    if not push_on():
        log.info("notes: pushing to the phone is off (the bell's switch)")
    await asyncio.to_thread(prune_files)
    app["tasks"] = [asyncio.create_task(t()) for t in (scan_loop, command_loop, waiting_loop, push_loop, gh_loop, unlock_loop)]
    if dead:
        HELD.update(dead)
        app["tasks"].append(asyncio.create_task(restore_sessions()))
    if REMOTE:
        start_install_claude()
    else:
        load_hosts()
        await note_addresses()
        for r in HOSTS.values():
            r.start()
    subscribe = CONFIG["ntfy"].get("subscribe") or []
    for url in [subscribe] if isinstance(subscribe, str) else subscribe:
        app["tasks"].append(asyncio.create_task(ntfy_loop(str(url))))
    for problem in PLUGIN_ERRORS:
        if not any(n["title"] == problem and not n["read"] for n in NOTES):  # once, not at every restart
            add_note(problem, "See mute.log, and the plugin's table in the config.", source="mute")
    for plugin in PLUGINS.values():
        for fn in plugin.startups:
            try:
                await fn()
            except Exception:  # noqa: BLE001
                plugin.log.exception("plugin %s: its startup failed", plugin.name)
        app["tasks"] += [asyncio.create_task(fn()) for fn in plugin.tasks]


async def on_shutdown(app: web.Application) -> None:
    global STOPPING
    STOPPING = True
    log.info("stopping: %d sessions keep running under dtach", len(Session.all))
    for t in app.get("tasks", []):
        t.cancel()
    await asyncio.gather(*(r.stop() for r in HOSTS.values()))  # mute keeps running there, as sessions do here
    for plugin in PLUGINS.values():
        for fn in plugin.shutdowns:
            try:
                await fn()
            except Exception:  # noqa: BLE001
                plugin.log.exception("plugin %s: its shutdown failed", plugin.name)
    Bus.save()
    for ws in list(Bus.clients):
        await ws.close(code=1001, message=b"server restarting")
    for s in list(Session.all.values()):
        s.wake_plugin(False)
        if s.term:
            save_replay(s.id, bytes(s.term.history), s.term.sizes)
            await s.term.shutdown()


def replay_dir() -> Path:
    """Each terminal's recent output, kept while mute restarts (the sessions go on under dtach): a
    line with the sizes it was written at (`Term.sizes`), then the output as it was."""
    return STATE / "replay"


def save_replay(sid: str, data: bytes, sizes: list[list[int]]) -> None:
    if not data:
        return
    try:
        replay_dir().mkdir(mode=0o700, exist_ok=True)
        fd = os.open(replay_dir() / f"{sid}.bin", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps({"sizes": sizes}).encode() + b"\n" + data)
    except OSError as e:
        log.warning("session %s: its screen could not be kept for the restart: %s", sid, e)


# After a new size, Claude Code (2.1.358) goes home and erases each row of the screen, then draws it
# again, with a rule as wide as it is over its box and under it.
CLAUDE_REDRAW = re.compile(rb"\x1b\[H\x1b\[2K(?:\x1b\[1B\x1b\[2K)+")
CLAUDE_RULE = re.compile(rb"\x1b\[38;[\d;]+m((?:\xe2\x94\x80){20,})\x1b\[39m\r")


def guess_sizes(data: bytes, size: tuple[int, int]) -> list[list[int]]:
    """The sizes a terminal's output was written at, read off what Claude drew: for what was kept by
    a mute from before 2026-12-27, which didn't say. (To remove once none is left to update.)"""
    starts = [(0, size[1]), *((m.start(), m.group().count(b"\x1b[2K")) for m in CLAUDE_REDRAW.finditer(data))]
    sizes: list[list[int]] = []
    for (at, rows), end in zip(starts, [at for at, _ in starts[1:]] + [len(data)]):
        rule = CLAUDE_RULE.search(data, at, end)
        cols = len(rule.group(1)) // 3 if rule else sizes[-1][1] if sizes else size[0]
        if not sizes or sizes[-1][1:] != [cols, rows]:
            sizes.append([at, cols, rows])
    return sizes


def take_replay(sid: str, size: tuple[int, int]) -> tuple[bytes, list[list[int]] | None]:
    path = replay_dir() / f"{sid}.bin"
    try:
        data = path.read_bytes()
    except OSError:
        return b"", None
    path.unlink(missing_ok=True)
    if not data.startswith(b'{"sizes": '):
        return data, guess_sizes(data, size)
    head, _, data = data.partition(b"\n")
    return data, json.loads(head)["sizes"]


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="mute: one page for many coding-agent sessions.")
    p.add_argument("--address", default=BIND, help="address to listen on; 0.0.0.0 for every interface (default: %(default)s)")
    p.add_argument("--port", type=int, default=PORT, help="port to listen on (default: %(default)s)")
    p.add_argument("--allow", default="", metavar="IPS",
                   help="comma-separated IPs or CIDRs allowed to connect; loopback always is (default: anyone who can reach the address)")
    p.add_argument("--hosts", default="", metavar="NAMES",
                   help="other host names the page may be reached by, comma-separated (IPs, localhost and this host's name always work)")
    token = p.add_mutually_exclusive_group()
    token.add_argument("--token", default="", help="shared secret: open the page once as /?token=… (shows in ps; see --token-file)")
    token.add_argument("--token-file", type=Path, metavar="FILE", help="read the shared secret from FILE")
    p.add_argument("--config", type=Path, default=CONFIG_PATH, metavar="FILE",
                   help="notifications and ntfy settings (default: %(default)s; see config.example.toml)")
    p.add_argument("--state", type=Path, default=STATE, metavar="DIR",
                   help="sessions, projects, notifications and dtach sockets (default: %(default)s)")
    p.add_argument("--gh-poll", type=int, default=GH_POLL, metavar="SECONDS",
                   help="seconds between GitHub checks of each project, at least 15 (default: %(default)s)")
    p.add_argument("--log", default="", metavar="FILE",
                   help="log file, rotated at 5 MB with 3 old ones kept; 'none' for the terminal only (default: <state>/mute.log)")
    p.add_argument("--debug", action="store_true",
                   help="log more: every hook event, page load and ntfy message")
    far = p.add_argument_group("on another computer (started over SSH by the mute the page talks to)")
    far.add_argument("--remote", action="store_true",
                     help="listen on <state>/mute.sock instead of a port, and hold sessions with bin/mute-dtach")
    far.add_argument("--claude-version", default="", metavar="VERSION", help="the Claude Code to install there ('none': none)")
    far.add_argument("--claude-dir", type=Path, metavar="DIR", help="where that Claude goes, in a folder per version")
    far.add_argument("--claude-downloads", default=CLAUDE_DOWNLOADS, metavar="URL", help="where Claude is downloaded from")
    far.add_argument("--claude-args", default="", metavar="ARGS", help="added to `claude` in its sessions")
    far.add_argument("--image-path", default="", metavar="PATH", help="in a container: its image's PATH, kept in its sessions")
    return p.parse_args()


def main() -> None:
    global STATE, SOCKS, HOOKS_FILE, RCFILE, CONFIG_PATH, BIND, PORT, TOKEN, EXTRA_HOSTS, GH_POLL, QUIET
    global REMOTE, SOCKET_PATH, DTACH_CMD, CLAUDE_DIR, CLAUDE_VERSION, CLAUDE_ARGS, CLAUDE_DOWNLOADS, IMAGE_PATH, AVAILABLE
    args = parse_args()
    BIND, PORT = args.address, args.port
    STATE = args.state.expanduser().resolve()
    SOCKS, HOOKS_FILE, RCFILE = STATE / "sessions", STATE / "claude-hooks.json", STATE / "bashrc"
    CONFIG_PATH = args.config.expanduser()
    EXTRA_HOSTS = {h.strip().lower() for h in args.hosts.split(",") if h.strip()}
    GH_POLL = max(15, args.gh_poll)
    try:
        TOKEN = args.token_file.expanduser().read_text().strip() if args.token_file else args.token
    except OSError as e:
        sys.exit(f"--token-file: {e}")
    CONFIG.update(load_config())
    try:
        QUIET = quiet_hours(CONFIG["ntfy"])
    except ValueError as e:
        sys.exit(f"{CONFIG_PATH}: [ntfy] {e}")
    CLAUDE_ARGS = args.claude_args.strip()
    if args.remote:
        REMOTE, SOCKET_PATH = True, STATE / "mute.sock"
        DTACH_CMD = [sys.executable, str(BIN / "mute-dtach")]
        CLAUDE_DIR, CLAUDE_VERSION = (args.claude_dir.expanduser() if args.claude_dir else None), args.claude_version.strip()
        CLAUDE_DOWNLOADS, IMAGE_PATH = args.claude_downloads.rstrip("/"), args.image_path
        os.umask(0o077)
        for f in BIN.iterdir():  # mute-notify and mute-state run on mute's own Python there
            text = f.read_text(encoding="utf-8", errors="replace") if f.is_file() else ""
            if text.startswith("#!/usr/bin/env python3\n"):
                f.write_text(f"#!{sys.executable}\n" + text.split("\n", 1)[1], encoding="utf-8")
    elif DTACH is None:
        sys.exit("dtach is missing: install it (e.g. `apt install dtach` or `brew install dtach`)")
    SOCKS.mkdir(parents=True, exist_ok=True)
    if REMOTE:
        write_rcfile()
    AVAILABLE = agents_here()
    setup_logging(None if args.log.lower() == "none" else Path(args.log).expanduser() if args.log else STATE / "mute.log", args.debug)
    write_hook_settings()
    if str(CONFIG["projects"].get("default_folder") or "").strip() and not default_folder():
        log.warning("[projects] default_folder %s is not a folder: sessions start in the home folder",
                    CONFIG["projects"]["default_folder"])
    load_plugins()
    middlewares = [guard, to_remote, fresh_static]
    if args.allow.strip():
        middlewares.insert(0, allow_only(args.allow))
    middlewares.insert(0, request_log)  # outermost, so it sees what the others refuse
    app = web.Application(middlewares=middlewares)
    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.add_routes([
        web.get("/", index),
        web.get("/api/state", api_state),
        web.get("/api/folders", api_folders),
        web.get("/api/claude/conversations", api_conversations),
        web.post("/api/sessions", api_session_create),
        web.patch("/api/sessions/{id}", api_session_update),
        web.delete("/api/sessions/{id}", api_session_delete),
        web.get("/api/sessions/{id}/screen", api_session_screen),
        web.get("/api/sessions/{id}/log", api_session_log),
        web.post("/api/sessions/{id}/answer", api_session_answer),
        web.post("/api/sessions/{id}/send", api_session_send),
        web.post("/api/sessions/{id}/stop", api_session_stop),
        web.post("/api/sessions/{id}/files", api_session_file),
        web.get("/api/sessions/{id}/changes", api_changes),
        web.get("/api/sessions/{id}/changes/diff", api_changes_diff),
        web.get("/api/projects/{id}/changes", api_changes),
        web.get("/api/projects/{id}/changes/diff", api_changes_diff),
        *[web.get(f"/api/{kind}/{{id}}/{path}", fn) for kind in ("projects", "sessions")
          for path, fn in (("tree", api_tree), ("file", api_file), ("file/raw", api_file_raw), ("find", api_find))],
        web.get("/api/sessions/{id}/paths", api_paths),
        web.post("/api/hook/{id}", api_hook),
        web.post("/api/hook/{id}/commands", api_hook_commands),
        web.post("/api/notify", api_notify),
        web.patch("/api/notifications", api_notes_update),
        web.post("/api/projects", api_project_create),
        web.patch("/api/projects/{id}", api_project_update),
        web.delete("/api/projects/{id}", api_project_delete),
        web.post("/api/projects/{id}/refresh", api_project_refresh),
        web.get("/api/projects/{id}/branches", api_project_branches),
        web.post("/api/projects/{id}/worktree", api_project_worktree),
        web.get("/api/projects/{id}/worktrees", api_worktrees),
        web.get("/api/projects/{id}/worktrees/info", api_worktree_info),
        web.get("/api/projects/{id}/worktrees/size", api_worktree_size),
        web.post("/api/projects/{id}/worktrees/remove", api_worktree_remove),
        web.post("/api/projects/{id}/worktrees/prune", api_worktree_prune),
        web.get("/api/projects/{id}/log", api_project_log),
        web.get("/api/projects/{id}/checklog", api_check_log),
        web.get("/ws/events", ws_events),
        web.get("/ws/term/{id}", ws_term),
        web.patch("/api/here", api_here),
        web.post("/api/held", api_held),
        web.patch("/api/folds", api_folds),
        web.patch("/api/prefs", api_prefs),
        web.get("/api/hosts/ssh", api_ssh_hosts),
        web.post("/api/hosts", api_host_add),
        web.delete("/api/hosts/{name}", api_host_remove),
        web.post("/api/hosts/{name}/reconnect", api_host_reconnect),
        web.get("/api/hosts/{name}/hostkey", api_host_key),
        web.post("/api/hosts/{name}/login", api_host_login),
        web.post("/api/hosts/{name}/logout", api_host_logout),
        web.post("/api/hosts/{name}/power", api_container_power),
        web.get("/api/hosts/{name}/commits", api_container_commits),
        web.post("/api/hosts/{name}/commits", api_container_commits),
        web.get("/api/containers", api_containers),
        web.get("/api/containers/info", api_container_info),
        web.post("/api/containers", api_container_add),
        web.static("/static", STATIC),
        *[route for plugin in PLUGINS.values() for route in plugin.routes],
        *[web.static(f"/plugins/{plugin.name}", folder) for plugin in PLUGINS.values() if (folder := plugin.static())],
    ])
    if REMOTE:
        app.add_routes([web.post("/api/remote/claude-state", api_claude_state),
                        web.post("/api/remote/claude", api_remote_claude)])
        log.info("mute (remote side) on %s; Claude %s", SOCKET_PATH, CLAUDE_VERSION or "not installed by mute")
        web.run_app(app, path=str(SOCKET_PATH), print=None, tcp_keepalive=False)  # a socket file has no TCP
        return
    log.info("mute on http://%s:%s (hooks report to %s); state in %s, config %s%s%s", BIND, PORT, hook_url(), STATE, CONFIG_PATH,
             f"; allowed: {args.allow}" if args.allow.strip() else "", f"; host names: {', '.join(sorted(EXTRA_HOSTS))}" if EXTRA_HOSTS else "")
    web.run_app(app, host=BIND, port=PORT, print=None)


if __name__ == "__main__":
    main()
