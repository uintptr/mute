"""A worktree per branch, against the test server (tests/test-server, port 7710), on throwaway
repos in a temp folder: a bare "origin" with master and feature-x, and a clone of it.

    tests/test-server &
    python3 tests/worktree_test.py

New worktree makes <repo>-worktrees/<branch> beside the clone and a sub-project in it: a new
branch from origin's default (not tracking it), origin's branch (tracked), refusals. Deleting the
project can remove the worktree: not while a session runs there or it has changes; ignored build
output does not count; the branch stays.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

from common import call

failed = []


def check(label, ok, info=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}" + (f"  ({info})" if info and not ok else ""))
    if not ok:
        failed.append(label)


def git(folder, *args, ok=True):
    r = subprocess.run(["git", "-C", folder, "-c", "user.name=mute test", "-c", "user.email=test@example.invalid", *args],
                       capture_output=True, text=True)
    if ok and r.returncode:
        raise RuntimeError(f"git {' '.join(args)}: {r.stderr}")
    return r.stdout.strip()


def view(pid):
    return next((p for p in call("GET", "/api/state")["projects"] if p["id"] == pid), None)


base = os.path.realpath(tempfile.mkdtemp(prefix="mute-wt."))
origin, seed, main = (os.path.join(base, n) for n in ("origin.git", "seed", "repo"))
subprocess.run(["git", "init", "-q", "--bare", "-b", "master", origin], check=True)
subprocess.run(["git", "clone", "-q", origin, seed], check=True, capture_output=True)
with open(os.path.join(seed, ".gitignore"), "w") as f:
    f.write("build/\n")
with open(os.path.join(seed, "README"), "w") as f:
    f.write("hello\n")
git(seed, "symbolic-ref", "HEAD", "refs/heads/master")
git(seed, "add", ".")
git(seed, "commit", "-q", "-m", "start")
git(seed, "push", "-q", "origin", "master")
git(seed, "checkout", "-q", "-b", "feature-x")
git(seed, "commit", "-q", "--allow-empty", "-m", "feature")
git(seed, "push", "-q", "origin", "feature-x")
subprocess.run(["git", "clone", "-q", origin, main], check=True, capture_output=True)
root = os.path.join(base, "repo-worktrees")
made, sessions = [], []

try:
    top = call("POST", "/api/projects", {"name": "WT repo", "repo": main})["id"]
    made.append(top)
    call("POST", f"/api/projects/{top}/refresh")

    b = call("GET", f"/api/projects/{top}/branches")
    names = {x["name"]: x for x in b.get("branches", [])}
    check("branches: master here, feature-x from origin", names.get("master", {}).get("at") == main
          and names.get("feature-x", {}).get("remote") and not names["feature-x"]["local"], b)
    check("branches: where worktrees go, and the base", b.get("root") == root and b.get("base") == "origin/master"
          and not b.get("fetch_error"), b)

    one = call("POST", f"/api/projects/{top}/worktree", {"branch": "fix/one"})
    made.append(one.get("id"))
    folder = os.path.join(root, "fix-one")
    check("a new branch: its worktree beside the clone, a sub-project in it",
          one.get("repo") == folder and os.path.isdir(folder) and one.get("parent") == top and one.get("name") == "fix/one", one)
    check("on that branch, a worktree of the clone", git(folder, "rev-parse", "--abbrev-ref", "HEAD") == "fix/one"
          and one.get("branch") == "fix/one" and one.get("worktree_of") == main, (one.get("branch"), one.get("worktree_of")))
    check("from origin/master, not tracking it", git(folder, "rev-parse", "HEAD") == git(main, "rev-parse", "origin/master")
          and git(folder, "rev-parse", "--abbrev-ref", "fix/one@{upstream}", ok=False) == "")

    feat = call("POST", f"/api/projects/{top}/worktree", {"branch": "feature-x", "name": "Feature X"})
    made.append(feat.get("id"))
    ff = os.path.join(root, "feature-x")
    check("origin's branch: tracked, under the name given", feat.get("name") == "Feature X"
          and git(ff, "rev-parse", "--abbrev-ref", "@{upstream}") == "origin/feature-x", feat)

    r = call("POST", f"/api/projects/{top}/worktree", {"branch": "master"})
    check("a branch checked out elsewhere is refused, in git's words", r.get("error") == 409 and main in r.get("text", ""), r)
    check("and leaves no folder behind", not os.path.exists(os.path.join(root, "master")))
    r = call("POST", f"/api/projects/{top}/worktree", {"branch": "fix/one"})
    check("the same branch again is refused", r.get("error") == 409 and "already exists" in r.get("text", ""), r)
    r = call("POST", f"/api/projects/{top}/worktree", {"branch": "bad..name"})
    check("a name git refuses is refused", r.get("error") == 400, r)
    r = call("POST", f"/api/projects/{top}/worktree", {"branch": "--force"})
    check("an option is not a branch", r.get("error") == 400, r)

    two = call("POST", f"/api/projects/{one['id']}/worktree", {"branch": "fix/two"})
    made.append(two.get("id"))
    check("asked from a worktree project, the new one goes beside it", two.get("parent") == top
          and two.get("repo") == os.path.join(root, "fix-two"), two)

    # Deleting with its worktree.
    sid = call("POST", "/api/sessions", {"project": one["id"], "name": "wt shell", "cwd": folder, "command": "sleep 100000"})["id"]
    sessions.append(sid)
    time.sleep(0.5)
    r = call("DELETE", f"/api/projects/{one['id']}?worktree=1")
    check("not while a session runs in it", r.get("error") == 409 and "wt shell" in r.get("text", "") and view(one["id"]), r)
    call("DELETE", f"/api/sessions/{sid}")
    sessions.remove(sid)
    time.sleep(0.5)
    with open(os.path.join(folder, "README"), "a") as f:
        f.write("changed\n")
    r = call("DELETE", f"/api/projects/{one['id']}?worktree=1")
    check("not with uncommitted changes", r.get("error") == 409 and "uncommitted" in r.get("text", "")
          and os.path.isdir(folder) and view(one["id"]), r)
    git(folder, "checkout", "--", "README")
    os.makedirs(os.path.join(folder, "build"))
    with open(os.path.join(folder, "build", "out.o"), "w") as f:
        f.write("built\n")
    r = call("DELETE", f"/api/projects/{one['id']}?worktree=1")
    check("ignored build output does not stop it: folder and project gone", r.get("id") == one["id"]
          and not os.path.exists(folder) and not view(one["id"]), r)
    made.remove(one["id"])
    check("git no longer lists it, and the branch stays", folder not in git(main, "worktree", "list")
          and git(main, "rev-parse", "--verify", "--quiet", "refs/heads/fix/one", ok=False) != "")
    r = call("DELETE", f"/api/projects/{two['id']}")
    made.remove(two["id"])
    check("deleting without it keeps the worktree", r.get("id") == two["id"] and os.path.isdir(os.path.join(root, "fix-two")))
    r = call("DELETE", f"/api/projects/{top}?worktree=1")
    check("the main clone is no worktree to remove", r.get("error") == 400 and os.path.isdir(main), r)
finally:
    for s in sessions:
        call("DELETE", f"/api/sessions/{s}")
    for p in reversed(made):
        call("DELETE", f"/api/projects/{p}")
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
