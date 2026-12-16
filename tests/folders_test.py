"""A sub-project without a folder of its own works in its parent's. Against the test server:

    tests/test-server &
    python3 tests/folders_test.py

- a session started in it, with no folder given, starts in the nearest ancestor's folder;
- it follows that folder when it changes, and its own folder wins once it has one;
- its branch and PR are its own folder's only: it does not repeat its parent's;
- deleting the parent leaves it working where it did.

And a Folder field's suggestions as it is typed (GET /api/folders?prefix=), the way the shell's
Tab completes: folders only, any case, hidden ones once a dot is typed; a folder picked from
them (ending in /) is saved without its /.
"""
import os
import subprocess
import sys
import tempfile
import urllib.parse

from common import call

failed = []
made_sessions, made_projects = [], []


def check(label, ok, extra=""):
    print(f"{'ok  ' if ok else 'FAIL'} {label}{f'  ({extra})' if extra and not ok else ''}")
    if not ok:
        failed.append(label)


def project(**body):
    p = call("POST", "/api/projects", body)
    assert "id" in p, p
    made_projects.append(p["id"])
    return p["id"]


def started_in(pid, cwd=""):
    s = call("POST", "/api/sessions", {"project": pid, "cwd": cwd})
    assert "id" in s, s
    made_sessions.append(s["id"])
    return s["cwd"]


base = tempfile.mkdtemp(prefix="mute-folders.")
a, a2, b = (os.path.join(base, n) for n in ("a", "a2", "b"))
for d in (a, a2, b):
    os.mkdir(d)
subprocess.run(["git", "init", "-q", "-b", "trunk", a2], check=True)
subprocess.run(["git", "-C", a2, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                "commit", "-q", "--allow-empty", "-m", "start"], check=True)  # a branch only has a name once it has a commit

try:
    top = project(name="folders: top", repo=a)
    mid = project(name="folders: mid", parent=top)
    low = project(name="folders: low", parent=mid)
    check("a sub-project made without a folder has none of its own", call("GET", "/api/state") and
          next(p for p in call("GET", "/api/state")["projects"] if p["id"] == mid)["repo"] == "")

    check("a session in it starts in its parent's folder", started_in(mid) == a, started_in(mid))
    check("two levels down, in the nearest ancestor's", started_in(low) == a)
    check("a folder given still wins", started_in(low, b) == b)

    call("PATCH", f"/api/projects/{top}", {"repo": a2})
    check("it follows the parent's folder when that changes", started_in(low) == a2)

    call("PATCH", f"/api/projects/{mid}", {"repo": b})
    check("its own folder, once set, wins", started_in(mid) == b and started_in(low) == b)
    call("PATCH", f"/api/projects/{mid}", {"repo": ""})
    check("emptied again, it follows the parent's once more", started_in(mid) == a2 and started_in(low) == a2)

    top_v = call("POST", f"/api/projects/{top}/refresh")
    mid_v = call("POST", f"/api/projects/{mid}/refresh")
    check("the parent reads its folder's branch", top_v.get("branch") == "trunk", top_v.get("branch"))
    check("the sub-project does not repeat it", mid_v.get("branch") == "" and not mid_v.get("gh"), mid_v.get("branch"))

    call("DELETE", f"/api/projects/{top}")
    made_projects.remove(top)
    after = {p["id"]: p for p in call("GET", "/api/state")["projects"]}
    check("deleting the parent moves the sub-project up, with the folder it worked in",
          after[mid]["parent"] == "" and after[mid]["repo"] == a2, (after[mid]["parent"], after[mid]["repo"]))
    check("and what is under it still works there", after[low]["repo"] == "" and started_in(low) == a2)
    # A Folder field's suggestions as it is typed
    c = os.path.join(base, "c")
    for n in ("Alpha", "alps", ".hidden", "beta"):
        os.makedirs(os.path.join(c, n))
    open(os.path.join(c, "afile"), "w").close()
    os.symlink(os.path.join(c, "beta"), os.path.join(c, "alink"))

    def typed(text):
        return call("GET", "/api/folders?" + urllib.parse.urlencode({"prefix": text}))

    check("the folders that start with what was typed, any case, each ending in /",
          typed(f"{c}/al") == [f"{c}/alink/", f"{c}/Alpha/", f"{c}/alps/"], typed(f"{c}/al"))
    check("folders only, a link to one included", typed(f"{c}/a") == [f"{c}/alink/", f"{c}/Alpha/", f"{c}/alps/"], typed(f"{c}/a"))
    check("what is in a folder, without hidden ones", typed(f"{c}/") == [f"{c}/alink/", f"{c}/Alpha/", f"{c}/alps/", f"{c}/beta/"], typed(f"{c}/"))
    check("hidden ones once a dot is typed", typed(f"{c}/.") == [f"{c}/.hidden/"], typed(f"{c}/."))
    check("nothing that matches, nothing", typed(f"{c}/zz") == [] and typed("/no/such/place/x") == [])
    completed = typed

    home = completed("~/")
    check("~/ lists the home folder in the ~ form, without hidden ones",
          home and all(f.startswith("~/") and not f.startswith("~/.") for f in home), home[:5])
    check("~ alone is ~/", completed("~") == home)
    first = home[0][2] if home else "x"
    check("a path without / or ~ is under the home folder", completed(first) == completed(f"~/{first}"), (completed(first), completed(f"~/{first}")))
    check("an empty field gets the home folder's", call("GET", "/api/folders") == home and typed("  ") == home)
    slash = project(name="folders: picked", repo=f"{c}/Alpha/")
    saved = next(p for p in call("GET", "/api/state")["projects"] if p["id"] == slash)["repo"]
    check("a folder picked from them is saved without its /", saved == f"{c}/Alpha", saved)
    check("and a session started in one too", started_in("", f"{c}/alps/") == f"{c}/alps")
finally:
    for sid in made_sessions:
        call("DELETE", f"/api/sessions/{sid}")
    for pid in reversed(made_projects):
        call("DELETE", f"/api/projects/{pid}")
    subprocess.run(["rm", "-rf", base])

print("ALL OK" if not failed else f"{len(failed)} FAILED")
sys.exit(1 if failed else 0)
