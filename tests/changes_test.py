"""What changed in a project's folder (GET /api/projects/<id>/changes and …/changes/diff, and the
same for a session), on throwaway repos: edited, staged, new, deleted, renamed and binary files,
names with spaces and accents, the branch against origin's, no origin, no commit yet, a subfolder,
a folder that is no repo, paths outside refused, a long diff cut. Nothing is written in the repo:
its index stays as it was. On the throwaway mute (tests/test-server, port 7710).

    python3 tests/changes_test.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from common import call

fails = []


def check(what, ok, info=""):
    print(("ok   " if ok else "FAIL ") + what + (f"  ({info})" if info != "" and not ok else ""))
    if not ok:
        fails.append(what)


def git(cwd, *args):
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", "-C", str(cwd), "-c", "init.defaultBranch=main", *args], check=True, capture_output=True, text=True, env=env).stdout


made, sessions = [], []


def project(name, folder, parent=""):
    p = call("POST", "/api/projects", {"name": name, "repo": str(folder), "parent": parent})
    made.append(p["id"])
    return p["id"]


def diff(pid, path, scope="work", old="", kind="projects"):
    return call("GET", f"/api/{kind}/{pid}/changes/diff?" + urlencode({"path": path, "scope": scope, "old": old}))


with tempfile.TemporaryDirectory(prefix="mute-changes.") as d:
    top = Path(d)
    try:
        up, repo = top / "up.git", top / "repo"
        git(top, "init", "-q", "--bare", str(up))
        git(top, "clone", "-q", str(up), str(repo))
        (repo / "src").mkdir()
        (repo / "a.txt").write_text("one\ntwo\nthree\n")
        (repo / "src/gone.txt").write_text("bye\n")
        (repo / "src/old name.txt").write_text("\n".join(f"line {i}" for i in range(20)) + "\n")
        (repo / "pic.bin").write_bytes(b"\0\1\2" * 50)
        (repo / ".gitignore").write_text("ignored/\n")
        git(repo, "add", "-A"); git(repo, "commit", "-qm", "start"); git(repo, "push", "-q", "origin", "HEAD:main")
        git(repo, "remote", "set-head", "origin", "main")
        pid = project("Changes", repo)
        r = call("GET", f"/api/projects/{pid}/changes")
        check("a clean repo: nothing", r["repo"] and r["work"]["count"] == 0 and r["branch"] is None, r)

        git(repo, "checkout", "-qb", "feature")
        (repo / "a.txt").write_text("one\n2\nthree\n"); git(repo, "commit", "-qam", "two is 2\ttabbed")
        (repo / "a.txt").write_text("one\n2\nthree\nfour\n")
        (repo / "src/gone.txt").unlink()
        git(repo, "mv", "src/old name.txt", "src/été 2.txt")
        (repo / "pic.bin").write_bytes(b"\0\3\2" * 60)
        (repo / "new file.md").write_text("# hi\nthere")
        (repo / "ignored").mkdir(); (repo / "ignored/x").write_text("x")
        index = (repo / ".git/index").read_bytes()
        r = call("GET", f"/api/projects/{pid}/changes")
        work = {f["path"]: f for f in r["work"]["files"]}
        check("uncommitted: every kind, the ignored left out", {k: v["status"] for k, v in work.items()} ==
              {"a.txt": "M", "src/gone.txt": "D", "src/été 2.txt": "R", "pic.bin": "M", "new file.md": "?"}, work)
        check("…their lines", (work["a.txt"]["adds"], work["a.txt"]["dels"], work["new file.md"]["adds"], work["src/gone.txt"]["dels"]) == (1, 0, 2, 1), work)
        check("…the renamed one's old name, the binary one said", work["src/été 2.txt"]["old"] == "src/old name.txt" and work["pic.bin"]["binary"])
        br = r["branch"]
        check("the branch: since origin/main, with its commit", br["base"] == "origin/main" and [c["subject"] for c in br["commits"]] == ["two is 2 tabbed"]
              and br["commit_count"] == 1, br)
        a = next(f for f in br["files"] if f["path"] == "a.txt")
        check("…its files count the commit and what is not committed", (a["adds"], a["dels"]) == (2, 1) and br["count"] == 5, br)

        t = diff(pid, "a.txt")["diff"]
        check("a file's diff, uncommitted", "+four" in t and "-two" not in t, t)
        t = diff(pid, "a.txt", "branch")["diff"]
        check("…and since the branch started", "+four" in t and "-two" in t, t)
        t = diff(pid, "new file.md")["diff"]
        check("a new file's diff is all of it", "+# hi" in t and "+there" in t, t)
        check("a deleted file's", "-bye" in diff(pid, "src/gone.txt")["diff"])
        t = diff(pid, "src/été 2.txt", old="src/old name.txt")["diff"]
        check("a renamed file's says so", "rename from src/old name.txt" in t and "+line" not in t, t)
        check("a binary one's", "Binary files" in diff(pid, "pic.bin")["diff"])
        for bad in ("/etc/passwd", "../repo/a.txt", "src/../../x", ""):
            check(f"refused: {bad!r}", diff(pid, bad).get("error") == 400, diff(pid, bad))
        check("an ignored file is not shown", diff(pid, "ignored/x")["diff"] == "")
        check("a pattern is a name, not a pattern", diff(pid, "*.txt")["diff"] == "")
        check("the index is as it was", (repo / ".git/index").read_bytes() == index)
        (repo / ".git/index.lock").touch()
        check("an agent's git holding the index doesn't matter", call("GET", f"/api/projects/{pid}/changes")["work"]["count"] == 5)
        (repo / ".git/index.lock").unlink()

        (repo / "big.txt").write_text("a long line of text\n" * 40000)
        big = diff(pid, "big.txt")
        check("a long diff is cut, at a line", big["cut"] and len(big["diff"]) <= 400 * 1024 and big["diff"].endswith("text\n"), (big["cut"], len(big["diff"])))
        (repo / "big.txt").unlink()

        sub = project("Changes sub", "", pid)
        check("a sub-project without a folder: its parent's", call("GET", f"/api/projects/{sub}/changes")["work"]["count"] == 5)
        inner = project("Changes inner", repo / "src")
        check("a folder inside the repo: the whole repo's", call("GET", f"/api/projects/{inner}/changes")["work"]["count"] == 5
              and "+four" in diff(inner, "a.txt")["diff"])
        sid = call("POST", "/api/sessions", {"name": "chg", "cwd": str(repo)})["id"]; sessions.append(sid)
        check("a session's folder", call("GET", f"/api/sessions/{sid}/changes")["work"]["count"] == 5 and "+four" in diff(sid, "a.txt", kind="sessions")["diff"])

        fresh = top / "fresh"; git(top, "init", "-q", str(fresh)); (fresh / "x").write_text("x\n")
        r = call("GET", f"/api/projects/{project('Changes fresh', fresh)}/changes")
        check("no commit yet, no origin", r["repo"] and r["work"]["count"] == 1 and r["branch"] is None, r)
        plain = top / "plain"; plain.mkdir()
        pl = project("Changes plain", plain)
        check("a folder that is no repo", call("GET", f"/api/projects/{pl}/changes") == {"repo": False})
        check("…has no diff", diff(pl, "x").get("error") == 404)
    finally:
        for sid in sessions:
            call("DELETE", f"/api/sessions/{sid}")
        for pid in reversed(made):
            call("DELETE", f"/api/projects/{pid}")
print(f"{len(fails)} failed: {fails}" if fails else "ALL OK")
sys.exit(1 if fails else 0)
