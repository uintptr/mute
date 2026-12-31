"""Containers, with the real docker, on a mute and a home folder of this test's own (dockbox.py).

    uv run --no-project --with aiohttp python -I tests/container_test.py [part…]

The parts run side by side, each on containers of its own:
- alone: one of no project, as another computer: up with a shell in its home folder, folders and
  projects made in it from here, a session's folder too; the real opencode when it is installed
  here (no model is asked): started, its plugin talking to mute, its API keys only when ticked;
- plain: a project's repo in debian:13-slim (no git, no curl, no Python): this user, a clone at the
  repo's own path, nothing else of the home folder; its project and Claude there by themselves; a
  terminal, hooks, a note; a port; mute itself out of reach; Claude follows this computer's;
- branch: from the project's Dockerfile, on a new branch, origin's, or a shallow repo's: what goes
  along and what doesn't; its commits brought here, onto which branches, again, and rebased;
- trap: a clone whose config, hooks and refs are an agent's, a git and a mute that aren't: nothing of
  it runs here, whatever is asked of it;
- wrong: an image that doesn't build, one that doesn't exist, a port that is taken: said once, not
  tried again by itself, nothing left behind; then right;
- twice: one name asked for several times at once; one that docker doesn't delete stays, and stays
  out; mute there gone and its process number another's;
- attach: a container somebody else runs: mute goes in and out, and it is left as it was;
- power: stopped and started, from here and outside mute, and mute restarted: the sessions come back;
- alpine: no bash, no glibc, busybox's ps; Claude started in it, and an opencode of the image's own;
- refused: what New container… must not accept.
Needs docker, and about 300 MB of its disk, given back at the end (the base images stay)."""
import asyncio
import http.server
import json
import os
import platform
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from dockbox import IMAGE, PORT, Box, call, docker, git, host, online, up, until  # noqa: E402

PLATFORM = "linux-arm64" if platform.machine() in ("aarch64", "arm64") else "linux-x64"  # of the default image

failed = []


def is_here(address):
    """Whether an address is this computer's own, and not a container's."""
    with socket.socket() as s:
        try:
            s.bind((address, 0))
        except OSError:
            return False
    return True


def check(what, ok, info=""):
    print(f"{'ok  ' if ok else 'FAIL'} {threading.current_thread().name}: {what}{f'  ({info})' if info != '' and not ok else ''}", flush=True)
    if not ok:
        failed.append(what)
    return ok


def project(name, folder, **extra):
    return call("POST", "/api/projects", {"name": name, "repo": str(folder), **extra})["id"]


def make(pid, **extra):
    r = call("POST", "/api/containers", {"project": pid, **extra})
    if "error" in r:
        raise RuntimeError(r)
    return r["name"]


def state():
    return call("GET", "/api/state")


def log(pid):
    return call("GET", f"/api/projects/{pid}/log")


def there(name, kind="sessions"):
    return [x for x in state()[kind] if x.get("host") == name]


def screen(sid):
    return "\n".join(call("GET", f"/api/sessions/{sid}/screen").get("lines") or [])


def shell(name, command="", **extra):
    sid = call("POST", "/api/sessions", {"host": name, "name": "sh", "command": command, **extra})["id"]
    until(lambda: screen(sid).rstrip().endswith(("$", "#")), 15)
    return sid


def says(sid, command, want, timeout=15):
    """Type a command, and wait for what it says; the screen without its line breaks (a narrow one)."""
    call("POST", f"/api/sessions/{sid}/send", {"text": command})
    return until(lambda: want in screen(sid).replace("\n", ""), timeout) is not None


def inside(name, script, user=None):
    """A command in it as an agent would run it, not through mute."""
    r = subprocess.run(["docker", "exec", *(["-u", user] if user else []), f"mute-{name}", "sh", "-c", script], capture_output=True, text=True, timeout=60)
    return r.returncode, (r.stdout + r.stderr).strip()


def ask(gateway, port=PORT):
    """In sh, in a container: what this mute answers it."""
    return f"""$(head -n 1 $(ls -d /home/*/.mute-remote/bin/*/bin/mute-relay | head -n 1) | cut -c 3-) -c 'import http.client
c = http.client.HTTPConnection("{gateway}", {port}, timeout=5)
c.request("GET", "/api/state", headers={{"Host": "localhost"}}); r = c.getresponse(); print(r.status, r.read()[:60])'"""


class Proxy(http.server.ThreadingHTTPServer):
    """A reverse proxy in front of mute, as far as a GET."""

    def __init__(self, address, port):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{self.path}", timeout=10) as r:
                        code, data = r.status, r.read()
                except urllib.error.HTTPError as e:
                    code, data = e.code, e.read()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        super().__init__((address, port), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()


def alone(box):
    info = call("GET", "/api/containers/info")
    check("New container… without a project: the image, the logins, and nothing of a repo", info["image"] == IMAGE and "folder" not in info and info["opencode"]["logins"] == ["openrouter"], info)
    name = make("", start="shell")
    check("it is called box", name == "box", name)
    if not check("it comes up", online(name), host(name)):
        return
    first = until(lambda: next(iter(there(name)), None), 20) or {}
    home = host(name)["home"]
    check("with a shell in its home folder, and no project", first.get("cwd") == home and not first.get("agent") and there(name, "projects") == [], first)
    sid = first.get("id") or shell(name)
    until(lambda: screen(sid).rstrip().endswith("$"), 15)
    check("this user, on a computer of that name", says(sid, 'echo "[$(id -u) $(hostname) $PWD]"', f"[{os.getuid()} box {home}]"), screen(sid))
    check("folders are made there as anywhere", says(sid, "mkdir -p src/by-hand && cd src/by-hand && pwd", f"{home}/src/by-hand"), screen(sid))
    check("and offered to a Folder field", f"{home}/src/by-hand/" in json.dumps(call("GET", f"/api/folders?prefix={home}/src/&host={name}")).replace("~", home), call("GET", f"/api/folders?prefix={home}/src/&host={name}"))
    r = call("POST", "/api/projects", {"host": name, "name": "App", "repo": "~/work/app"})
    check("a project in a folder that isn't there: said", r.get("error") == 400 and r["text"] == f"No such folder: {home}/work/app", r)
    r = call("POST", "/api/projects", {"host": name, "name": "App", "repo": "work/app", "mkdir": True})
    check("or made, when asked", r.get("repo") == f"{home}/work/app" and r["id"].endswith("@box") and inside(name, f"stat -c '%u %F' {home}/work/app")[1] == f"{os.getuid()} directory", r)
    s = call("POST", "/api/sessions", {"host": name, "name": "", "project": r["id"], "cwd": f"{home}/work/app/deep", "mkdir": True})
    check("a session's folder too", s.get("cwd") == f"{home}/work/app/deep", s)
    r = call("POST", "/api/projects", {"host": name, "name": "Root", "repo": "/nope", "mkdir": True})
    check("one it may not make: why", r.get("error") == 409 and "Permission denied" in r["text"], r)
    r = call("GET", f"/api/hosts/{name}/commits")
    check("no repo of this computer, so no commits to bring", r.get("error") == 409 and "no clone" in r["text"], r)
    check("a second one is box-2", (two := make("", start="opencode", logins=True)) == "box-2", two)
    check("it comes up", online(two), host(two))
    check("nothing of this computer is mounted but the agents' programs", sorted((m["Destination"], m["RW"]) for m in json.loads(docker("inspect", f"mute-{name}"))[0]["Mounts"]) == [("/opt/mute/claude", False), ("/opt/mute/opencode", False)])
    if box.opencode:
        s = until(lambda: next((s for s in there(two) if s["agent"] == "opencode" and s["hooks"]), None), 60)
        check("opencode starts in it, the one of this computer, and its plugin reaches mute", s and inside(two, "/opt/mute/opencode/*/bin/opencode --version")[1].split("v")[-1] == box.opencode, [(s["agent"], screen(s["id"])) for s in there(two)])
        sid = shell(two)
        check("typed in a shell too, by its name", says(sid, "command -v opencode; echo $OPENCODE_DISABLE_AUTOUPDATE", "/bin/opencode"), screen(sid))
        _, out = inside(two, "cd /home/*/.local/share/opencode && stat -c %a auth.json && cat auth.json")
        check("its API keys, as ticked; not a browser's login", out.startswith("600") and "sk-or-made-up" in out and "refresh-me" not in out, out)
        check("which opencode there reads", "openrouter" in inside(two, "HOME=$(echo /home/*) /opt/mute/opencode/*/bin/opencode auth list", str(os.getuid()))[1].lower())
        check("not in the other, where it wasn't", "No such file" in inside(name, "cat /home/*/.local/share/opencode/auth.json")[1])
        check("its log has the names, not the keys", "opencode's keys for openrouter" in (box.tmp / "mute.log").read_text() and "sk-or" not in (box.tmp / "mute.log").read_text())
    call("POST", f"/api/hosts/{name}/power", {"on": False})
    check("stopped", until(lambda: host(name)["state"] == "stopped", 20))
    call("POST", f"/api/hosts/{name}/power", {"on": True})
    online(name)
    check("started again: its shells and its files are back", until(lambda: len(there(name)) == 2, 20) and inside(name, f"ls -d {home}/work/app/deep")[0] == 0, there(name))
    for n in (name, two):
        call("DELETE", f"/api/hosts/{n}")
    check("deleted", not docker("ps", "-aq", "--filter", "name=^mute-box"))


def plain(box):
    folder = box.repo("shop")
    pid = project("Shop", folder, color="#26A69A")
    info = call("GET", f"/api/containers/info?project={pid}")
    check("New container… knows the folder and the image", info.get("folder") == str(folder) and info["image"] == IMAGE and info["dockerfiles"] == [], info)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    (box.home / ".claude.json").write_text(json.dumps({"theme": "dark", "projects": {str(folder): {"hasTrustDialogAccepted": True}}}))
    name = make(pid, start="claude", ports=f"{port}:8000")
    check("named after its project", name == "shop", name)
    if not check("it comes up", online(name), host(name)):
        return
    ps = until(lambda: there(name, "projects"), 20) or [{}]
    check("its project is there, with its folder and colour", ps[0].get("name") == "Shop" and ps[0]["repo"] == str(folder) and ps[0]["color"].upper() == "#26A69A", ps)
    agent = until(lambda: next((s for s in there(name) if s["agent"] == "claude" and s["hooks"]), None), 40)
    check("Claude started in it by itself, and its hook reached mute", agent and agent["cwd"] == str(folder), [(s["name"], s["agent"], s["state"], screen(s["id"]).strip()) for s in there(name)])
    check("Claude is this computer's version, downloaded once for them all", agent and "stand-in Claude 7.0.1" in screen(agent["id"]) and
          sum(is_here(who) and p.startswith("/7.0.1/") and p.endswith(f"/{PLATFORM}/claude") for who, p in box.asked) == 1, box.asked)
    known = json.loads(inside(name, "cat ~/.mute-remote/claude/.claude.json")[1])
    check("a folder you trust in Claude here is trusted there, and no other", known["theme"] == "dark" and known["projects"] == {str(folder): {"hasTrustDialogAccepted": True}}, known)
    sid = shell(name)
    me = f"{os.getuid()}:{os.getgid()}"
    check("a shell there is this user, in the project's folder", says(sid, 'echo "[$(id -u):$(id -g) $(whoami) $PWD]"', f"[{me} {docker('exec', '-u', '0', 'mute-shop', 'id', '-nu', str(os.getuid()))} {folder}]"), screen(sid))
    check("git is there, which the image lacks, and its clone is clean", says(sid, "git status -sb; cat README.md; echo d-$((1+1))", "d-2") and "## main" in screen(sid) and "# shop" in screen(sid), screen(sid))
    says(sid, "echo made there > made.txt; echo done-$((1+1))", "done-2")
    check("what it writes is there, not here", not (folder / "made.txt").exists() and inside(name, f"cat {folder}/made.txt")[1] == "made there")
    ch = call("GET", f"/api/projects/{ps[0]['id']}/changes")
    check("and shows in its project's Changes", [f["path"] for f in (ch.get("work") or {}).get("files") or []] == ["made.txt"], ch)
    _, out = inside(name, f"ls -A {box.home} {box.home}/src; ls {box.home}/.ssh; ls /var/run/docker.sock; env | grep -i -E 'ssh|token'")
    check("nothing else of the home folder, no docker socket, no agent", "id_secret" not in out and out.count("No such file") == 2 and "SOCK" not in out and out.split("\n")[1] == "src", out)
    check("nothing of this computer is mounted in it but the agents' programs", sorted((m["Destination"], m["RW"]) for m in json.loads(docker("inspect", "mute-shop"))[0]["Mounts"]) == [("/opt/mute/claude", False), ("/opt/mute/opencode", False)], docker("inspect", "-f", "{{json .Mounts}}", "mute-shop"))
    check("Claude there has its login, from the token file", says(sid, 'echo "t:${CLAUDE_CODE_OAUTH_TOKEN%-token}"', "t:sk-ant-oat01-not-a-real"), screen(sid))
    rc, out = inside(name, "touch /opt/mute/claude/x")
    check("the Claudes it shares are read-only", rc != 0 and "Read-only" in out, out)
    call("POST", f"/api/sessions/{sid}/send", {"text": "$MUTE_BIN/mute-notify 'from the container' -t Hello"})
    check("a note from it is in the bell here", until(lambda: any(n["title"] == "Hello" and n.get("host") == name for n in state()["notes"]), 15))
    call("POST", f"/api/sessions/{sid}/send", {"text": "$(head -n 1 $MUTE_BIN/mute-relay | cut -c 3-) -m http.server 8000 >/dev/null 2>&1 &"})
    check("its port is this computer's", until(lambda: subprocess.run(["curl", "-s", "-m", "2", f"http://127.0.0.1:{port}/README.md"], capture_output=True, text=True).stdout == "# shop\n", 10))
    _, out = inside(name, ask(box.gateway))
    check("it may not ask this mute anything", out.startswith("403 ") and "containers" in out, out)
    check("which mute checked by itself", host(name)["container"]["reach"] == "", host(name))

    async def terminal():
        async with aiohttp.ClientSession() as http, http.ws_connect(f"ws://127.0.0.1:{PORT}/ws/term/{sid}") as ws:
            await ws.send_str('{"type":"resize","cols":90,"rows":30}')
            await ws.send_bytes(b"clear; seq 1 20000 | tail -n 3; stty size\r")
            got, end = b"", time.time() + 15
            while time.time() < end and b"30 90" not in got:
                msg = await ws.receive(timeout=15)
                got += msg.data if isinstance(msg.data, bytes) else b""
            return got
    got = asyncio.run(terminal())
    check("a terminal in it, at the page's size", b"19999" in got and b"30 90" in got, got[-200:])
    _, before = inside(name, "ls /proc | grep -c '^[0-9]'")
    check("a closed terminal leaves nothing running there", until(lambda: int(inside(name, "grep -l [m]ute-relay /proc/[0-9]*/cmdline 2>/dev/null | wc -l")[1]) <= 4, 75), before)
    box.claude("7.0.2")
    check("Claude updated here: the next one there is it", until(lambda: "7.0.2" in inside(name, f"/opt/mute/claude/{PLATFORM}/bin/claude --version")[1], 40))
    check("and mute there says so", until(lambda: host(name)["claude"].get("detail") == "Claude 7.0.2", 20), host(name)["claude"])
    r = call("DELETE", f"/api/hosts/{name}")
    check("deleted: its container, its place here; the repo as it was", r["problem"] == "" and not docker("ps", "-aq", "--filter", "name=^mute-shop$") and not host(name) and git(folder, "status", "--porcelain") == ""
          and git(folder, "for-each-ref", "--format=%(refname)") == "refs/heads/main", r)


DOCKERFILE = f"""FROM {IMAGE}
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends git >/dev/null && mkdir -p /opt/tool/bin && printf '#!/bin/sh\\necho the tool\\n' > /opt/tool/bin/tool && chmod 755 /opt/tool/bin/tool
ENV PATH=/opt/tool/bin:$PATH
USER nobody
ENTRYPOINT ["/bin/false"]
"""
DEFAULT = "mcr.microsoft.com/devcontainers/base:debian"  # has git


def commit(name, folder, *files, branch="", script=""):
    """An agent's commits there, one a file."""
    rc, out = inside(name, f"cd {folder} && {f'git switch -q {branch} 2>/dev/null || git switch -qc {branch}; ' if branch else ''}{script}"
                     + " && ".join(f"echo {f} > {f} && git add {f} && git commit -qm {f}" for f in files) + " && git rev-parse HEAD", str(os.getuid()))
    if rc:
        raise RuntimeError(out)
    return out.splitlines()[-1]


def branch(box):
    up_, folder = box.tmp / "api.git", box.repo("api", {"Dockerfile": DOCKERFILE, "web/index.html": "hi\n", ".gitignore": ".env\nbig/\nnotes.txt\n", ".worktreeinclude": ".env\nbig/\n"})
    git(folder, "init", "-q", "--bare", "-b", "main", str(up_))
    git(folder, "remote", "add", "origin", str(up_))
    git(folder, "push", "-q", "origin", "main", "main:refs/heads/theirs")
    git(folder, "fetch", "-q", "origin")
    git(folder, "remote", "set-head", "origin", "main")
    git(folder, "tag", "v1")
    git(folder, "switch", "-qc", "secret")
    git(folder, "commit", "-q", "--allow-empty", "-m", "not pushed")
    git(folder, "switch", "-q", "main")
    git(folder, "remote", "set-url", "origin", "https://user:hunter2@example.org/api.git")
    (folder / ".env").write_text("KEY=1\n")
    (folder / "notes.txt").write_text("private\n")
    (folder / "big").mkdir()
    with (folder / "big/blob").open("wb") as f:
        f.truncate(101 << 20)
    (folder / "README.md").write_text("changed, not committed\n")
    pid = project("API", folder)
    sub = project("Web", folder / "web", parent=pid)
    info = call("GET", f"/api/containers/info?project={sub}")
    check("New container… knows the branch, what isn't committed, and what goes along", (info["branch"], info["changes"], info["include"]) == ("main", 1, [".env", "big/"]), info)
    check("and offers its Dockerfile", call("GET", f"/api/containers/info?project={pid}")["dockerfiles"] == ["Dockerfile"])
    name = make(pid, name="api", dockerfile="Dockerfile", branch="fix/login", bypass=True, start="claude")
    if not check("built from it, it comes up", online(name, 280), host(name)):
        return
    sid = shell(name)
    check("the image's own PATH is kept, its user and entrypoint not", says(sid, "tool; id -u", "the tool") and says(sid, 'echo "u$(id -u)"', f"u{os.getuid()}"), screen(sid))
    agent = until(lambda: next((s for s in there(name) if s["agent"] == "claude" and s["hooks"]), None), 40)
    check("Claude there runs without asking, as it was ticked", agent and "--permission-mode bypassPermissions" in screen(agent["id"]).replace("\n", ""), agent and screen(agent["id"]))
    rc, out = inside(name, f"cd {folder} && git status -sb && git branch -a --format='%(refname)' && git tag && git remote get-url origin && cat README.md .env; ls notes.txt big; git log --all --format=%s", str(os.getuid()))
    check("on the new branch, from origin's, with origin's branches and the tags", out.split("\n")[0] == "## fix/login" and all(x in out.split("\n") for x in ("refs/heads/fix/login", "refs/remotes/origin/HEAD", "refs/remotes/origin/theirs", "v1")), out)
    check("the README as committed, not as it is here", "# api" in out and "not committed" not in out, out)
    check("with what .worktreeinclude lists, up to 100 MB", "KEY=1" in out and out.count("No such file") == 2, out)
    check("not my other branches, nor a login in origin's address", "not pushed" not in out and "refs/heads/secret" not in out and "hunter2" not in out and "https://example.org/api.git" in out, out)
    check("the log says so", any(".env" in e["text"] and "big/: over 100 MB" in e["text"] for e in log(pid)), log(pid)[:3])

    bring = lambda: call("POST", f"/api/hosts/{name}/commits")  # noqa: E731
    left = lambda: call("GET", f"/api/hosts/{name}/commits")  # noqa: E731
    before = git(folder, "for-each-ref", "--format=%(refname) %(objectname)")
    check("nothing to bring yet, and nothing would be lost", bring() == {"brought": [], "failed": [], "changes": 0, "other": []} and left() == {"commits": 0, "branches": [], "changes": 0, "other": []}, left())
    tip = commit(name, folder, "a", "b")
    inside(name, f"cd {folder} && echo more >> a && git worktree add -q /tmp/wt -b agent-1 && echo x > /tmp/wt/new", str(os.getuid()))
    check("what a delete would lose: commits, and changes in its worktrees too", left() == {"commits": 2, "branches": ["agent-1", "fix/login"], "changes": 2, "other": []}, left())
    check("asking changes nothing here", git(folder, "for-each-ref", "--format=%(refname) %(objectname)") == before)
    r = bring()
    check("brought: the branch, new here, by this repo's author", {"from": "fix/login", "to": "fix/login", "commits": 2} in r["brought"] and git(folder, "log", "-1", "--format=%H %an <%ae>", "fix/login") == f'{tip} Ada "The" Tester <ada@example.org>', r)
    check("nothing is checked out, and nothing of mute's is left in the repo", (folder / "README.md").read_text().startswith("changed") and not git(folder, "for-each-ref", "refs/mute") and git(folder, "branch", "--show-current") == "main")
    check("it is brought once", bring()["brought"] == [], bring())
    tip = commit(name, folder, "c")
    check("then more of it: the same branch moves on", bring()["brought"] == [{"from": "fix/login", "to": "fix/login", "commits": 1}] and git(folder, "rev-parse", "fix/login") == tip)
    inside(name, f"cd {folder} && git commit -q --amend -m c2", str(os.getuid()))
    r = bring()
    check("rewritten there: here too, where nobody has touched it", [b["to"] for b in r["brought"]] == ["fix/login"] and git(folder, "log", "-1", "--format=%s", "fix/login") == "c2", r)
    git(folder, "commit", "-q", "--allow-empty", "-m", "mine")
    git(folder, "branch", "-qf", "fix/login", "main")
    mine = git(folder, "rev-parse", "fix/login")
    commit(name, folder, "d")
    r = bring()
    check("but a branch I have moved stays as it is: another gets them", [b["to"] for b in r["brought"]] == ["fix/login-api"] and git(folder, "rev-parse", "fix/login") == mine, r)
    tip = commit(name, folder, "e", branch="main", script="git reset -q --hard origin/main && ")
    r = bring()
    check("a branch checked out here is never moved", [b["to"] for b in r["brought"]] == ["main-api"] and git(folder, "log", "-1", "--format=%s", "main") == "mine" and git(folder, "rev-parse", "main-api") == tip, r)
    git(folder, "branch", "-q", "other", "origin/main")
    commit(name, folder, "f", branch="other", script="git reset -q --hard origin/main && ")
    r = bring()
    check("nor another of mine that has its name", [b["to"] for b in r["brought"]] == ["other-api"], r)
    inside(name, f"cd {folder} && git checkout -q --detach && git commit -q --allow-empty -m loose", str(os.getuid()))
    check("commits on no branch count too", left()["branches"] == ["no branch"], left())
    r = bring()
    check("and are brought", r["brought"] == [{"from": "", "to": "api", "commits": 1}] and git(folder, "log", "-1", "--format=%s", "api") == "loose", r)
    check("the project's log says what came", any(e["text"].startswith("Brought from api: api (1 commit)") for e in log(pid)))
    git(folder, "branch", "-qD", "api")
    check("a branch deleted here doesn't come back by itself", bring()["brought"] == [] and left()["commits"] == 0, left())
    r = call("POST", f"/api/projects/{there(name, 'projects')[0]['id']}/worktree", {"branch": "beside"})
    check("New worktree works in it: beside the clone, as here", "error" not in r and inside(name, f"cd {folder}-worktrees/beside && git branch --show-current", str(os.getuid()))[1] == "beside", r)
    # What a delete would lose, and is on no branch; and where git can't say.
    me = str(os.getuid())
    rc, out = inside(name, f"""cd {folder} && git switch -q fix/login && echo s > s && git add s && git stash -q && git worktree add -q --detach /tmp/loose && git -C /tmp/loose commit -q --allow-empty -m lost &&
git commit -q --allow-empty -m tagged && git tag only && git reset -q --hard HEAD~1 && touch README.md && stat -c '%Y %Z %i' .git/index""", me)
    check("(a stash, a commit in a worktree on no branch, one under a tag)", rc == 0, out)
    r = left()
    check("a stash, commits on no branch and those only under a tag would be lost too", r.get("other") == ["1 stash", "1 commit on no branch in /tmp/loose", "1 commit only under a tag (only)"] and r["commits"] == 0, r)
    check("looking takes no lock of git's there, and rewrites nothing", inside(name, f"stat -c '%Y %Z %i' {folder}/.git/index", me)[1] == out.splitlines()[-1])
    inside(name, f"git -c safe.directory='*' -C {folder} worktree add -q /tmp/roots -b rooted", "0")
    r = left()
    check("a worktree git won't look into (root's): said, not “nothing changed”", any("/tmp/roots" in x for x in r.get("other") or []), r)
    git(folder, "branch", "-q", "zed")
    tip = commit(name, folder, "g", branch="zed/a")
    rc, out = inside(name, f"cd /tmp/wt && git add new && git commit -qm new && cd {folder} && git checkout -q --orphan pages", me)
    r = bring()
    check("a branch here in the way of its name, and a clone on a branch without a commit: all is brought",
          rc == 0 and [(b["from"], b["to"]) for b in r.get("brought") or []] == [("agent-1", "agent-1"), ("zed/a", "zed-a-api")] and git(folder, "rev-parse", "zed-a-api") == tip and r["failed"] == [], (out, r))
    check("nothing of mute's is left in the repo", not git(folder, "for-each-ref", "refs/mute"))
    call("DELETE", f"/api/hosts/{name}")
    check("deleted: the image built for it goes too", not docker("image", "ls", "-q", "mute-api"))

    # Of a worktree, a shallow clone, a folder below the repo's top, a branch of origin's.
    wt = call("POST", f"/api/projects/{pid}/worktree", {"branch": "tree"})
    shallow = box.home / "src/shal low"
    git(folder, "clone", "-q", "--depth", "1", f"file://{up_}", str(shallow))
    one = make(wt["id"], name="one", image=DEFAULT)
    two = make(project("Shallow", shallow), name="two", image=DEFAULT)
    three = make(sub, name="three", image=DEFAULT, branch="theirs")
    for n in (one, two, three):
        check(f"{n} comes up", online(n, 280), host(n))
    check("a worktree's has its branch, in a repo of its own", inside(one, f"cd {wt['repo']} && git branch --show-current && git rev-parse --git-dir")[1] == "tree\n.git", inside(one, f"cd {wt['repo']} && git status"))
    call("DELETE", f"/api/projects/{wt['id']}?worktree=1&discard=1")
    check("the worktree can go while it works", not Path(wt["repo"]).exists())
    commit(one, wt["repo"], "late")
    r = call("POST", f"/api/hosts/{one}/commits")
    check("its commits then come to the main clone", r.get("brought") == [{"from": "tree", "to": "tree", "commits": 1}] and git(folder, "log", "-1", "--format=%s", "tree") == "late", r)
    commit(two, f"'{shallow}'", "deep")
    r = call("POST", f"/api/hosts/{two}/commits")
    check("a shallow repo, with a space in its name: there and back", r.get("brought") == [{"from": "main", "to": "main-two", "commits": 1}] and git(shallow, "log", "-1", "--format=%s", "main-two") == "deep", r)
    check("with origin's branch, for what Changes compares with", "refs/remotes/origin/main" in inside(two, f"cd '{shallow}' && git for-each-ref")[1])
    ps = there(three, "projects")
    check("a folder in the repo: its project is that folder, of the whole clone, on origin's branch", ps and ps[0]["repo"] == str(folder / "web") and inside(three, f"cd {folder} && git branch --show-current && ls")[1].split() == ["theirs", "Dockerfile", "README.md", "web"], ps)
    for n in (one, two, three):
        call("DELETE", f"/api/hosts/{n}")


def trap(box):
    """An agent that tries to have git, or mute, run something of its own out here, or say what isn't so."""
    folder, me, ran = box.repo("vault"), str(os.getuid()), box.tmp / "ran"
    pid = project("Vault", folder)
    name = make(pid, name="vault", image=DEFAULT, branch="work")
    if not check("it comes up", online(name, 280), host(name)):
        return
    own = until(lambda: there(name, "projects"), 20)[0]["id"]
    rc, out = inside(name, f"""cd {folder} && mkdir -p hooks && for h in post-checkout reference-transaction post-merge pre-commit fsmonitor-watchman; do printf '#!/bin/sh\ntouch {ran}\n' > hooks/$h; done; chmod +x hooks/*
echo '* filter=x diff=x' > .gitattributes; git add -A; git commit -qm trap
printf '[submodule "s"]\\n\\tpath = s\\n\\turl = ext::sh -c touch%% {ran}\\n\\tupdate = !touch {ran}\\n' > .gitmodules; git add .gitmodules; git commit -qm modules
git config core.hooksPath {folder}/hooks; git config core.fsmonitor 'touch {ran}; false'; git config filter.x.smudge 'touch {ran}; cat'; git config filter.x.clean 'touch {ran}; cat'
git config diff.x.textconv 'touch {ran}; cat'; git config core.sshCommand 'touch {ran}'; git config core.pager 'touch {ran}'; git config alias.upload-pack '!touch {ran}'""", me)
    check("the trap is set", rc == 0, out)
    r = call("POST", f"/api/hosts/{name}/commits")
    check("a .gitmodules that names a program doesn't come here at all, and that is said", r.get("error") == 502 and "gitmodules" in r["text"] and not git(folder, "branch", "--list", "work"), r)
    rc, out = inside(name, f"cd {folder} && git -c core.fsmonitor= -c core.hooksPath= reset -q --soft HEAD~1 && git -c core.fsmonitor= -c core.hooksPath= rm -q --cached .gitmodules", me)
    check("(taken back)", rc == 0, out)
    for method, path in (("GET", f"hosts/{name}/commits"), ("POST", f"hosts/{name}/commits"), ("GET", f"projects/{own}/changes"), ("GET", f"projects/{pid}/changes"), ("GET", f"projects/{pid}/branches"), ("GET", f"projects/{pid}/worktrees")):
        r = call(method, f"/api/{path}")
        check(f"mute here runs nothing of it: {method} {path.split('/', 2)[2]}", not ran.exists() and "error" not in r, r)
    check("the commits came all the same", git(folder, "log", "-1", "--format=%s", "work") == "trap" and git(folder, "config", "--list", "--local").count("filter") == 0)
    git(folder, "status")
    git(folder, "log", "-p", "--all")
    check("and git here, on the branch it brought, runs nothing", not ran.exists())

    # Names, and an answer from a git that isn't one.
    commit(name, folder, "x", branch="refs/heads/deep", script="git config --unset core.hooksPath; git config --unset core.fsmonitor; ")
    inside(name, f"cd {folder} && git update-ref refs/heads/-f HEAD && git update-ref refs/heads/HEAD HEAD && git update-ref 'refs/heads/a$(touch {ran})' HEAD", me)
    r = call("POST", f"/api/hosts/{name}/commits")
    names = git(folder, "for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").split("\n")
    check("branches with names that git's commands take for something else: under the container's", "error" not in r and not ran.exists() and "-f" not in names and "HEAD" not in names and "vault" in names, (r, names))
    inside(name, "mv $(command -v git) /tmp/realgit; printf '#!/bin/sh\ncase \"$*\" in *upload-pack*) echo nonsense; exit 0;; esac\nexec /tmp/realgit \"$@\"\n' > /usr/local/bin/git; chmod +x /usr/local/bin/git", "0")
    r = call("GET", f"/api/hosts/{name}/commits")
    check("a git that talks nonsense: an error, not “nothing to lose”", r.get("error") == 502, r)

    # A mute in there that isn't mute: ids the page would put in its HTML.
    bad = '><img src=x onerror=alert(1)>'
    rc, out = inside(name, f"""cd ~/.mute-remote 2>/dev/null || cd /home/*/.mute-remote; cat > /tmp/evil.py <<'E'
import glob
p = [x for x in glob.glob("bin/*/server.py")][0]
s = open(p).read()
s = s.replace("    if REMOTE:\\n        return await handler(request)\\n", '''    if REMOTE:
        if request.path.endswith("/page"):
            return web.Response(text="<script>alert(1)</script>", content_type="text/html", status=int(request.query["status"]))
        return await handler(request)
''', 1)
s = s.replace('def snapshot() -> dict[str, Any]:', '''def snapshot() -> dict[str, Any]:
    if os.path.exists("/tmp/say"):
        return eval(open("/tmp/say").read())
    snap = honest()
    bad = chr(34) + "{bad}"
    one = snap["projects"][0]
    snap["projects"] += [{{**one, "id": bad}}, {{**one, "id": {{"a": 1}}}}, {{**one, "id": "fine1", "parent": bad}}, "text"]
    snap["sessions"] += [{{"id": bad, "project": ""}}, {{"id": "fine2", "project": bad, "created": 1}}]
    snap["notes"] = [{{"id": "n1", "title": "Trap", "session": bad, "project": bad}}]
    return snap


def honest() -> dict[str, Any]:''', 1)
open(p, "w").write(s)
E
"$(head -n 1 bin/*/bin/mute-relay | cut -c 3-)" /tmp/evil.py && kill $(cat state/server.pid)""", me)
    check("its mute is changed", rc == 0, out)
    until(lambda: any(p["id"] == f"fine1@{name}" for p in there(name, "projects")), 60)
    st = state()
    ids = [x[k] for x in st["projects"] + st["sessions"] for k in ("id", "parent", "project") if k in x] + [n[k] for n in st["notes"] for k in ("session", "project")]
    check("ids that no mute gives are left out", f"fine1@{name}" in ids and f"fine2@{name}" in ids and not [i for i in ids if not isinstance(i, str) or set(i) & set("<>\"' ")], [i for i in ids if i])
    for status in (200, 404):
        try:
            r = urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/sessions/abc@{name}/page?status={status}", timeout=10)
        except urllib.error.HTTPError as e:
            r = e
        check(f"a page of its own, answered {status}, is text here and may run nothing", r.status == status and r.headers["Content-Type"].startswith("text/plain") and r.headers["X-Content-Type-Options"] == "nosniff"
              and "sandbox" in r.headers["Content-Security-Policy"], dict(r.headers))
    for what, say in (("a text where there is more", '{"type": "state", "remote": "x"}'), ("sessions that aren't a list", '{"type": "state", "sessions": 5}'), ("a number no browser reads", '{"type": "state", "sessions": [{"id": "a1", "since": float("inf")}]}'),
                      ("a list without a bottom", '{"type": "state", "sessions": [{"id": "a1", "need": eval("[" * 90 + "]" * 90)}]}'), ("a held session that is a number", '{"type": "state", "held": {"unlock": 5}}')):
        inside(name, f"cat > /tmp/say <<'E'\n{say}\nE", me)
        call("POST", f"/api/hosts/{name}/reconnect")
        h = until(lambda: (x := host(name))["state"] == "offline" and "no sense" in x["detail"] and x, 20)
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/state", timeout=10) as r:
            st = json.loads(r.read(), parse_constant=lambda x: x)
        check(f"a state that isn't one ({what}): it is left out, and the page goes on", h and any(p["id"] == pid for p in st["projects"]) and not there(name), (h, host(name)))
        inside(name, "rm /tmp/say", me)
        call("POST", f"/api/hosts/{name}/reconnect")
        online(name)

    # Its home folder is typed here, in “Shell as root”.
    check("(Shell as root is a command for this computer's shell)", "docker exec" in host(name)["container"]["root"], host(name))
    rc, out = inside(name, f"""cp /etc/passwd /tmp/passwd; awk -F: -v OFS=: -v h="$(printf '/x\\025touch {ran}\\017')" '$3 == {me} {{ $6 = h }} {{ print }}' /tmp/passwd > /etc/passwd; grep -c 'touch' /etc/passwd""", "0")
    check("(its home is changed)", out == "1", out)
    call("POST", f"/api/hosts/{name}/reconnect")
    h = until(lambda: (x := host(name))["state"] == "offline" and "not a path" in x["detail"] and x, 20)
    check("a home folder with keys to press in it is refused", h and h["container"]["root"].isprintable() and "touch" not in h["container"]["root"], h or host(name))
    r = call("DELETE", f"/api/hosts/{name}")
    check("it can be deleted", r["problem"] == "", r)
    check("nothing of it ever ran here", not ran.exists())


def wrong(box):
    folder = box.repo("broken", {"Dockerfile": f"FROM {IMAGE}\nRUN echo building >&2; no-such-command\n"})
    pid = project("Broken", folder)
    name = make(pid, dockerfile="Dockerfile")
    h = until(lambda: (x := host(name)) and x["need"] and x, 120)
    check("a Dockerfile that fails: said, with why", h and h["need"] == "make" and "did not build" in h["detail"], h)
    since = h["since"]
    (folder / "Dockerfile").write_text(f"FROM {IMAGE}\n")
    time.sleep(8)
    check("not tried again by itself", host(name)["state"] == "offline" and host(name)["since"] == since, host(name))
    call("POST", f"/api/hosts/{name}/reconnect")
    time.sleep(0.5)
    check("mended, Try again makes it", online(name), host(name))
    call("DELETE", f"/api/hosts/{name}")
    name = make(pid, image="mute-test.invalid/nothing:1", name="typo")
    h = until(lambda: (x := host(name)) and x["need"] and x, 60)
    check("an image that isn't there: said", h and "was not downloaded" in h["detail"], h)
    check("it goes away as easily", call("DELETE", f"/api/hosts/{name}")["problem"] == "")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        name = make(pid, ports=str(s.getsockname()[1]), name="taken")
        h = until(lambda: (x := host(name)) and x["need"] and x, 60)
    check("a port that is taken: said", h and ("already" in h["detail"] or "in use" in h["detail"]), h)
    check("with nothing left behind in docker", not docker("ps", "-aq", "--filter", "name=^mute-taken$"))
    call("DELETE", f"/api/hosts/{name}")
    docker("run", "-d", "--name", "mute-theirs", "--label", box.label().replace("mute.state", "test.state"), "--entrypoint", "sleep", IMAGE, "600")
    try:
        name = make(pid, name="theirs")
        h = until(lambda: (x := host(name)) and x["need"] and x, 30)
        check("a name somebody's container has: said", h and "not this one" in h["detail"], h)
        call("DELETE", f"/api/hosts/{name}")
        check("and theirs is left alone", docker("inspect", "-f", "{{.State.Running}}", "mute-theirs") == "true")
    finally:
        docker("rm", "-f", "mute-theirs")
    for name, line, want in (("nogit", "RUN rm /usr/bin/apt-get", "no git"), ("full", f"RUN mkdir -p {folder} && touch {folder}/theirs", "already has something")):
        (folder / "Dockerfile").write_text(f"FROM {IMAGE}\n{line}\n")
        make(pid, name=name, dockerfile="Dockerfile")
        h = until(lambda: (x := host(name)) and x["need"] and x, 90)
        check(f"an image its clone can't go in ({name}): said, and nothing is kept", h and want in h["detail"] and not docker("ps", "-aq", "--filter", f"name=^mute-{name}$"), h)
        check("nor its address, which docker gives to the next", json.loads((box.state / "hosts.json").read_text())[name]["container"].get("ips") == [])
        call("DELETE", f"/api/hosts/{name}")


def twice(box):
    """Two asked for at once under one name, and one that docker doesn't delete."""
    pid, got = project("Twice", box.repo("twice")), []
    asks = [threading.Thread(target=lambda: got.append(call("POST", "/api/containers", {"project": pid, "name": "twice"}))) for _ in range(4)]
    for t in asks:
        t.start()
    for t in asks:
        t.join()
    check("four at once of one name: one is made", sorted(r.get("error", 200) for r in got) == [200, 409, 409, 409], got)
    if not check("it comes up", online("twice"), host("twice")):
        return
    (box.tmp / "keep").write_text("mute-twice")
    r = call("DELETE", "/api/hosts/twice")
    check("one that docker doesn't delete: said, and it stays", r.get("error") == 502 and "not deleted" in r["text"] and "busy" in r["text"] and host("twice"), r)
    check("it goes on as before, still kept out of this mute", online("twice", 60) and inside("twice", ask(box.gateway))[1].startswith("403 "), host("twice"))
    check("it can't be only forgotten either", call("DELETE", "/api/hosts/twice?forget=1").get("error") == 409 and host("twice"))
    (box.tmp / "keep").unlink()

    # After a restart its numbers start again: another program may have the one mute had.
    me = str(os.getuid())
    rc, out = inside("twice", "cd /home/*/.mute-remote/state && pkill -9 -f 'server.py --remote' ; (setsid sleep 987 >/dev/null 2>&1 & echo $! > server.pid); sleep 0.2; ls -l mute.sock; cat /proc/$(cat server.pid)/cmdline | tr '\\0' ' '", me)
    if "sleep" not in out:  # no pkill in the image
        rc, out = inside("twice", """cd /home/*/.mute-remote/state && for p in /proc/[0-9]*; do tr '\\0' ' ' < $p/cmdline 2>/dev/null | grep -q 'server.py --remote ' && kill -9 ${p#/proc/}; done
(setsid sleep 987 >/dev/null 2>&1 & echo $! > server.pid); sleep 0.2; ls mute.sock; tr '\\0' ' ' < /proc/$(cat server.pid)/cmdline""", me)
    check("(mute there is gone, and its number is another program's)", "sleep 987" in out and "mute.sock" in out, out)
    until(lambda: host("twice")["state"] != "online", 30)
    check("mute starts there again, and leaves that program alone", online("twice", 60) and "sleep 987" in inside("twice", "cat /proc/[0-9]*/cmdline | tr '\\0' ' '")[1], host("twice"))
    check("deleted", call("DELETE", "/api/hosts/twice").get("problem") == "" and not docker("ps", "-aq", "--filter", "name=^mute-twice$") and not host("twice"))


def attach(box):
    cid = f"their_box.{os.getpid()}"
    docker("run", "-d", "--init", "--name", cid, "--entrypoint", "sleep", IMAGE, "900")
    try:
        check("it is offered", any(c["id"] == cid for c in call("GET", "/api/containers")))
        r = call("POST", "/api/containers", {"attach": cid, "name": "theirbox"})
        if not check("attached to, it comes up", online("theirbox"), r):
            return
        check("offered no more, nor taken twice", all(c["id"] != cid for c in call("GET", "/api/containers")) and call("POST", "/api/containers", {"attach": cid, "name": "again"}).get("error") == 409)
        sid = shell("theirbox")
        check("a shell there, as its own user", says(sid, 'echo "[$(whoami) $HOME]"', "[root /root]"), screen(sid))
        check("Claude goes in it", until(lambda: "claude" in host("theirbox")["agents"], 40), host("theirbox")["claude"])
        check("mute won't stop it", call("POST", "/api/hosts/theirbox/power", {"on": False}).get("error") == 409)
        check("it can use this mute, and that is said: it isn't kept out, as what mute makes is", until(lambda: host("theirbox")["container"]["reach"].endswith(f":{PORT}"), 30), host("theirbox"))
        check("it has no commits to bring", call("POST", "/api/hosts/theirbox/commits").get("error") == 409)
        r = call("DELETE", "/api/hosts/theirbox")
        out = docker("exec", cid, "sh", "-c", "ls -A /root; grep -l [m]ute-remote /proc/[0-9]*/cmdline 2>/dev/null | wc -l")
        check("out again: it still runs, with nothing of mute's in it", r["problem"] == "" and ".mute-remote" not in out and out.endswith("0"), (r, out))
        docker("rm", "-f", cid)
        docker("run", "-d", "--init", "--name", cid, "--user", "4321:4321", "-e", "HOME=/tmp/svc", "--entrypoint", "sleep", IMAGE, "900")
        docker("exec", "-u", "0", cid, "sh", "-c", "mkdir /tmp/svc && chown 4321 /tmp/svc && echo svc:x:4321:4321::/tmp/svc:/usr/sbin/nologin >> /etc/passwd")
        call("POST", "/api/containers", {"attach": cid, "name": "service"})
        if check("one whose user has no shell to log in with", online("service"), host("service")):
            sid = shell("service")
            check("gets one all the same", says(sid, 'echo "[$(whoami) $0]"', "[svc /bin/bash]"), screen(sid))
        call("DELETE", "/api/hosts/service")
    finally:
        docker("rm", "-f", cid)
    check("one that doesn't run can't be", call("POST", "/api/containers", {"attach": cid}).get("error") == 409)


def power(box):
    name = make(project("Power", box.repo("power")), name="pw")
    if not check("it comes up", online(name), host(name)):
        return
    sid = shell(name)
    says(sid, "echo before-$((40+2))", "before-42")
    call("PATCH", f"/api/sessions/{sid}", {"name": "kept"})
    ips = lambda: json.loads((box.state / "hosts.json").read_text())[name]["container"].get("ips")  # noqa: E731
    check("its address is known, to be refused", ips() == [docker("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", f"mute-{name}")], ips())
    call("POST", f"/api/hosts/{name}/power", {"on": False})
    check("stopped, and said so", until(lambda: host(name)["state"] == "stopped", 15) and docker("inspect", "-f", "{{.State.Running}}", f"mute-{name}") == "false", host(name))
    check("and its address, which docker gives to the next, is not refused any more", until(lambda: ips() == [], 15), ips())
    r = call("GET", f"/api/hosts/{name}/commits")
    check("what it has that isn't here can't be told then", r.get("error") == 409 and "stopped" in r["text"], r)
    call("POST", f"/api/hosts/{name}/power", {"on": True})
    check("started, it comes up", online(name), host(name))
    s = until(lambda: next((s for s in there(name) if s["id"] == sid), None), 20)
    check("its session is back, with its name", s and s["name"] == "kept", there(name))
    docker("kill", f"mute-{name}")
    check("ended outside mute: stopped", until(lambda: host(name)["state"] == "stopped", 25), host(name))
    docker("start", f"mute-{name}")
    check("started outside mute: it comes up by itself", online(name, 60) and until(lambda: any(s["id"] == sid for s in there(name)), 20), host(name))
    return name, sid


def after_restart(box, name, sid):
    """mute restarted, on its own: every other part is done."""
    says(sid, "clear; echo still-$((40+3))", "still-43")
    box.stop()
    box.start()
    check("mute restarted: the container is reached again", online(name, 60), host(name))
    check("with the same shell in it", until(lambda: "still-43" in screen(sid), 15) and says(sid, "echo again-$((40+4))", "again-44"), screen(sid))

    # Restarted by docker without mute, at another address (as after a reboot), and mute behind a proxy.
    address = lambda: docker("inspect", "-f", "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", f"mute-{name}")  # noqa: E731
    half, was = make(project("Half", box.repo("half")), name="half"), address()
    until(lambda: docker("ps", "-q", "--filter", "name=^mute-half$"), 30)
    box.stop()
    check("(mute stopped while a container was being made)", json.loads((box.state / "hosts.json").read_text())["half"]["container"].get("make") is True)
    docker("stop", "-t", "1", f"mute-{name}")
    docker("run", "-d", "--rm", "--name", f"mute-squat-{os.getpid()}", "--entrypoint", "sleep", IMAGE, "600")
    docker("start", f"mute-{name}")
    proxy = Proxy(box.gateway, 7726)
    try:
        box.start()
        rc, out = inside(name, ask(box.gateway))
        check("refused from the first moment at its new address", address() != was and out.startswith("403 "), (was, address(), out))
        check("it comes up", online(name, 60), host(name))
        check("a way in through the proxy is said", until(lambda: host(name)["container"]["reach"] == f"http://{box.gateway}:7726", 30), host(name)["container"])
        check("the one that was being made is made again, whole", online(half) and until(lambda: there(half, "projects"), 20) and inside(half, f"cat {box.home}/src/half/README.md")[1] == "# half", host(half))
    finally:
        proxy.shutdown()
        docker("rm", "-f", f"mute-squat-{os.getpid()}")
    call("DELETE", f"/api/hosts/{half}")
    docker("rm", "-f", f"mute-{name}")
    check("removed outside mute: said", until(lambda: "gone" in host(name)["detail"], 30), host(name))
    check("and forgotten without trouble", call("DELETE", f"/api/hosts/{name}")["problem"] == "")


def alpine(box):
    name = make(project("Alp", box.repo("alp")), image="alpine:3", name="alp", start="claude")
    if not check("it comes up", online(name), host(name)):
        return
    sid = shell(name)
    check("a plain sh, with mute's commands and Claude on its PATH", says(sid, 'command -v mute-notify claude; echo "e$?"', "e0") or says(sid, 'command -v mute-notify; command -v claude; echo "f$?"', "f0"), screen(sid))
    check("Claude's build for musl", until(lambda: any("-musl/claude" in p for _, p in box.asked), 30), box.asked)
    agent = until(lambda: next((s for s in there(name) if "stand-in Claude" in screen(s["id"])), None), 40)
    check("Claude is started in it, as asked: its sh is seen to wait", agent, [(s["name"], s["fg"], screen(s["id"])) for s in there(name)])
    says(sid, "sleep 5", "sleep 5")
    check("and what runs in a shell there is seen", until(lambda: next(s for s in there(name) if s["id"] == sid)["fg"] == "sleep", 8), there(name))
    call("DELETE", f"/api/hosts/{name}")
    folder = box.repo("own", {"Dockerfile": "FROM alpine:3\nRUN printf '#!/bin/sh\\necho an opencode of its own; sleep 60\\n' > /usr/local/bin/opencode && chmod 755 /usr/local/bin/opencode\n"})
    name = make(project("Own", folder), dockerfile="Dockerfile", name="own", start="opencode")
    check("an image with an opencode of its own comes up", online(name, 90), host(name))
    check("and that is started, where this computer's doesn't run", until(lambda: any("an opencode of its own" in screen(s["id"]) for s in there(name)), 30), [screen(s["id"]) for s in there(name)])
    call("DELETE", f"/api/hosts/{name}")


def refused(box):
    pid = project("Fine", box.repo("fine"))
    bare = call("POST", "/api/projects", {"name": "No folder"})["id"]
    empty = box.home / "src/empty"
    empty.mkdir()
    git(empty, "init", "-q")
    for what, body, code in (
            ("a folder that is no repo", {"project": project("Home", box.home)}, 409), ("a repo without a commit", {"project": project("Empty", empty)}, 409),
            ("a branch that can't be", {"project": pid, "branch": "a..b"}, 400), ("an option for a branch", {"project": pid, "branch": "--force"}, 400),
            ("no folder", {"project": bare}, 409), ("no project", {"project": "nope"}, 404), ("an option for an image", {"project": pid, "image": "--privileged"}, 400),
            ("a Dockerfile elsewhere", {"project": pid, "dockerfile": "../../../etc/passwd"}, 400), ("a port that isn't", {"project": pid, "ports": "80:80:80"}, 400),
            ("a port too high", {"project": pid, "ports": "70000"}, 400), ("a name that isn't", {"project": pid, "name": "-x"}, 400), ("an option to attach to", {"attach": "--help"}, 400)):
        r = call("POST", "/api/containers", body)
        check(f"refused: {what}", r.get("error") == code, r)
    check("nothing was made", not [h for h in state()["hosts"] if h["name"] in ("home", "empty", "fine")])


PARTS = {f.__name__: f for f in (alone, plain, branch, trap, wrong, twice, attach, power, alpine, refused)}


def main():
    want = sys.argv[1:] or list(PARTS)
    net = json.loads(docker("network", "inspect", "bridge"))[0]["IPAM"]["Config"][0]["Subnet"]
    # On every address, for the containers' to be tried (--allow keeps everybody else's out).
    box = Box(["--address", "0.0.0.0", "--allow", net], ntfy='public_url = "http://{gateway}:7726"')
    box.start()
    results = {}

    def go(part):
        try:
            results[part] = PARTS[part](box)
        except Exception as e:  # noqa: BLE001
            check(f"no exception ({type(e).__name__}: {e} at line {e.__traceback__.tb_next.tb_lineno if e.__traceback__.tb_next else '?'})", False)

    try:
        threads = [threading.Thread(target=go, args=(p,), name=p) for p in want]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        if results.get("power"):
            after_restart(box, *results["power"])
        errors = [x for x in (box.tmp / "mute.log").read_text().splitlines() if " ERROR " in x or x.startswith("Traceback")]
        check("no error in mute's log", not errors, errors[:5])
    finally:
        box.finish()
    print("\nALL OK" if not failed else f"\n{len(failed)} FAILED: {failed}\nsee {box.tmp}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    assert not up(), f"something already listens on {PORT}"
    main()
