"""The Files view's API: a folder listed (what git ignores marked, .git left out), a file read (text,
binary, a picture, cut when long, `known`), sent as it is (only pictures inline, nothing that could run
as mute's page), found by name, and the words of a terminal that are files (from the folder its
program is in, the repo's top, the project's folder). On throwaway folders and the throwaway mute
(tests/test-server, port 7710).

    python3 tests/browse_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from common import U, call

fails, made = [], []


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "-C", str(cwd), "-c", "init.defaultBranch=main", "-c", "protocol.file.allow=always", *args], check=True, capture_output=True, env=env)


def project(name, folder, parent=""):
    p = call("POST", "/api/projects", {"name": name, "repo": str(folder), "parent": parent})
    made.append(("projects", p["id"]))
    return p["id"]


def session(name, cwd, project=""):
    s = call("POST", "/api/sessions", {"name": name, "cwd": str(cwd), "project": project})
    made.append(("sessions", s["id"]))
    return s["id"]


def tree(i, *folders, kind="projects"):
    return call("GET", f"/api/{kind}/{i}/tree?" + urlencode({"folders": json.dumps(list(folders))}))


def file(i, path, kind="projects", **more):
    return call("GET", f"/api/{kind}/{i}/file?" + urlencode({"path": str(path), **more}))


def raw(i, path, **more):
    try:
        with urllib.request.urlopen(f"{U}/api/projects/{i}/file/raw?" + urlencode({"path": str(path), **more})) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


def paths(sid, *names):
    return call("GET", f"/api/sessions/{sid}/paths?" + urlencode({"names": json.dumps(list(names))}))["files"]


names = lambda r, f="": [e["name"] for e in r["dirs"][f]["entries"]]  # noqa: E731

with tempfile.TemporaryDirectory(prefix="mute-files.") as d:
    top = Path(d).resolve()
    try:
        repo = top / "repo"
        (repo / "src/deep").mkdir(parents=True); (repo / "node_modules/x").mkdir(parents=True); (repo / "Zed").mkdir()
        git(top, "init", "-q", str(repo))
        (repo / ".gitignore").write_text("node_modules/\n*.log\n")
        (repo / "app.py").write_text("print('hi')\n"); (repo / "src/app.js").write_text("let a;\n"); (repo / "src/deep/été notes.md").write_text("# é\n")
        (repo / "debug.log").write_text("x\n"); (repo / "node_modules/x/app.js").write_text("x\n")
        (repo / "bin.dat").write_bytes(b"\0\1\2"); (repo / "empty").write_text(""); (repo / "link.py").symlink_to("app.py")
        (repo / "pic.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'); (repo / "page.html").write_text("<script>alert(1)</script>")
        (repo / "long.txt").write_text("0123456789\n" * 300_000)
        os.mkfifo(repo / "pipe")
        git(repo, "add", "-A"); git(repo, "commit", "-qm", "start")
        (top / "outside.txt").write_text("out\n")
        pid = project("Files", repo)

        # -- folders
        r = tree(pid, "", "src")
        check("folders first, then files, whatever their case; no .git", names(r) == ["node_modules", "src", "Zed", ".gitignore", "app.py", "bin.dat", "debug.log", "empty", "link.py", "long.txt", "page.html", "pic.svg", "pipe"], names(r))
        check("what git ignores is marked", [e["name"] for e in r["dirs"][""]["entries"] if e.get("ignored")] == ["node_modules", "debug.log"], r["dirs"][""])
        check("a link is marked", [e["name"] for e in r["dirs"][""]["entries"] if e["link"]] == ["link.py"])
        check("several folders at once", names(r, "src") == ["deep", "app.js"] and set(r["dirs"]) == {"", "src"}, r["dirs"].keys())
        check("the repo's top: an empty prefix", r["prefix"] == "" and r["folder"] == str(repo), r["prefix"])
        r = tree(pid, "node_modules", "gone", "app.py")
        check("inside an ignored folder, everything is", r["dirs"]["node_modules"]["entries"][0].get("ignored") is True, r["dirs"]["node_modules"])
        check("a folder gone, or that is a file, says so", r["dirs"]["gone"]["error"] == "This folder is gone" and r["dirs"]["app.py"]["error"], r["dirs"])
        sub = project("Files sub", repo / "src")
        check("a subfolder knows its place in the repo", tree(sub, "")["prefix"] == "src/", tree(sub, "")["prefix"])
        plain = project("Files plain", top)
        r = tree(plain, "", "repo")
        check("no repo: no prefix, still listed", r["prefix"] is None and "outside.txt" in names(r), r)
        inner = project("Files inherits", "", parent=pid)
        check("a sub-project without a folder shows its parent's", "app.py" in names(tree(inner, "")))
        check("a project without one says so", tree(project("Files none", ""), "").get("error") == 404)
        check("a list too long, or no list, is refused", tree(pid, *["x"] * 201).get("error") == 400 and call("GET", f"/api/projects/{pid}/tree?folders=src").get("error") == 400)
        git(top, "init", "-q", str(top / "lib")); (top / "lib/a.log").write_text("x"); (top / "lib/.gitignore").write_text("*.log\n"); git(top / "lib", "add", "-A"); git(top / "lib", "commit", "-qm", "x")
        git(repo, "submodule", "--quiet", "add", str(top / "lib"), "lib")
        r = tree(pid, "", "lib")
        check("a submodule open doesn't unmark the rest", [e["name"] for e in r["dirs"][""]["entries"] if e.get("ignored")] == ["node_modules", "debug.log"], r["dirs"][""])
        many = top / "many"; many.mkdir()
        for i in range(2005):
            (many / f"f{i:04}").touch()
        r = tree(plain, "many")["dirs"]["many"]
        check("a huge folder is cut, and says how many there are", len(r["entries"]) == 2000 and r["count"] == 2005, (len(r["entries"]), r["count"]))

        # -- a file
        r = file(pid, "app.py")
        check("a text file", r["text"] == "print('hi')\n" and r["size"] == 12 and not r["cut"] and not r["image"] and r["path"] == str(repo / "app.py"), r)
        check("unchanged since: only that", file(pid, "app.py", known=r["stamp"]) == {"same": True})
        (repo / "app.py").write_text("print('ho')\n")
        check("changed since: the new text", file(pid, "app.py", known=r["stamp"]).get("text") == "print('ho')\n")
        check("a name with a space and accents", file(pid, "src/deep/été notes.md").get("text") == "# é\n")
        r = file(pid, "long.txt")
        check("a long one is cut at a line's end", r["cut"] and r["size"] == 3_300_000 and 2_000_000 < len(r["text"]) <= 2 << 20 and r["text"].endswith("9\n"), (r["cut"], len(r["text"])))
        r = file(pid, "bin.dat")
        check("a binary one has no text", r["text"] is None and not r["image"], r)
        r = file(pid, "pic.svg")
        check("an SVG is a picture, and text", r["image"] and "<svg" in r["text"], r)
        (repo / "wide.txt").write_bytes("déjà\n".encode("utf-16"))
        check("UTF-16 is read", file(pid, "wide.txt")["text"] == "déjà\n", file(pid, "wide.txt"))
        check("one outside the folder, by its full path or ../", file(pid, top / "outside.txt")["text"] == "out\n" == file(pid, "../outside.txt")["text"])
        check("in the home folder, with ~", file(pid, "~/.no-such-file-here").get("text") == "No such file: ~/.no-such-file-here", file(pid, "~/.no-such-file-here"))
        for what, path, code in (("none", "nope.py", 404), ("under a file", "app.py/x", 404), ("a folder", "src", 400), ("a pipe", "pipe", 400), ("a NUL", "a\0b", 400)):
            t0 = time.time()
            r = file(pid, path)
            check(f"refused: {what}", r.get("error") == code and time.time() - t0 < 3, r)
        (repo / "secret").write_text("x"); (repo / "secret").chmod(0)
        if os.getuid():
            check("refused: one that can't be read", file(pid, "secret").get("error") == 403 and raw(pid, "secret")[0] == 403, file(pid, "secret"))
        sid = session("files shell", repo / "src", pid)
        check("a session's are its folder's", names(tree(sid, "", kind="sessions")) == ["deep", "app.js"] and file(sid, "app.js", kind="sessions")["text"] == "let a;\n")

        # -- as it is
        st, h, body = raw(pid, "pic.svg")
        check("a picture is sent as one, and can run nothing", st == 200 and h["Content-Type"] == "image/svg+xml" and "sandbox" in h["Content-Security-Policy"] and "default-src 'none'" in h["Content-Security-Policy"]
              and h["X-Content-Type-Options"] == "nosniff" and h["Content-Disposition"] is None and b"<svg" in body, dict(h))
        st, h, body = raw(pid, "page.html")
        check("a page is only downloaded, never shown as mute's", st == 200 and h["Content-Type"] == "application/octet-stream" and h["Content-Disposition"].startswith("attachment"), dict(h))
        st, h, body = raw(pid, "src/deep/été notes.md", download=1)
        check("a download keeps its name", h["Content-Disposition"] == "attachment; filename*=UTF-8''%C3%A9t%C3%A9%20notes.md" and body == "# é\n".encode(), h["Content-Disposition"])
        check("whole, however long", len(raw(pid, "long.txt", download=1)[2]) == 3_300_000)
        check("a pipe isn't read", raw(pid, "pipe")[0] == 400)

        # -- by name
        find = lambda i, q, kind="projects": call("GET", f"/api/{kind}/{i}/find?" + urlencode({"q": q}))["files"]  # noqa: E731
        (repo / "src/new_app.txt").write_text("not in git yet\n")
        got = find(pid, "app")
        check("files by name, the ignored ones left out", got == ["app.py", "src/app.js", "src/new_app.txt"], got)
        check("the exact name first", find(pid, "APP.JS")[0] == "src/app.js", find(pid, "APP.JS"))
        check("several words, a folder's among them", find(pid, "src app") == ["src/app.js", "src/new_app.txt"], find(pid, "src app"))
        (repo / "src/new_app.txt").unlink()
        check("one deleted since isn't offered", "src/new_app.txt" not in find(pid, "app"))
        check("nothing typed, nothing found", find(pid, " ") == [])
        check("in no repo too", "outside.txt" in find(plain, "outs"), find(plain, "outs"))

        # -- the words of a terminal
        got = paths(sid, "app.js", "src/app.js", "app.py", str(repo / "app.py"), "deep", "nope.js", "a/src/app.js", "../app.py", "~/nope")
        want = {"app.js": repo / "src/app.js", "src/app.js": repo / "src/app.js", "app.py": repo / "app.py", str(repo / "app.py"): repo / "app.py", "a/src/app.js": repo / "src/app.js", "../app.py": repo / "app.py"}
        check("found from its folder, the repo's top, or in full; not a folder", got == {k: str(v) for k, v in want.items()}, got)
        call("POST", f"/api/sessions/{sid}/send", {"text": "cd deep"})
        for _ in range(30):
            got = paths(sid, "été notes.md")
            if got:
                break
            time.sleep(0.2)
        check("from the folder its shell went to", got == {"été notes.md": str(repo / "src/deep/été notes.md")}, got)
        check("too many words are refused", call("GET", f"/api/sessions/{sid}/paths?" + urlencode({"names": json.dumps(["x"] * 61)})).get("error") == 400)
    finally:
        for kind, i in reversed(made):
            call("DELETE", f"/api/{kind}/{i}")

print(f"{len(fails)} failed: {fails}" if fails else "ALL OK")
sys.exit(1 if fails else 0)
