"""A worktree per branch, against the test server (tests/test-server, port 7710), on throwaway
repos in a temp folder: a bare "origin" with master and feature-x, and a clone of it.

    tests/test-server &
    python3 tests/worktree_test.py

New worktree makes <repo>-worktrees/<branch> beside the clone and a sub-project in it: a new
branch from origin's default (not tracking it), origin's branch (tracked), refusals. Deleting the
project can remove the worktree: not while a session runs there or it has changes; ignored build
output does not count; the branch stays.
Cleaning up (asked for on 2026-12-17, disk space): the repo's project counts its worktrees and
lists them (branch, project, what runs there, size once measured); removal closes what runs there
when asked, discards uncommitted changes only when asked, clears git's record of a folder deleted
by hand, and removes a worktree with a submodule; Prune forgets folders that are gone.
.worktreeinclude (issue #1, 2026-12-18): what it lists and git ignores is copied into a new worktree,
cloned where the disk can, else plainly up to 100 MB a path; on a Mac, Frees counts what a clone
doesn't share.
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


def write(folder, rel, text):
    path = os.path.join(folder, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def read(folder, rel):
    try:
        with open(os.path.join(folder, rel)) as f:
            return f.read()
    except OSError:
        return None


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
    check("no .worktreeinclude: nothing to copy", b.get("include") == [], b.get("include"))

    one = call("POST", f"/api/projects/{top}/worktree", {"branch": "fix/one"})
    made.append(one.get("id"))
    folder = os.path.join(root, "fix-one")
    check("a new branch: its worktree beside the clone, a sub-project in it",
          one.get("repo") == folder and os.path.isdir(folder) and one.get("parent") == top and one.get("name") == "fix/one", one)
    check("…nothing copied into it", one.get("copied") == [] and one.get("skipped") == [], (one.get("copied"), one.get("skipped")))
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

    # Cleaning up: what the repo's Worktrees card shows and does.
    two_dir, hand, gone = os.path.join(root, "fix-two"), os.path.join(root, "hand"), os.path.join(root, "gone")
    feat_dir = feat["repo"]  # Feature X's, from the start
    git(main, "worktree", "add", "-q", "-b", "hand", hand)
    git(main, "worktree", "add", "-q", "-b", "gone", gone)
    shutil.rmtree(gone)  # deleted by hand: git still lists it
    call("POST", f"/api/projects/{top}/refresh")
    check("the repo's project counts its worktrees", view(top).get("worktrees") == 4, view(top).get("worktrees"))
    lst = call("GET", f"/api/projects/{top}/worktrees")
    by = {e["path"]: e for e in lst} if isinstance(lst, list) else {}
    check("the list has each one, its branch, no project, the gone one marked",
          set(by) == {feat_dir, two_dir, hand, gone} and by[feat_dir]["project"] == feat["id"]
          and by[hand]["branch"] == "hand" and by[hand]["project"] == ""
          and by[hand]["exists"] and not by[gone]["exists"] and by[gone]["prunable"], lst)
    r = call("GET", f"/api/projects/{top}/worktrees/size?path={hand}")
    check("its size, measured", isinstance(r.get("size"), int) and r["size"] > 0, r)
    check("…and kept for the list", next(e for e in call("GET", f"/api/projects/{top}/worktrees") if e["path"] == hand)["size"] == r.get("size"))
    r = call("GET", f"/api/projects/{top}/worktrees/size?path={main}")
    check("the main clone is not one of them", r.get("error") == 404, r)
    r = call("GET", f"/api/projects/{top}/worktrees/info?path=/etc")
    check("nor a folder elsewhere", r.get("error") == 404, r)

    sid = call("POST", "/api/sessions", {"project": top, "name": "hand shell", "cwd": hand, "command": "sleep 100000"})["id"]
    sessions.append(sid)
    time.sleep(0.5)
    with open(os.path.join(hand, "README"), "a") as f:
        f.write("changed\n")
    with open(os.path.join(hand, "new.txt"), "w") as f:
        f.write("new\n")
    r = call("GET", f"/api/projects/{top}/worktrees/info?path={hand}")
    check("what removing it does: the session in it, two changes",
          r.get("inside") == ["hand shell"] and r.get("changes") == 2 and len(r.get("sample", [])) == 2 and r.get("exists"), r)
    r = call("POST", f"/api/projects/{top}/worktrees/remove", {"path": hand})
    check("refused while a session runs in it", r.get("error") == 409 and "hand shell" in r.get("text", "") and os.path.isdir(hand), r)
    r = call("POST", f"/api/projects/{top}/worktrees/remove", {"path": hand, "close": True})
    check("closing it, still refused for the changes, and the session left running",
          r.get("error") == 409 and "uncommitted" in r.get("text", "") and os.path.isdir(hand)
          and any(x["id"] == sid for x in call("GET", "/api/state")["sessions"]), r)
    r = call("POST", f"/api/projects/{top}/worktrees/remove", {"path": hand, "close": True, "discard": True})
    check("with Discard them: removed, the session closed, the changes counted",
          r.get("closed") == ["hand shell"] and r.get("discarded") == 2 and r.get("freed") and not os.path.exists(hand), r)
    time.sleep(1)
    check("…the session is gone", not any(x["id"] == sid for x in call("GET", "/api/state")["sessions"]))
    sessions.remove(sid)
    check("…the branch stays", git(main, "rev-parse", "--verify", "--quiet", "refs/heads/hand", ok=False) != "")

    three = call("POST", f"/api/projects/{top}/worktree", {"branch": "fix/three"})
    made.append(three.get("id"))
    r = call("POST", f"/api/projects/{top}/worktrees/remove", {"path": three.get("repo")})
    check("one a project works in is refused from the list", r.get("error") == 409 and "fix/three" in r.get("text", ""), r)
    sid = call("POST", "/api/sessions", {"project": three["id"], "name": "three shell", "cwd": three["repo"], "command": "sleep 100000"})["id"]
    sessions.append(sid)
    time.sleep(0.5)
    r = call("DELETE", f"/api/projects/{three['id']}?worktree=1&close=1")
    check("Delete project closes what runs in its worktree, and says what it did",
          r.get("id") == three["id"] and r.get("worktree", {}).get("closed") == ["three shell"]
          and not os.path.exists(three["repo"]) and not view(three["id"]), r)
    made.remove(three["id"])
    sessions.remove(sid)

    r = call("POST", f"/api/projects/{top}/worktrees/prune")
    check("Prune forgets the folder deleted by hand", r.get("pruned") == [gone] and gone not in git(main, "worktree", "list"), r)

    four = call("POST", f"/api/projects/{top}/worktree", {"branch": "fix/four"})
    made.append(four.get("id"))
    shutil.rmtree(four["repo"])
    call("POST", f"/api/projects/{four['id']}/refresh")
    check("a worktree whose folder was deleted by hand stays one", view(four["id"]).get("worktree_of") == main, view(four["id"]))
    r = call("DELETE", f"/api/projects/{four['id']}?worktree=1&close=1")
    check("its Delete clears git's record of it", r.get("worktree", {}).get("gone") is True
          and four["repo"] not in git(main, "worktree", "list"), r)
    made.remove(four["id"])


    # A worktree with a submodule: git removes it only with --force; mute does when it is clean.
    sub = os.path.join(base, "sub.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", sub], check=True)
    subseed = os.path.join(base, "subseed")
    subprocess.run(["git", "clone", "-q", sub, subseed], check=True, capture_output=True)
    git(subseed, "commit", "-q", "--allow-empty", "-m", "sub")
    git(subseed, "push", "-q", "origin", "HEAD:master")
    withsub = os.path.join(root, "with-sub")
    git(main, "worktree", "add", "-q", "-b", "with-sub", withsub)
    git(withsub, "-c", "protocol.file.allow=always", "submodule", "add", "-q", sub, "sub")
    git(withsub, "commit", "-q", "-m", "a submodule")
    r = call("POST", f"/api/projects/{top}/worktrees/remove", {"path": withsub})
    check("a clean worktree with a submodule is removed", r.get("folder") == withsub and not os.path.exists(withsub), r)
    r = call("POST", f"/api/projects/{top}/worktrees/remove", {"path": two_dir})
    check("one more removed from the list", r.get("folder") == two_dir and not os.path.exists(two_dir), r)
    r = call("DELETE", f"/api/projects/{feat['id']}?worktree=1&close=1")
    made.remove(feat["id"])
    check("the last one, with its project: the -worktrees folder goes too", r.get("id") == feat["id"] and not os.path.exists(root), r)
    call("POST", f"/api/projects/{top}/refresh")
    check("the repo's project counts none now", view(top).get("worktrees") == 0, view(top).get("worktrees"))

    # .worktreeinclude (issue #1, 2026-12-18): what it lists and git ignores is copied from the main
    # clone into a new worktree: cloned where the disk can (APFS, btrfs, XFS), else copied plainly up
    # to 100 MB a path. A toolchain (a link in it, 64 MiB for Frees), an .env, a file in a tracked
    # folder, 101 MB (sparse); and what it lists but git doesn't ignore, an ignored cache it doesn't list.
    inc_origin, inc_seed, inc = (os.path.join(base, n) for n in ("inc.git", "incseed", "inc"))
    subprocess.run(["git", "init", "-q", "--bare", "-b", "master", inc_origin], check=True)
    subprocess.run(["git", "clone", "-q", inc_origin, inc_seed], check=True, capture_output=True)
    write(inc_seed, ".gitignore", ".env\ntoolchain/\nbig/\ncache/\n*.local\n")
    write(inc_seed, ".worktreeinclude", ".env\ntoolchain/\nbig/\nnotes.txt\nREADME\nconf/*.local\n")
    write(inc_seed, "README", "hello\n")
    write(inc_seed, "conf/app.cfg", "c\n")
    git(inc_seed, "symbolic-ref", "HEAD", "refs/heads/master")
    git(inc_seed, "add", ".")
    git(inc_seed, "commit", "-q", "-m", "start")
    git(inc_seed, "push", "-q", "origin", "master")
    git(inc_seed, "checkout", "-q", "-b", "with-env")
    write(inc_seed, ".env", "the branch's\n")
    git(inc_seed, "add", "-f", ".env")
    git(inc_seed, "commit", "-q", "-m", "an .env of its own")
    git(inc_seed, "push", "-q", "origin", "with-env")
    subprocess.run(["git", "clone", "-q", inc_origin, inc], check=True, capture_output=True)
    write(inc, ".env", "secret\n")
    write(inc, "toolchain/bin/tool", "#!/bin/sh\n")
    os.symlink("bin/tool", os.path.join(inc, "toolchain", "link"))
    with open(os.path.join(inc, "toolchain", "blob"), "wb") as f:
        for _ in range(64):
            f.write(os.urandom(1 << 20))
    os.makedirs(os.path.join(inc, "big"))
    with open(os.path.join(inc, "big", "blob"), "wb") as f:
        f.truncate(101 * 1024 * 1024)  # over the limit, without taking the disk
    write(inc, "notes.txt", "n\n")
    write(inc, "cache/x", "x\n")
    write(inc, "conf/dev.local", "d\n")
    itop = call("POST", "/api/projects", {"name": "WT include", "repo": inc})["id"]
    made.append(itop)
    b = call("GET", f"/api/projects/{itop}/branches")
    check(".worktreeinclude: the dialog is told what will be copied",
          b.get("include") == [".env", "big/", "conf/dev.local", "toolchain/"], b.get("include"))
    w = call("POST", f"/api/projects/{itop}/worktree", {"branch": "inc-new"})
    made.append(w.get("id"))
    wdir = w.get("repo", "")
    got = {c["path"]: c["how"] for c in w.get("copied", [])}
    left = {c["path"]: c["why"] for c in w.get("skipped", [])}
    cloning = "cloned" in got.values()
    print(f"     (this disk {'clones' if cloning else 'cannot clone: plain copies'})")
    check("copied: the .env, the toolchain, the file in a tracked folder", {".env", "toolchain/", "conf/dev.local"} <= set(got), w)
    check("…all cloned, or all copied plainly", len(set(got.values())) == 1, got)
    if cloning:
        check("the 101 MB folder is cloned too", got.get("big/") == "cloned", w)
    else:
        check("the 101 MB folder is not copied plainly, and the reply says why",
              "100 MB" in left.get("big/", "") and not os.path.exists(os.path.join(wdir, "big")), left)
    check("their content, and the link in the toolchain, as they were",
          read(wdir, ".env") == "secret\n" and read(wdir, "conf/dev.local") == "d\n"
          and os.readlink(os.path.join(wdir, "toolchain", "link")) == "bin/tool"
          and os.path.getsize(os.path.join(wdir, "toolchain", "blob")) == 64 << 20)
    check("not what git doesn't ignore, nor an ignored cache it doesn't list; the tracked README from the checkout",
          read(wdir, "notes.txt") is None and not os.path.exists(os.path.join(wdir, "cache")) and read(wdir, "README") == "hello\n")
    check("no probe file left", not [n for n in os.listdir(wdir) if n.startswith(".mute-clone-probe")], os.listdir(wdir))
    lines = [e["text"] for e in call("GET", f"/api/projects/{w.get('id')}/log")]
    check("the project's log says what was copied", any(t.startswith("Copied from the main clone (.worktreeinclude): ") for t in lines), lines)

    # What removing it frees: on a Mac, only what isn't shared with a clone; elsewhere, du.
    r = call("GET", f"/api/projects/{itop}/worktrees/size?path={wdir}")
    if sys.platform == "darwin":
        check("Frees on a Mac: the cloned 64 MiB count for almost nothing", r.get("size", 1 << 40) < 16 << 20, r)
        with open(os.path.join(wdir, "toolchain", "blob"), "r+b") as f:
            f.write(os.urandom(8 << 20))
        r = call("GET", f"/api/projects/{itop}/worktrees/size?path={wdir}")
        check("…and 8 MiB rewritten in the clone, about that much", 8 << 20 <= r.get("size", 0) < 24 << 20, r)
    else:
        check("Frees here: du, the 64 MiB counted", r.get("size", 0) >= 64 << 20, r)

    e = call("POST", f"/api/projects/{itop}/worktree", {"branch": "with-env"})
    made.append(e.get("id"))
    check("what the branch brings is left as it is", {"path": ".env", "why": "already there"} in e.get("skipped", [])
          and read(e.get("repo", ""), ".env") == "the branch's\n" and "toolchain/" in {c["path"] for c in e.get("copied", [])}, e)
    for x in (w, e):
        r = call("DELETE", f"/api/projects/{x.get('id')}?worktree=1")
        check(f"{x.get('name')}: removed with what was copied (ignored: no changes)", r.get("id") == x.get("id")
              and not os.path.exists(x.get("repo", "")), r)
        made.remove(x.get("id"))
    check("inc's main clone keeps its own", read(inc, ".env") == "secret\n" and os.path.getsize(os.path.join(inc, "toolchain", "blob")) == 64 << 20)
finally:
    for s in sessions:
        call("DELETE", f"/api/sessions/{s}")
    for p in reversed(made):
        call("DELETE", f"/api/projects/{p}")
    shutil.rmtree(base, ignore_errors=True)

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
