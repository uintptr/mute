"""For container_test.py and container_ui.py: a throwaway mute (port 7724) on a made-up computer, with
a home folder of its own, that makes real containers with the real docker. Every container, image and
volume it makes is labelled with its state folder, and goes at the end (`finish`): yours are never
touched. Claude is a stand-in, downloaded from a server of this test's (port 7725): it reports that it
started, as the real one does through mute's hooks, and echoes what it is told."""
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

PORT, DOWNLOADS = 7724, 7725
os.environ["MUTE_TEST_URL"] = f"http://127.0.0.1:{PORT}"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, call  # noqa: E402

IMAGE = "debian:13-slim"
CLAUDE = r'''#!/bin/sh
case "$1" in --version) echo "@ (Claude Code)"; exit 0;; esac
echo "stand-in Claude @: $*"
ev() { printf '{"session_id": "c-%s", "cwd": "%s", "hook_event_name": "%s", "source": "startup"}' "$$" "$PWD" "$1" | "$MUTE_BIN/mute-hook"; }
ev SessionStart
while read -r line; do [ "$line" = quit ] && break; echo "heard: $line"; done
'''


def up():
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=2).read()
        return True
    except OSError:
        return False


def until(pred, timeout=60, every=0.25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        got = pred()
        if got:
            return got
        time.sleep(every)
    return None


def docker(*args, check=False):
    r = subprocess.run(["docker", *args], capture_output=True, text=True, check=check, timeout=300)
    return r.stdout.strip() if r.returncode == 0 else ""


def git(folder, *args):
    r = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout.strip()


class Box:
    def __init__(self, args=(), config="", ntfy=""):
        if up():
            sys.exit(f"something already listens on {PORT}")
        self.tmp = Path(tempfile.mkdtemp(prefix="mute-ct.", dir="/tmp"))  # short: dtach sockets live in it
        self.home, self.state = self.tmp / "home", self.tmp / "state"
        self.args, self.proc = list(args), None
        (self.home / ".local/bin").mkdir(parents=True)
        (self.home / ".ssh").mkdir()
        (self.home / ".ssh/id_secret").write_text("a private key\n")
        (self.home / ".gitconfig").write_text("[user]\n\tname = \"Ada \\\"The\\\" Tester\"\n\temail = ada@example.org\n[init]\n\tdefaultBranch = main\n")
        os.environ["GIT_CONFIG_GLOBAL"] = str(self.home / ".gitconfig")  # not yours: it may sign, or have hooks
        # docker, but for the container named in <tmp>/keep, which it doesn't delete.
        (self.home / ".local/bin/docker").write_text(f"""#!/bin/sh
[ "$1" = rm ] && [ -e {self.tmp}/keep ] && case "$*" in *"$(cat {self.tmp}/keep)"*) echo "Error response from daemon: busy" >&2; exit 1;; esac
exec {shutil.which("docker")} "$@"
""")
        (self.home / ".local/bin/docker").chmod(0o755)
        self.claude("7.0.1")
        # The real opencode when it is installed here, on no account of yours: made-up logins.
        real = shutil.which("opencode") or str(Path.home() / ".opencode/bin/opencode")
        said = subprocess.run([real, "--version"], capture_output=True, text=True, env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}).stdout.strip() if os.path.exists(real) else ""
        self.opencode = said.split("v")[-1].strip()
        if self.opencode:
            (self.home / ".local/bin/opencode").symlink_to(os.path.realpath(real))
        (self.home / ".local/share/opencode").mkdir(parents=True, exist_ok=True)
        (self.home / ".local/share/opencode/auth.json").write_text(json.dumps({
            "openrouter": {"type": "api", "key": "sk-or-made-up"}, "anthropic": {"type": "oauth", "refresh": "refresh-me", "access": "x", "expires": 0}}))
        # On docker's own address: a container attached to downloads its Claude itself.
        self.gateway = docker("network", "inspect", "-f", "{{(index .IPAM.Config 0).Gateway}}", "bridge") or "127.0.0.1"
        serve = threading.Thread(target=self.downloads, daemon=True)
        serve.start()
        (self.tmp / "config.toml").write_text(
            f'[remote]\nclaude_downloads = "http://{self.gateway}:{DOWNLOADS}"\nclaude_token_file = "{self.tmp}/token"\n'
            f'[containers]\nimage = "{IMAGE}"\n{config}\n[ntfy]\n{ntfy.format(gateway=self.gateway)}\n')
        (self.tmp / "token").write_text("sk-ant-oat01-not-a-real-token\n")

    def claude(self, version):
        """The Claude this computer runs: containers follow it."""
        self.version = version
        tmp = self.home / ".local/bin/claude.new"
        tmp.write_text(CLAUDE.replace("@", version))
        tmp.chmod(0o755)
        tmp.replace(self.home / ".local/bin/claude")

    def downloads(self):
        asked = self.asked = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parts = self.path.strip("/").split("/")
                data = CLAUDE.replace("@", parts[0]).encode()
                asked.append((self.client_address[0], self.path))  # who asks: mute, or a container itself
                body = data if parts[-1] == "claude" else json.dumps({"platforms": {p: {"size": len(data), "checksum": hashlib.sha256(data).hexdigest()}
                                                                                   for p in ("linux-x64", "linux-arm64", "linux-x64-musl", "linux-arm64-musl")}}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        http.server.ThreadingHTTPServer((self.gateway, DOWNLOADS), Handler).serve_forever()

    def start(self):
        uv = shutil.which("uv")
        cache = subprocess.run([uv, "cache", "dir"], capture_output=True, text=True, check=True).stdout.strip()
        python = subprocess.run([uv, "python", "dir"], capture_output=True, text=True, check=True).stdout.strip()
        env = {"HOME": str(self.home), "PATH": f"{self.home}/.local/bin:{Path(uv).parent}:/usr/local/bin:/usr/bin:/bin", "SHELL": "/bin/bash", "LANG": "C.UTF-8",
               "USER": os.environ.get("USER", ""), "UV_CACHE_DIR": cache, "UV_PYTHON_INSTALL_DIR": python}
        self.proc = subprocess.Popen([uv, "run", "--quiet", "--script", str(ROOT / "server.py"), *self.args, "--port", str(PORT), "--state", str(self.state),
                                      "--config", str(self.tmp / "config.toml"), "--log", str(self.tmp / "mute.log")],
                                     stdout=subprocess.DEVNULL, stderr=(self.tmp / "stderr").open("a"), start_new_session=True, env=env)
        if not until(up, 60):
            sys.exit(f"mute did not start; see {self.tmp}/stderr")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()  # uv, which passes it on to server.py
            self.proc.wait(timeout=30)
            until(lambda: not up(), 10)

    def repo(self, name, files=None):
        folder = self.home / "src" / name
        folder.mkdir(parents=True)
        env = {**os.environ, "HOME": str(self.home)}
        subprocess.run(["git", "init", "-q", "-b", "main", str(folder)], check=True, env=env)
        for path, text in {"README.md": f"# {name}\n", **(files or {})}.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_text(text)
        subprocess.run(["git", "-C", str(folder), "add", "-A"], check=True, env=env)
        subprocess.run(["git", "-C", str(folder), "commit", "-qm", "first"], check=True, env=env)
        return folder

    def label(self):
        return "mute.state=" + hashlib.sha256(str(self.state.resolve()).encode()).hexdigest()[:16]

    def finish(self):
        """What this test made goes: its sessions, its containers and the images built for them."""
        try:
            for s in call("GET", "/api/state")["sessions"] if up() else []:
                if not s.get("host"):
                    call("DELETE", f"/api/sessions/{s['id']}")
        except OSError:
            pass
        self.stop()
        for kind, ls, rm in (("containers", ("ps", "-aq"), ("rm", "-f", "-v")), ("images", ("image", "ls", "-q"), ("rmi", "-f"))):
            ids = docker(*ls, "--filter", f"label={self.label()}").split()
            if ids:
                docker(*rm, *dict.fromkeys(ids))
            print(f"     {len(set(ids))} {kind} of this test left, removed")
        # What it kept stays in /tmp to look at, but not its copies of Claude and opencode:
        # half a gigabyte a run, in memory where /tmp is.
        for big in ("opencode", "claude"):
            shutil.rmtree(self.state / big, ignore_errors=True)


def host(name):
    return next((h for h in call("GET", "/api/state")["hosts"] if h["name"] == name), None)


def online(name, timeout=150):
    """Wait for it, saying how long each step took."""
    t0, seen = time.time(), ""
    while time.time() - t0 < timeout:
        h = host(name) or {}
        now = f"{h.get('state')} {h.get('detail')}".strip()
        if now != seen:
            print(f"       {time.time() - t0:5.1f} s  {name}: {now[:150]}", flush=True)
            seen = now
        if h.get("state") == "online":
            return h
        if h.get("need") or not h:
            return None
        time.sleep(0.2)
    return None
